import base64
import hashlib
import io
import os
import re
from typing import Dict, Any
from django.conf import settings
from django.utils import timezone
from .signature_storage import (
    resolve_signature_path_and_uri,
    humanize_jabatan,
    clean_fakultas_name,
)
from .custom_letter_ai import generate_custom_letter_body, _strip_redundant_header_footer


def normalize_signature_mode(raw: Any) -> str:
    val = str(raw or "").strip().lower()
    if val in ("wet", "basah", "ttd_basah", "manual"):
        return "wet"
    return "barcode"


def _get_uin_logo_src() -> str:
    logo_path = os.path.join(settings.BASE_DIR, "templates", "assets", "logo-uin-suka.jpg")
    if os.path.exists(logo_path):
        try:
            with open(logo_path, "rb") as f:
                b64 = base64.b64encode(f.read()).decode("ascii")
            return f"data:image/jpeg;base64,{b64}"
        except Exception:
            return logo_path
    return ""


def _build_qr_img_html(url: str, size_px: int = 74) -> str:
    try:
        import qrcode

        qr = qrcode.QRCode(box_size=6, border=1, error_correction=qrcode.constants.ERROR_CORRECT_M)
        qr.add_data(url)
        qr.make(fit=True)
        buf = io.BytesIO()
        qr.make_image(fill_color="black", back_color="white").save(buf, format="PNG")
        data = base64.b64encode(buf.getvalue()).decode("ascii")
        return f"<img src='data:image/png;base64,{data}' style='width: {size_px}px; height: {size_px}px;' />"
    except Exception:
        return ""


def _format_nip_uin(nip: str) -> str:
    s = re.sub(r"\s+", "", str(nip or "").strip())
    if len(s) == 18 and s.isdigit():
        return f"{s[:8]} {s[8:14]} {s[14]} {s[15:]}"
    return str(nip or "-").strip() or "-"


def clean_letter_body_text(raw_isi: str, is_custom: bool = False) -> str:
    text = str(raw_isi or "").replace("`", "").strip()
    text = re.sub(r"\*\*(.*?)\*\*", r"<b>\1</b>", text).replace("*", "")
    if is_custom:
        text = _strip_redundant_header_footer(text)
        cleaned_paras = [re.sub(r"\s{2,}", " ", p).strip() for p in text.splitlines() if p.strip()]
        return "\n".join(cleaned_paras).strip()
    slop_patterns = [
        r"Mahasiswa yang bersangkutan senantiasa menunjukkan iktikad baik[^.]*\.",
        r"Yang bersangkutan merupakan mahasiswa yang berkelakuan baik dan mematuhi[^.]*\.",
        r"Surat keterangan ini diberikan kepada mahasiswa bersangkutan untuk dipergunakan sebagai Mahasiswa Aktif serta melengkapi berkas administrasi yang dipersyaratkan\.",
    ]
    for pat in slop_patterns:
        text = re.sub(pat, "", text, flags=re.IGNORECASE)
    cleaned_paras = []
    for para in text.splitlines():
        p = re.sub(r"\s{2,}", " ", para).strip()
        if not p:
            continue
        if re.match(
            r"^(Nomor\s*:|Lamp\.?\s*:|Hal\s*:|Perihal\s*:|Yogyakarta,\s*\d+|Ass?alamu'?alaikum|Wass?alamu'?alaikum|Demikian(lah)?\s+surat|Atas\s+perhatian\s+dan\s+kerja\s*samanya|KEMENTERIAN\s+AGAMA|UNIVERSITAS\s+ISLAM\s+NEGERI|FAKULTAS\s+)",
            p,
            flags=re.IGNORECASE,
        ):
            continue
        cleaned_paras.append(p)
    return "\n".join(cleaned_paras).strip()


def _resolve_faculty_kop_meta(context_data: Dict[str, Any], fakultas_clean: str) -> Dict[str, str]:
    try:
        from accounts.campus_master import get_faculty_meta
        return get_faculty_meta(context_data.get("fakultas_id") or fakultas_clean)
    except Exception:
        return {"telp": "(0274) 589621", "fax": "(0274) 586117", "website": "http://saintek.uin-suka.ac.id"}


