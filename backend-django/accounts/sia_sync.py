"""Sinkronisasi langsung data akademik mahasiswa dari SIA UIN Sunan Kalijaga (akademik.uin-suka.ac.id).

Alur keamanan:
1. Mahasiswa memulai sesi CAPTCHA via POST /api/accounts/me/sia/captcha/ — backend mengambil
   gambar CAPTCHA langsung dari SIA dan menyimpan cookie sesi sementara di cache (TTL 180 detik)
   yang terikat pada user_id yang sedang login.
2. Mahasiswa mengisi kata sandi SIA dan angka CAPTCHA via POST /api/accounts/me/sia/sync/.
3. Backend login ke SIA, membaca halaman KHS Kumulatif, Riwayat IP, KRS Aktif, Riwayat Pembayaran,
   Tagihan, dan Riwayat Beasiswa, lalu SELALU memanggil /logout pada blok finally.
4. Kata sandi SIA tidak pernah disimpan ke database, log, maupun cache.
"""

from __future__ import annotations

import base64
import json
import logging
import re
import secrets
from decimal import Decimal, InvalidOperation
from html.parser import HTMLParser
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import urljoin

import requests
from django.core.cache import cache
from django.db import transaction
from django.utils import timezone
from rest_framework import permissions, status
from rest_framework.response import Response
from rest_framework.views import APIView

from .authentication import CustomJWTAuthentication
from .campus_master import FACULTIES, detect_jenjang_from_nim
from .models import Department, Faculty, Student, User
from .student_status import can_access_campus_documents, ensure_student_profile, extract_nim_from_user

logger = logging.getLogger(__name__)

SIA_BASE_URL = "https://akademik.uin-suka.ac.id/"
SIA_USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)
SIA_CAPTCHA_TTL_SECONDS = 180


class SiaSyncError(RuntimeError):
    def __init__(self, message: str, status_code: int = 400) -> None:
        super().__init__(message)
        self.status_code = status_code