def generate_and_save_official_pdf(context_data: Dict[str, Any]) -> str:
    nomor_surat = str(context_data.get("nomor_surat") or "-")
    nama_mhs = str(context_data.get("nama_mahasiswa") or "-")
    nim_mhs = str(context_data.get("nim") or "-")
    prodi_mhs = str(context_data.get("program_studi") or "-")
    fakultas_clean = clean_fakultas_name(context_data.get("fakultas") or "Sains dan Teknologi")
    semester_mhs = str(context_data.get("semester_aktif") or "-")
    tahun_akademik = str(context_data.get("tahun_akademik") or "-")
    raw_isi = str(context_data.get("final_approved_content") or context_data.get("isi_surat") or "")
    payload = context_data.get("payload") or {}
    surat_id = context_data.get("id") or context_data.get("surat_request_id")
    kode_surat = str(context_data.get("kode_surat") or payload.get("kode_surat") or "").upper()
    is_custom = bool(
        context_data.get("is_custom_personal")
        or payload.get("_is_custom_personal")
        or kode_surat.startswith("CUSTOM")
    )
    is_sakit = kode_surat == "CUSTOM-SAKIT" or "sakit" in str(context_data.get("nama_surat") or "").lower()
    isi_clean = clean_letter_body_text(raw_isi, is_custom=is_custom)

    try:
        from accounts.campus_master import detect_jenjang_from_nim
        jenjang_mhs = detect_jenjang_from_nim(nim_mhs)
    except Exception:
        jenjang_mhs = "Sarjana"

    if is_custom and (
        not isi_clean
        or "fakultas teknik universitas yang bersangkutan" in isi_clean.lower()
        or "mahasiswa bersangkutan" in isi_clean.lower()
        or "kelengkapan administratif" in isi_clean.lower()
    ):
        class _DummyStu:
            nim = nim_mhs
            class user:
                nama = nama_mhs
            class prodi:
                nama_prodi = prodi_mhs
        isi_clean = clean_letter_body_text(
            generate_custom_letter_body(
                _DummyStu(),
                payload_data=payload,
                user_prompt_context=str(context_data.get("nama_surat") or ""),
                kode_surat="CUSTOM-SAKIT" if is_sakit else "CUSTOM-UMUM",
            ),
            is_custom=True,
        )

    if is_custom:
        from .custom_letter_ai import derive_custom_title
        nama_surat = derive_custom_title(
            payload,
            fallback_text="",
            default="Surat Izin Sakit" if is_sakit else "Surat Pribadi",
        )
    else:
        nama_surat = str(payload.get("judul_surat") or context_data.get("nama_surat") or "SURAT KETERANGAN")

    tujuan_surat = str(
        payload.get("dosen_tujuan")
        or payload.get("instansi_tujuan")
        or payload.get("nama_instansi_tujuan")
        or payload.get("penerima")
        or payload.get("tujuan")
        or ""
    ).strip()
    alamat_tujuan = str(payload.get("alamat_instansi") or payload.get("alamat_tujuan") or "Tempat").strip()
    _bulan = [
        "Januari", "Februari", "Maret", "April", "Mei", "Juni",
        "Juli", "Agustus", "September", "Oktober", "November", "Desember",
    ]
    _now = timezone.localtime(timezone.now()) if timezone.is_aware(timezone.now()) else timezone.now()
    tanggal_surat = str(context_data.get("tanggal_surat") or f"{_now.day:02d} {_bulan[_now.month - 1]} {_now.year}")
    kota_surat = str(context_data.get("kota_surat") or os.environ.get("UNIVERSITY_CITY", "Yogyakarta"))

    sig_local_path, sig_data_uri = resolve_signature_path_and_uri(
        surat_id=surat_id,
        lecturer=None if is_custom else context_data.get("lecturer"),
        context_data={**payload, **context_data},
    )
    if sig_local_path and os.path.exists(sig_local_path):
        sig_block_html = f"<div style='margin: 6px 0 4px 0;'><img src='{sig_local_path}' style='height: 78px; max-width: 210px; width: auto;' /></div>"
    elif sig_data_uri:
        sig_block_html = f"<div style='margin: 6px 0 4px 0;'><img src='{sig_data_uri}' style='height: 78px; max-width: 210px; width: auto;' /></div>"
    else:
        sig_block_html = ""

    paragraphs_html = "".join(
        f"<p style='text-align: justify; margin: 0 0 10px 0; line-height: 1.55;'>{p.strip()}</p>"
        for p in isi_clean.splitlines()
        if p.strip()
    ) or f"<p style='text-align: justify; line-height: 1.55;'>{isi_clean}</p>"

    if is_custom:
        yth_block = ""
        if tujuan_surat:
            yth_clean = re.sub(r"^(?:kepada\s+)?yth\.?\s*", "", tujuan_surat, flags=re.IGNORECASE).strip()
            yth_block = (
                f"<div style='margin-bottom: 18px; line-height: 1.5;'>"
                f"Kepada Yth.<br/><b>{yth_clean}</b><br/>di {alamat_tujuan}</div>"
            )
        requester_role = str(context_data.get("requester_role") or "STUDENT").upper()
        id_footer_label = "NIP." if requester_role == "LECTURER" else "NIM."
        nim_footer_html = f"<br/><span style='font-size: 10.5pt; color: #333333;'>{id_footer_label} {nim_mhs}</span>" if is_sakit else ""
        custom_sig = sig_block_html or "<br/><br/><br/><br/>"
        html_doc = f"""<!DOCTYPE html>
<html>
<head><meta charset="UTF-8"><style>@page {{ size: A4; margin: 2.2cm; }}</style></head>
<body style="font-family: Times, serif; font-size: 11.5pt; color: #000000;">
  {yth_block}
  <div style="text-align: center; margin: 10px 0 20px 0;">
    <div style="font-size: 12.5pt; font-weight: bold; text-decoration: underline;">{nama_surat.upper()}</div>
  </div>
  <div style="margin-bottom: 24px;">{paragraphs_html}</div>
  <br/>
  <table style="width: 100%;">
    <tr>
      <td style="width: 56%;"></td>
      <td style="width: 44%; text-align: left; vertical-align: top;">
        {kota_surat}, {tanggal_surat}<br/>
        Hormat saya,
        {custom_sig}
        <b><u>{nama_mhs}</u></b>{nim_footer_html}
      </td>
    </tr>
  </table>
</body>
</html>"""
    else:
        kop_meta = _resolve_faculty_kop_meta(context_data, fakultas_clean)
        logo_src = _get_uin_logo_src()
        logo_cell = (
            f"<td style='width: 78px; vertical-align: middle; text-align: center; padding-right: 6px;'>"
            f"<img src='{logo_src}' style='width: 66px; height: auto;' /></td>"
            if logo_src else ""
        )
        raw_jabatan = (
            payload.get("_signer_jabatan")
            or context_data.get("jabatan_penandatangan")
            or f"Dekan Fakultas {fakultas_clean}"
        )
        jabatan_pejabat = humanize_jabatan(raw_jabatan, fakultas_clean)
        nama_pejabat = str(
            payload.get("_signer_nama")
            or context_data.get("nama_penandatangan")
            or "Prof. Dr. Dra. Hj. Khurul Wardati, M.Si."
        )
        nip_pejabat = _format_nip_uin(payload.get("_signer_nip") or context_data.get("nip_penandatangan") or "-")
        qr_url = str(context_data.get("qr_verification_code") or context_data.get("qr_code_url") or nomor_surat)
        qr_img_html = _build_qr_img_html(qr_url, size_px=74)
        valid_id = (
            re.sub(r"[^a-zA-Z0-9]", "", qr_url.rstrip("/").split("/")[-1])[:14].lower()
            or hashlib.sha1(nomor_surat.encode("utf-8")).hexdigest()[:14]
        )

        kop_html = f"""
        <table style="width: 100%; border-collapse: collapse; margin-bottom: 4px;">
          <tr>
            {logo_cell}
            <td style="text-align: center; vertical-align: middle; line-height: 1.25;">
              <div style="font-size: 11.5pt; font-weight: bold;">KEMENTERIAN AGAMA REPUBLIK INDONESIA</div>
              <div style="font-size: 11.5pt; font-weight: bold;">UNIVERSITAS ISLAM NEGERI SUNAN KALIJAGA YOGYAKARTA</div>
              <div style="font-size: 11.5pt; font-weight: bold;">FAKULTAS {fakultas_clean.upper()}</div>
              <div style="font-size: 9pt; margin-top: 2px;">Jl. Marsda Adisucipto Yogyakarta 55281</div>
              <div style="font-size: 9pt;">Telepon {kop_meta.get('telp', '(0274) 589621')}, Faksimili {kop_meta.get('fax', '(0274) 586117')}</div>
              <div style="font-size: 9pt;">Website : {kop_meta.get('website', 'http://saintek.uin-suka.ac.id')}</div>
            </td>
          </tr>
        </table>
        <div style="border-top: 2.5px solid #000000; border-bottom: 0.8px solid #000000; height: 2px; margin-bottom: 14px;"></div>
        """

        is_surat_keterangan = kode_surat.startswith("SK-") or (
            not kode_surat.startswith(("SI-", "SR-")) and "keterangan" in nama_surat.lower()
        )
        requester_role = str(context_data.get("requester_role") or "STUDENT").upper()

        if requester_role == "LECTURER":
            biodata_rows = (
                f"<tr><td style='width: 155px; padding: 2px 0;'>Nama</td><td style='width: 12px;'>:</td><td><b>{nama_mhs}</b></td></tr>"
                f"<tr><td style='padding: 2px 0;'>NIP</td><td>:</td><td>{nim_mhs}</td></tr>"
                f"<tr><td style='padding: 2px 0;'>Program Studi</td><td>:</td><td>{prodi_mhs}</td></tr>"
                f"<tr><td style='padding: 2px 0;'>Fakultas</td><td>:</td><td>Fakultas {fakultas_clean}</td></tr>"
            )
        else:
            biodata_rows = (
                f"<tr><td style='width: 155px; padding: 2px 0;'>Nama</td><td style='width: 12px;'>:</td><td><b>{nama_mhs}</b></td></tr>"
                f"<tr><td style='padding: 2px 0;'>NIM</td><td>:</td><td>{nim_mhs}</td></tr>"
                f"<tr><td style='padding: 2px 0;'>Semester</td><td>:</td><td>{semester_mhs}</td></tr>"
                f"<tr><td style='padding: 2px 0;'>Program Studi</td><td>:</td><td>{prodi_mhs}</td></tr>"
                f"<tr><td style='padding: 2px 0;'>Jenjang</td><td>:</td><td>{jenjang_mhs}</td></tr>"
                f"<tr><td style='padding: 2px 0;'>Tahun Akademik</td><td>:</td><td>{tahun_akademik}</td></tr>"
            )

        if is_surat_keterangan:
            body_section = f"""
            <div style="text-align: center; margin: 10px 0 16px 0;">
              <div style="font-size: 12pt; font-weight: bold; text-decoration: underline;">SURAT KETERANGAN</div>
              <div style="font-size: 11pt; margin-top: 2px;">Nomor : {nomor_surat}</div>
            </div>
            <p style="text-align: justify; margin: 0 0 10px 0; line-height: 1.55;">
              Dekan Fakultas {fakultas_clean} Universitas Islam Negeri Sunan Kalijaga Yogyakarta menerangkan bahwa :
            </p>
            <table style="width: 100%; border-collapse: collapse; margin: 0 0 12px 24px; font-size: 11pt;">
              {biodata_rows}
            </table>
            <div style="margin-bottom: 10px;">{paragraphs_html}</div>
            <p style="text-align: justify; margin: 0 0 16px 0; line-height: 1.55;">
              Demikian surat keterangan ini dibuat untuk dapat dipergunakan sebagaimana mestinya.
            </p>
            """
        else:
            hal_clean = re.sub(r"^Surat\s+", "", nama_surat, flags=re.IGNORECASE).strip() or nama_surat
            yth_target = re.sub(r"^(?:kepada\s+)?yth\.?\s*", "", tujuan_surat or "Pimpinan Instansi Tujuan", flags=re.IGNORECASE).strip()
            waktu_line = ""
            if payload.get("tanggal_mulai") and payload.get("tanggal_selesai"):
                waktu_line = f"<tr><td style='padding: 2px 0;'>Waktu</td><td>:</td><td>{payload.get('tanggal_mulai')} s.d. {payload.get('tanggal_selesai')}</td></tr>"
            elif payload.get("tanggal_mulai"):
                waktu_line = f"<tr><td style='padding: 2px 0;'>Tanggal</td><td>:</td><td>{payload.get('tanggal_mulai')}</td></tr>"
            body_section = f"""
            <table style="width: 100%; border-collapse: collapse; margin-bottom: 12px; font-size: 11pt;">
              <tr><td style="width: 68px; padding: 1.5px 0;">Nomor</td><td style="width: 12px;">:</td><td>{nomor_surat}</td></tr>
              <tr><td style="padding: 1.5px 0;">Lamp.</td><td>:</td><td>-</td></tr>
              <tr><td style="padding: 1.5px 0;">Hal</td><td>:</td><td><b>{hal_clean}</b></td></tr>
            </table>
            <div style="margin: 0 0 12px 0; font-size: 11pt; line-height: 1.45;">
              Kepada:<br/>Yth. {yth_target}<br/>di {alamat_tujuan}
            </div>
            <p style="margin: 0 0 8px 0; font-style: italic;">Assalamualaikum Wr. Wb.</p>
            <div style="margin-bottom: 10px;">{paragraphs_html}</div>
            <table style="width: 100%; border-collapse: collapse; margin: 0 0 12px 24px; font-size: 11pt;">
              {biodata_rows}
              {waktu_line}
            </table>
            <p style="text-align: justify; margin: 0 0 8px 0; line-height: 1.55;">
              Demikian surat ini kami sampaikan. Atas perhatian dan kerja sama Bapak/Ibu, kami ucapkan terima kasih.
            </p>
            <p style="margin: 0 0 14px 0; font-style: italic;">Wassalamualaikum Wr. Wb.</p>
            """

        jab_low = jabatan_pejabat.lower()
        is_an_dekan = not any(k in jab_low for k in ("dekan", "direktur", "rektor", "koordinator"))
        an_line = "a.n. Dekan<br/>" if is_an_dekan else ""
        signature_mode = normalize_signature_mode(
            context_data.get("signature_mode") or payload.get("_signature_mode")
        )
        if signature_mode == "wet":
            right_sig_center = sig_block_html or "<div style='height: 68px; line-height: 68px;'>&nbsp;</div>"
            footer_verify_line = ""
        else:
            right_sig_center = (
                f"<div style='margin: 6px 0 6px 0;'>{qr_img_html}"
                f"<div style='font-family: Courier, monospace; font-size: 7.5pt; color: #333333; margin-top: 2px;'>{valid_id}</div>"
                f"</div>"
            )
            footer_verify_line = (
                "<br/><i>Untuk membuktikan keaslian surat, silakan pindai QR-Code yang tertera dalam surat.</i>"
            )

        html_doc = f"""<!DOCTYPE html>
<html>
<head>
<meta charset="UTF-8">
<style>
  @page {{
    size: A4;
    margin: 1.8cm 2.1cm 2.2cm 2.1cm;
    @frame footer_frame {{
      -pdf-frame-content: uin_footer;
      left: 2.1cm;
      right: 2.1cm;
      bottom: 0.9cm;
      height: 1.1cm;
    }}
  }}
</style>
</head>
<body style="font-family: Times, serif; font-size: 11pt; color: #000000; line-height: 1.45;">
  {kop_html}
  {body_section}
  <table style="width: 100%; border-collapse: collapse; margin-top: 8px;">
    <tr>
      <td style="width: 50%; vertical-align: bottom; font-size: 8pt; color: #333333;"></td>
      <td style="width: 50%; vertical-align: top; text-align: left; font-size: 11pt; line-height: 1.4;">
        {kota_surat}, {tanggal_surat}<br/>
        {an_line}{jabatan_pejabat},<br/>
        {right_sig_center}
        <b><u>{nama_pejabat}</u></b><br/>
        NIP. {nip_pejabat}
      </td>
    </tr>
  </table>
  <div id="uin_footer" style="border-top: 0.7px solid #666666; padding-top: 4px; font-size: 7.5pt; color: #444444;">
    <table style="width: 100%; border-collapse: collapse;">
      <tr>
        <td style="text-align: left;">
          Diterbitkan melalui Sistem Informasi Surat UIN Sunan Kalijaga Yogyakarta (ASURA){footer_verify_line}
        </td>
        <td style="text-align: right; vertical-align: top; width: 40px;">1/1</td>
      </tr>
    </table>
  </div>
</body>
</html>"""

    from xhtml2pdf import pisa
    buf = io.BytesIO()
    res = pisa.CreatePDF(html_doc, dest=buf, encoding="utf-8")
    if res.err or not buf.getvalue():
        raise RuntimeError(f"xhtml2pdf gagal merender PDF (err={res.err})")
    pdf_bytes = buf.getvalue()
    pdf_dir = os.path.join(settings.BASE_DIR, "media", "generated_pdf")
    os.makedirs(pdf_dir, exist_ok=True)
    nomor_clean = nomor_surat.replace("/", "_")
    named_path = os.path.join(pdf_dir, f"surat_{nomor_clean}.pdf")
    with open(named_path, "wb") as f_out:
        f_out.write(pdf_bytes)
    if surat_id:
        id_path = os.path.join(pdf_dir, f"surat_{surat_id}.pdf")
        with open(id_path, "wb") as f_id:
            f_id.write(pdf_bytes)
        return f"/api/surat/requests/{surat_id}/preview-pdf/"
    return f"/media/generated_pdf/surat_{nomor_clean}.pdf"