class _SiaTableParser(HTMLParser):
    """Parser HTML ringan (tanpa dependency tambahan) untuk mengekstrak baris tabel dan teks SIA."""

    def __init__(self) -> None:
        super().__init__()
        self.skip = 0
        self.in_tr = False
        self.in_cell = False
        self.cur_row: List[str] = []
        self.cur_cell: List[str] = []
        self.rows: List[List[str]] = []
        self.text_parts: List[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        t = tag.lower()
        if t in ("script", "style", "noscript"):
            self.skip += 1
        elif self.skip == 0:
            if t == "tr":
                self.in_tr = True
                self.cur_row = []
            elif t in ("td", "th") and self.in_tr:
                self.in_cell = True
                self.cur_cell = []
            elif t in ("div", "p", "li", "br", "h1", "h2", "h3", "h4"):
                self.text_parts.append("\n")

    def handle_endtag(self, tag: str) -> None:
        t = tag.lower()
        if t in ("script", "style", "noscript") and self.skip > 0:
            self.skip -= 1
        elif self.skip == 0:
            if t in ("td", "th") and self.in_cell:
                cell_txt = re.sub(r"\s+", " ", "".join(self.cur_cell)).strip()
                self.cur_row.append(cell_txt)
                self.in_cell = False
            elif t == "tr" and self.in_tr:
                if any(self.cur_row):
                    self.rows.append(self.cur_row)
                self.in_tr = False

    def handle_data(self, data: str) -> None:
        if self.skip > 0:
            return
        if self.in_cell:
            self.cur_cell.append(data)
        if data.strip():
            self.text_parts.append(data.strip() + " ")

    @property
    def clean_text(self) -> str:
        raw = "".join(self.text_parts)
        return "\n".join(re.sub(r"\s+", " ", ln).strip() for ln in raw.splitlines() if ln.strip())


def parse_html_rows(html: str) -> Tuple[List[List[str]], str]:
    p = _SiaTableParser()
    p.feed(html or "")
    return p.rows, p.clean_text


def _clean_colon_val(raw: str) -> str:
    return re.sub(r"^\s*:\s*", "", str(raw or "")).strip()


def _parse_decimal_safe(raw: str) -> Optional[Decimal]:
    cleaned = _clean_colon_val(raw).replace(",", ".")
    m = re.search(r"([0-4]\.\d{1,2})", cleaned)
    if not m:
        return None
    try:
        val = Decimal(m.group(1))
        if Decimal("0.00") <= val <= Decimal("4.00"):
            return val.quantize(Decimal("0.01"))
    except InvalidOperation:
        return None
    return None


def _parse_int_safe(raw: str) -> Optional[int]:
    cleaned = _clean_colon_val(raw)
    m = re.search(r"\d+", cleaned)
    if not m:
        return None
    try:
        return int(m.group(0))
    except ValueError:
        return None


def parse_ip_sejarah_rows(rows: List[List[str]]) -> Dict[str, Any]:
    """Ekstrak profil ringkas, semester aktif, tahun akademik, dan tahun masuk dari ip-sejarah.html."""
    out: Dict[str, Any] = {}
    semester_records: List[Dict[str, Any]] = []

    for row in rows:
        if len(row) >= 2:
            k = row[0].strip().lower()
            v = _clean_colon_val(row[1])
            if k.startswith("nim") and v:
                out["nim"] = re.sub(r"\s+", "", v)
            elif k == "nama mahasiswa" and v:
                out["nama"] = v
            elif k == "program studi" and v:
                out["prodi_raw"] = v
            elif k.startswith("dosen penasihat") and v:
                out["dosen_pa"] = v

        # Baris riwayat semester: No. | Tahun Akademik | Semester | Jatah SKS | Ambil SKS | IP
        if len(row) >= 6 and re.fullmatch(r"\d+\.?", row[0].strip()) and re.search(r"\d{4}/\d{4}", row[1]):
            sem_no = _parse_int_safe(row[0])
            ta = row[1].strip()
            sem_type = row[2].strip().upper()
            ambil_sks = _parse_int_safe(row[4]) or 0
            ips = _parse_decimal_safe(row[5])
            semester_records.append(
                {
                    "no": sem_no or (len(semester_records) + 1),
                    "tahun_akademik": ta,
                    "semester_jenis": sem_type,
                    "ambil_sks": ambil_sks,
                    "ips": str(ips) if ips is not None else "0.00",
                }
            )

    if semester_records:
        first_rec = semester_records[0]
        last_rec = semester_records[-1]
        out["semester_aktif"] = max(int(last_rec["no"]), len(semester_records))
        out["tahun_akademik"] = last_rec["tahun_akademik"]
        out["semester_jenis"] = last_rec["semester_jenis"]
        out["sks_ambil_terakhir"] = int(last_rec["ambil_sks"])
        yr_m = re.match(r"(\d{4})", first_rec["tahun_akademik"])
        if yr_m:
            out["tahun_masuk"] = int(yr_m.group(1))
        out["status_akademik"] = "AKTIF" if last_rec["ambil_sks"] > 0 else "CUTI"

    return out


def parse_khs_kumulatif_rows(rows: List[List[str]]) -> Dict[str, Any]:
    """Ekstrak Jumlah SKS & Nilai IP (IPK) dari khs-kumulatif.html."""
    out: Dict[str, Any] = {}
    for row in rows:
        if len(row) < 2:
            continue
        k = row[0].strip().lower()
        v = _clean_colon_val(row[1])
        if k in ("jumlah sks", "total sks", "sks kumulatif", "sks lulus"):
            sks = _parse_int_safe(v)
            if sks is not None:
                out["total_sks_lulus"] = sks
        elif k in ("nilai ip", "ipk", "ip kumulatif", "indeks prestasi kumulatif"):
            ipk = _parse_decimal_safe(v)
            if ipk is not None:
                out["ipk_kumulatif"] = ipk
        elif k == "jumlah mata kuliah":
            mk_cnt = _parse_int_safe(v)
            if mk_cnt is not None:
                out["jumlah_mata_kuliah"] = mk_cnt
    return out


def parse_krs_lihat_rows(rows: List[List[str]]) -> Dict[str, Any]:
    """Ekstrak IPK, SKS Kumulatif, SKS Ambil, daftar MK aktif, dan status KRS Skripsi/TA dari krssemua-lihat.html."""
    out: Dict[str, Any] = {"krs_courses": [], "status_krs_skripsi": False}
    in_krs_table = False

    for row in rows:
        # Baris ringkasan: IPK | : 3.63 | SKS Kumulatif | : 130 | SKS Ambil | : 16
        for idx in range(0, len(row) - 1, 2):
            k = row[idx].strip().lower()
            v = _clean_colon_val(row[idx + 1])
            if k == "ipk":
                ipk = _parse_decimal_safe(v)
                if ipk is not None:
                    out["ipk_kumulatif"] = ipk
            elif k in ("sks kumulatif", "sks lulus"):
                sks = _parse_int_safe(v)
                if sks is not None:
                    out["total_sks_lulus"] = sks
            elif k == "sks ambil":
                sks_a = _parse_int_safe(v)
                if sks_a is not None:
                    out["sks_ambil"] = sks_a

        # Deteksi tabel MK aktif: No. | Kode MK | Nama MK | Kelas | SKS | Jadwal | Jenis MK | Nama Dosen Pengampu
        if len(row) >= 5 and row[0].strip().lower().startswith("no") and "kode mk" in row[1].strip().lower():
            in_krs_table = True
            continue
        if in_krs_table:
            if len(row) >= 5 and re.fullmatch(r"\d+\.?", row[0].strip()):
                kode_mk = row[1].strip()
                nama_mk = row[2].strip()
                kelas = row[3].strip()
                sks_mk = _parse_int_safe(row[4]) or 0
                if kode_mk and nama_mk:
                    out["krs_courses"].append(
                        {"kode": kode_mk, "nama": nama_mk, "kelas": kelas, "sks": sks_mk}
                    )
                    if re.search(r"\b(skripsi|tugas\s+akhir|tesis|disertasi)\b", nama_mk, re.IGNORECASE):
                        out["status_krs_skripsi"] = True
            else:
                in_krs_table = False

    return out


def parse_ukt_status_rows(
    pembayaran_rows: List[List[str]],
    tagihan_rows: List[List[str]],
    active_ta: str = "",
    active_sem_jenis: str = "",
) -> str:
    """Tentukan status UKT (LUNAS / BELUM_LUNAS) dari tagihan & riwayat pembayaran SIA."""
    unpaid_bill_found = False
    for row in tagihan_rows:
        joined = " ".join(row).lower()
        if "tidak ada data" in joined:
            continue
        if len(row) >= 3 and re.fullmatch(r"\d+\.?", row[0].strip()):
            # Ada baris tagihan aktif (bukan sekadar biodata 5 baris)
            if "lunas" not in joined:
                unpaid_bill_found = True
                break

    if not unpaid_bill_found:
        return "LUNAS"

    # Cek apakah sudah ada bukti pembayaran UKT/SPP pada TA & semester aktif
    for row in pembayaran_rows:
        if len(row) >= 5 and re.fullmatch(r"\d+\.?", row[0].strip()):
            uraian = row[1].lower()
            sem_j = row[2].strip().upper()
            ta = row[3].strip()
            if any(kw in uraian for kw in ("ukt", "spp", "sumbangan pembinaan pendidikan")):
                if (not active_ta or ta == active_ta) and (not active_sem_jenis or sem_j == active_sem_jenis):
                    return "LUNAS"

    return "BELUM_LUNAS"


def parse_beasiswa_rows(rows: List[List[str]]) -> Tuple[bool, Optional[str]]:
    """Ekstrak status beasiswa aktif dari /beasiswa/riwayat."""
    in_table = False
    for row in rows:
        joined = " ".join(row).lower()
        if "tidak ada data" in joined:
            return False, None
        if len(row) >= 4 and row[0].strip().lower().startswith("no") and "beasiswa" in joined:
            in_table = True
            continue
        if in_table and len(row) >= 3 and re.fullmatch(r"\d+\.?", row[0].strip()):
            nama_bea = row[1].strip()
            status_col = row[-1].strip().upper()
            if (
                "AKTIF" in status_col
                and "TIDAK AKTIF" not in status_col
                and "NON" not in status_col
                and "SELESAI" not in status_col
                and "BERAKHIR" not in status_col
            ):
                return True, nama_bea or "Beasiswa Aktif"
    return False, None


def _follow_refresh(session: requests.Session, resp: requests.Response, max_hops: int = 5) -> requests.Response:
    cur = resp
    for _ in range(max_hops):
        hdr = cur.headers.get("Refresh") or cur.headers.get("refresh") or ""
        m = re.search(r"url\s*=\s*['\"]?([^'\"\s;]+)", hdr, re.I)
        if not m:
            break
        cur = session.get(urljoin(cur.url, m.group(1)), headers={"Referer": cur.url}, timeout=20, allow_redirects=True)
    return cur


def _fetch_captcha_bytes(session: requests.Session) -> Tuple[bytes, str]:
    r = session.get(
        urljoin(SIA_BASE_URL, "/request_captcha"),
        headers={"Referer": SIA_BASE_URL, "X-Requested-With": "XMLHttpRequest"},
        timeout=15,
    )
    text = r.text.strip()
    if text.startswith("{"):
        try:
            text = json.dumps(r.json())
        except Exception:
            pass

    img_m = re.search(r"""<img[^>]+src=['"]([^'"]+)['"]""", text, re.I)
    if img_m:
        img_url = urljoin(SIA_BASE_URL, img_m.group(1).replace("\\/", "/"))
        r_img = session.get(img_url, headers={"Referer": SIA_BASE_URL}, timeout=15)
        if r_img.status_code == 200 and len(r_img.content) > 100:
            mime = (r_img.headers.get("Content-Type") or "image/jpeg").split(";")[0].strip().lower()
            return r_img.content, mime

    b64_m = re.search(r"data:(image/[a-zA-Z0-9.+-]+);base64,([A-Za-z0-9+/=\\\s]+)", text)
    if b64_m:
        return base64.b64decode(re.sub(r"[\s\\]", "", b64_m.group(2))), b64_m.group(1).lower()

    raise SiaSyncError("Gagal memuat gambar CAPTCHA dari SIA UIN Sunan Kalijaga. Coba lagi sesaat.", status_code=502)


def _match_or_resolve_prodi(prodi_raw: str, student: Student) -> Tuple[Optional[Faculty], Optional[Department]]:
    """Cocokkan nama Program Studi dari SIA (mis. 'Informatika (S1)' atau 'Informatika (S2)') ke DB lokal."""
    if not prodi_raw:
        return None, None
    clean_name = re.sub(r"\s*\((?:S1|S2|S3|D3|D4|Profesi)\)\s*$", "", prodi_raw, flags=re.IGNORECASE).strip()
    if not clean_name:
        return None, None

    dept = Department.objects.select_related("fakultas").filter(nama_prodi__iexact=clean_name).first()
    if dept:
        return dept.fakultas, dept

    # Coba pencocokan parsial jika terdapat perbedaan minor spasi/tanda baca
    dept_icontains = Department.objects.select_related("fakultas").filter(nama_prodi__icontains=clean_name).first()
    if dept_icontains:
        return dept_icontains.fakultas, dept_icontains

    # Pastikan master 8 fakultas & 41 prodi UIN ada jika cocok di FACULTIES
    for _kf, fak_id, fak_nama, prodis in FACULTIES:
        for _kp, prodi_id, prodi_nama, _abbr in prodis:
            if prodi_nama.lower() == clean_name.lower():
                fac, _ = Faculty.objects.get_or_create(
                    id=fak_id,
                    defaults={"nama_fakultas": f"Fakultas {fak_nama}"},
                )
                dept, _ = Department.objects.get_or_create(
                    id=prodi_id,
                    defaults={"fakultas": fac, "nama_prodi": prodi_nama},
                )
                return fac, dept

    return None, None


def _cache_key(session_id: str) -> str:
    return f"asura:sia_captcha:{session_id}"


def start_sia_captcha_session(user: User) -> Dict[str, Any]:
    session = requests.Session()
    session.headers.update({"User-Agent": SIA_USER_AGENT, "Accept-Language": "id-ID,id;q=0.9"})
    try:
        r0 = session.get(SIA_BASE_URL, timeout=20, allow_redirects=True)
        if r0.status_code >= 400:
            raise SiaSyncError(f"Portal SIA UIN Sunan Kalijaga sedang tidak dapat diakses (HTTP {r0.status_code}).", status_code=502)
        img_bytes, mime = _fetch_captcha_bytes(session)
    except SiaSyncError:
        raise
    except requests.RequestException as exc:
        logger.warning("Gagal menghubungi SIA untuk CAPTCHA: %s", exc)
        raise SiaSyncError(
            "Tidak dapat terhubung ke server akademik.uin-suka.ac.id saat ini. Coba lagi beberapa saat.",
            status_code=502,
        ) from exc

    sia_session_id = secrets.token_urlsafe(24)
    cookies_dict = requests.utils.dict_from_cookiejar(session.cookies)
    cache.set(
        _cache_key(sia_session_id),
        {"user_id": user.pk, "cookies": cookies_dict},
        timeout=SIA_CAPTCHA_TTL_SECONDS,
    )

    data_uri = f"data:{mime};base64,{base64.b64encode(img_bytes).decode('ascii')}"
    nim = extract_nim_from_user(user) or ""
    return {
        "sia_session_id": sia_session_id,
        "captcha_image_data_uri": data_uri,
        "expires_in": SIA_CAPTCHA_TTL_SECONDS,
        "nim": nim,
    }


def execute_sia_sync_for_user(
    *,
    user: User,
    sia_session_id: str,
    password: str,
    captcha: str,
) -> Dict[str, Any]:
    nim = extract_nim_from_user(user)
    if not nim:
        raise SiaSyncError("NIM mahasiswa tidak ditemukan pada akun Anda.", status_code=400)

    cached = cache.get(_cache_key(sia_session_id))
    cache.delete(_cache_key(sia_session_id))  # Sekali pakai
    if not isinstance(cached, dict) or cached.get("user_id") != user.pk:
        raise SiaSyncError("Sesi CAPTCHA sudah kedaluwarsa. Klik muat ulang CAPTCHA lalu coba lagi.", status_code=400)

    session = requests.Session()
    session.headers.update({"User-Agent": SIA_USER_AGENT, "Accept-Language": "id-ID,id;q=0.9"})
    for ck_name, ck_val in (cached.get("cookies") or {}).items():
        session.cookies.set(ck_name, ck_val, domain="akademik.uin-suka.ac.id")

    logged_in = False
    try:
        r_login = session.post(
            urljoin(SIA_BASE_URL, "/open_login"),
            data={"logu1": nim, "logp1": password, "logc1": captcha.strip()},
            headers={"Referer": SIA_BASE_URL, "Origin": "https://akademik.uin-suka.ac.id"},
            timeout=25,
            allow_redirects=True,
        )
        dash = _follow_refresh(session, r_login)
        if "/mahasiswa" not in dash.url:
            # Cek pesan error dari halaman login SIA
            r_check = _follow_refresh(session, session.get(SIA_BASE_URL, timeout=15, allow_redirects=True))
            if "/mahasiswa" not in r_check.url:
                _rows, txt = parse_html_rows(r_check.text)
                err_line = ""
                for ln in txt.splitlines():
                    low = ln.lower()
                    if any(k in low for k in ("password salah", "captcha", "user tidak", "gagal login", "percobaan ke")):
                        err_line = ln.strip()
                        break
                raise SiaSyncError(
                    err_line or "Login SIA gagal. Pastikan kata sandi SIA dan angka CAPTCHA benar.",
                    status_code=400,
                )
            dash = r_check

        logged_in = True

        # Ambil 6 halaman akademik resmi dari sesi SIA aktif
        def _fetch_rows(path: str) -> List[List[str]]:
            resp = _follow_refresh(
                session,
                session.get(urljoin(SIA_BASE_URL, path), headers={"Referer": dash.url}, timeout=20),
            )
            rows, _ = parse_html_rows(resp.text)
            return rows

        ip_rows = _fetch_rows("/mahasiswa/ip-sejarah.html")
        khs_rows = _fetch_rows("/mahasiswa/khs-kumulatif.html")
        krs_rows = _fetch_rows("/mahasiswa/krssemua-lihat.html")
        bayar_rows = _fetch_rows("/mahasiswa/pembayaran-riwayat.html")
        tagihan_rows = _fetch_rows("/mahasiswa/tagihan-riwayat.html")
        bea_rows = _fetch_rows("/beasiswa/riwayat")
    except SiaSyncError:
        raise
    except requests.RequestException as exc:
        logger.warning("Gangguan koneksi ke SIA saat sinkronisasi nim=%s: %s", nim, exc)
        raise SiaSyncError(
            "Koneksi ke akademik.uin-suka.ac.id terputus saat menarik data. Silakan coba lagi.",
            status_code=502,
        ) from exc
    finally:
        password = ""  # noqa: F841 - kosongkan referensi lokal segera
        if logged_in:
            try:
                session.get(urljoin(SIA_BASE_URL, "/logout"), timeout=8)
            except Exception:
                pass
        session.close()

    ip_data = parse_ip_sejarah_rows(ip_rows)
    khs_data = parse_khs_kumulatif_rows(khs_rows)
    krs_data = parse_krs_lihat_rows(krs_rows)

    active_ta = ip_data.get("tahun_akademik") or ""
    active_sem_jenis = ip_data.get("semester_jenis") or ""
    ukt_status = parse_ukt_status_rows(bayar_rows, tagihan_rows, active_ta=active_ta, active_sem_jenis=active_sem_jenis)
    bea_aktif, bea_nama = parse_beasiswa_rows(bea_rows)

    final_ipk = khs_data.get("ipk_kumulatif")
    if final_ipk is None:
        final_ipk = krs_data.get("ipk_kumulatif")

    final_sks_lulus = khs_data.get("total_sks_lulus")
    if final_sks_lulus is None:
        final_sks_lulus = krs_data.get("total_sks_lulus")

    sks_ambil = krs_data.get("sks_ambil")
    if sks_ambil is None:
        sks_ambil = ip_data.get("sks_ambil_terakhir", 0)

    status_akademik = ip_data.get("status_akademik") or ("AKTIF" if (sks_ambil or krs_data.get("krs_courses")) else "AKTIF")

    with transaction.atomic():
        student = (
            Student.objects.select_related("user", "prodi", "fakultas").filter(user=user).first()
            or ensure_student_profile(user)
        )
        if student is None:
            raise SiaSyncError("Profil mahasiswa belum tersedia untuk disinkronkan.", status_code=400)

        update_fields: List[str] = []

        if ip_data.get("semester_aktif"):
            student.semester_aktif = int(ip_data["semester_aktif"])
            update_fields.append("semester_aktif")
        if active_ta:
            student.tahun_akademik = active_ta[:20]
            update_fields.append("tahun_akademik")
        if ip_data.get("tahun_masuk"):
            student.tahun_masuk = int(ip_data["tahun_masuk"])
            update_fields.append("tahun_masuk")
        if final_ipk is not None:
            student.ipk_kumulatif = final_ipk
            update_fields.append("ipk_kumulatif")
        if final_sks_lulus is not None:
            student.total_sks_lulus = int(final_sks_lulus)
            student.total_sks = int(final_sks_lulus) + int(sks_ambil or 0)
            update_fields.extend(["total_sks_lulus", "total_sks"])

        student.status_akademik = status_akademik
        student.status_pembayaran_ukt = ukt_status
        student.status_beasiswa_aktif = bool(bea_aktif)
        student.nama_beasiswa_aktif = bea_nama
        student.status_krs_skripsi = bool(krs_data.get("status_krs_skripsi", False))
        student.sia_synced_at = timezone.now()
        if krs_data.get("krs_courses"):
            student.krs_aktif_json = json.dumps(krs_data["krs_courses"], ensure_ascii=False)
            update_fields.append("krs_aktif_json")

        update_fields.extend([
            "status_akademik",
            "status_pembayaran_ukt",
            "status_beasiswa_aktif",
            "nama_beasiswa_aktif",
            "status_krs_skripsi",
            "sia_synced_at",
        ])

        prodi_raw = ip_data.get("prodi_raw") or ""
        matched_fac, matched_dept = _match_or_resolve_prodi(prodi_raw, student)
        if matched_fac and matched_dept:
            student.fakultas = matched_fac
            student.prodi = matched_dept
            update_fields.extend(["fakultas", "prodi"])

        student.save(update_fields=list(dict.fromkeys(update_fields)))

        sia_nama = (ip_data.get("nama") or "").strip()
        if sia_nama and user.nama.strip().lower() != sia_nama.lower():
            user.nama = sia_nama.title() if sia_nama.isupper() else sia_nama
            user.save(update_fields=["nama"])

    return {
        "nim": student.nim,
        "nama": user.nama,
        "prodi": prodi_raw or student.prodi.nama_prodi,
        "fakultas": student.fakultas.nama_fakultas,
        "jenjang": detect_jenjang_from_nim(student.nim),
        "semester_aktif": student.semester_aktif,
        "tahun_akademik": student.tahun_akademik,
        "ipk_kumulatif": float(student.ipk_kumulatif),
        "total_sks_lulus": student.total_sks_lulus,
        "sks_ambil": int(sks_ambil or 0),
        "status_akademik": student.status_akademik,
        "status_pembayaran_ukt": student.status_pembayaran_ukt,
        "status_beasiswa_aktif": student.status_beasiswa_aktif,
        "nama_beasiswa_aktif": student.nama_beasiswa_aktif or "",
        "status_krs_skripsi": student.status_krs_skripsi,
        "jumlah_mk_krs_aktif": len(krs_data.get("krs_courses") or []),
    }


class SiaCaptchaStartAPIView(APIView):
    permission_classes = [permissions.IsAuthenticated]
    authentication_classes = [CustomJWTAuthentication]

    def post(self, request):
        if not can_access_campus_documents(request.user) or request.user.role != "STUDENT":
            return Response(
                {
                    "status": "error",
                    "message": "Sinkronisasi SIA hanya tersedia untuk akun mahasiswa UIN Sunan Kalijaga Yogyakarta.",
                },
                status=status.HTTP_403_FORBIDDEN,
            )
        try:
            data = start_sia_captcha_session(request.user)
            return Response({"status": "success", **data}, status=status.HTTP_200_OK)
        except SiaSyncError as exc:
            return Response({"status": "error", "message": str(exc)}, status=exc.status_code)


class SiaSyncExecuteAPIView(APIView):
    permission_classes = [permissions.IsAuthenticated]
    authentication_classes = [CustomJWTAuthentication]

    def post(self, request):
        if not can_access_campus_documents(request.user) or request.user.role != "STUDENT":
            return Response(
                {
                    "status": "error",
                    "message": "Sinkronisasi SIA hanya tersedia untuk akun mahasiswa UIN Sunan Kalijaga Yogyakarta.",
                },
                status=status.HTTP_403_FORBIDDEN,
            )

        sia_session_id = str(request.data.get("sia_session_id") or "").strip()
        password = str(request.data.get("password") or "")
        captcha = str(request.data.get("captcha") or "").strip()

        if not sia_session_id or not password or not captcha:
            return Response(
                {
                    "status": "error",
                    "message": "Kata sandi SIA dan kode CAPTCHA wajib diisi.",
                },
                status=status.HTTP_400_BAD_REQUEST,
            )

        try:
            synced = execute_sia_sync_for_user(
                user=request.user,
                sia_session_id=sia_session_id,
                password=password,
                captcha=captcha,
            )
            from .views import _build_me_payload
            return Response(
                {
                    "status": "success",
                    "message": (
                        f"Data akademik berhasil disinkronkan dari SIA UIN Sunan Kalijaga "
                        f"(Semester {synced['semester_aktif']} · {synced['total_sks_lulus']} SKS Lulus · IPK {synced['ipk_kumulatif']:.2f})."
                    ),
                    "synced_data": synced,
                    "user": _build_me_payload(request.user),
                },
                status=status.HTTP_200_OK,
            )
        except SiaSyncError as exc:
            return Response({"status": "error", "message": str(exc)}, status=exc.status_code)
