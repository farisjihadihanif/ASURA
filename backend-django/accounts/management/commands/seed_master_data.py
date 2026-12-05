import hashlib
import random
import re
from decimal import Decimal
from django.core.management.base import BaseCommand
from django.contrib.auth.hashers import make_password
from django.db import transaction
from django.db.models import Q

from accounts.models import Course, Department, Faculty, Lecturer, Student, StudentCourse, User
from accounts.campus_master import (
    ANGKATAN_LIST,
    CORE_COURSES,
    FACULTIES,
    FARIS_NIM,
    KAPRODI_IF_NIP,
    PA_FARIS_NIP,
    SHARED_COURSES,
    academic_year_and_semester,
    build_nim,
    get_faculty_display_name,
    load_master_csv,
    parse_nim,
    person_name,
)
from accounts.provenance import has_deterministic_seed_signature
from surat.services.campus_catalog import ensure_campus_surat_types

DEFAULT_PW_HASH = make_password("asura123")


def _stable_nonip_key(fakultas_id: str, nama_lengkap: str) -> str:
    raw = f"{fakultas_id.strip().upper()}|{re.sub(r'[^a-z0-9]', '', nama_lengkap.lower())}"
    digest = hashlib.sha1(raw.encode("utf-8")).hexdigest()[:10].upper()
    return f"NONIP-{digest}"


def _upsert_user(nip_nim: str, nama: str, role: str = "STUDENT") -> User:
    """Helper idempoten (juga dipakai unit test accounts/test_admin.py)."""
    user = User.objects.filter(Q(nip_nim=nip_nim) | Q(id=nip_nim)).first()
    if user is None:
        user = User.objects.create(
            id=nip_nim,
            nip_nim=nip_nim,
            nama=nama,
            role=role,
            password=DEFAULT_PW_HASH,
            account_origin=User.AccountOrigin.SEED_IMPORT,
        )
    else:
        changed = []
        if not user.nip_nim:
            user.nip_nim = nip_nim
            changed.append("nip_nim")
        if (
            user.account_origin == User.AccountOrigin.UNKNOWN
            and has_deterministic_seed_signature(user)
        ):
            user.account_origin = User.AccountOrigin.SEED_IMPORT
            changed.append("account_origin")
        if changed:
            user.save(update_fields=changed)
    return user


def _migrate_legacy_fake_faculties():
    """Pindahkan data yang masih menempel di fakultas/prodi dummy lama (FT/FK/FST-TE/FST-AG) ke data resmi UIN."""
    fst = Faculty.objects.filter(id="FST").first()
    fst_if = Department.objects.filter(id="FST-IF").first()
    if not fst or not fst_if:
        return

    legacy_fac_ids = ("FT", "FK")
    valid_prodi_ids = {pid for _kf, _fid, _fn, prodis in FACULTIES for _kp, pid, _pn, _ab in prodis}
    legacy_dept_ids = list(
        Department.objects.filter(
            Q(fakultas_id__in=legacy_fac_ids) | ~Q(id__in=valid_prodi_ids)
        ).values_list("id", flat=True)
    )

    if legacy_dept_ids:
        for stu in Student.objects.filter(
            Q(fakultas_id__in=legacy_fac_ids) | Q(prodi_id__in=legacy_dept_ids)
        ).select_related("user"):
            target_fac, target_dept = fst, fst_if
            parsed = parse_nim(stu.nim)
            if parsed:
                for kode_fak, fak_id, _fn, prodis in FACULTIES:
                    if kode_fak == parsed["kode_fakultas"]:
                        fac_obj = Faculty.objects.filter(id=fak_id).first()
                        if fac_obj:
                            target_fac = fac_obj
                            for kp, pid, _pn, _ab in prodis:
                                if kp == parsed["kode_prodi"]:
                                    dept_obj = Department.objects.filter(id=pid).first()
                                    if dept_obj:
                                        target_dept = dept_obj
                                        break
                            else:
                                first_d = Department.objects.filter(fakultas=fac_obj, id__in=valid_prodi_ids).first()
                                if first_d:
                                    target_dept = first_d
                        break
            stu.fakultas = target_fac
            stu.prodi = target_dept
            stu.save(update_fields=["fakultas", "prodi"])

        Lecturer.objects.filter(
            Q(fakultas_id__in=legacy_fac_ids) | Q(prodi_id__in=legacy_dept_ids)
        ).update(fakultas=fst, prodi=fst_if)

        try:
            from surat.models import SuratNumberCounter
            SuratNumberCounter.objects.filter(
                Q(fakultas_id__in=legacy_fac_ids) | Q(prodi_id__in=legacy_dept_ids)
            ).update(fakultas=None, prodi=None)
        except Exception:
            pass

        Department.objects.filter(id__in=legacy_dept_ids).delete()

    Faculty.objects.filter(id__in=legacy_fac_ids).delete()


class Command(BaseCommand):
    help = (
        "Mengisi master data resmi UIN Sunan Kalijaga Yogyakarta dari CSV terverifikasi "
        "(9 fakultas termasuk FKIK + Pascasarjana + Rektorat, 55 prodi, 739 dosen & pejabat aktif, "
        "penandatangan resmi, mahasiswa contoh, dan 13 surat kampus autosurat + Surat Umum)."
    )

    def add_arguments(self, parser):
        parser.add_argument("--skip-if-seeded", action="store_true", help="Lewati bila master data UIN resmi terbaru sudah terisi.")
        parser.add_argument("--wipe", action="store_true", help="Hapus user/fakultas/prodi/matkul lama sebelum seed.")

    def handle(self, *args, **opts):
        if (
            opts.get("skip_if_seeded")
            and Faculty.objects.filter(id="FST").exists()
            and Faculty.objects.filter(id="FKIK").exists()
            and Faculty.objects.filter(id="PPS").exists()
            and Faculty.objects.filter(id="REKTORAT").exists()
            and not Faculty.objects.filter(id="FT").exists()
            and Lecturer.objects.filter(id=f"L-{KAPRODI_IF_NIP}").exists()
            and Lecturer.objects.count() >= 700
            and Student.objects.filter(nim=FARIS_NIM, prodi_id="FST-IF").exists()
        ):
            self.stdout.write("Master data resmi UIN Sunan Kalijaga (v2 real dataset) sudah terisi — dilewati.")
            return
        self._seed(opts)

    @transaction.atomic
    def _seed(self, opts):
        if opts.get("wipe"):
            StudentCourse.objects.all().delete()
            Student.objects.all().delete()
            Lecturer.objects.all().delete()
            Course.objects.all().delete()
            Department.objects.all().delete()
            Faculty.objects.all().delete()
            User.objects.exclude(is_superuser=True).exclude(role="ADMIN").delete()

        ensure_campus_surat_types(force=True)
        rnd = random.Random(2026)

        # 1. Seed 11 Unit / Fakultas & 55 Prodi resmi UIN Sunan Kalijaga
        fac_map: dict[str, Faculty] = {}
        dept_map: dict[str, Department] = {}
        default_dept_by_fac: dict[str, Department] = {}
        courses_by_prodi: dict[str, dict[int, list[Course]]] = {}

        fak_csv = {r["fakultas_id"].strip(): r for r in load_master_csv("data_fakultas.csv") if r.get("fakultas_id")}
        existing_courses = {c.kode_matkul: c for c in Course.objects.all()}
        new_courses: list[Course] = []
        upd_courses: list[Course] = []

        n_prodi = n_course = 0
        for _kode_fak, fak_id, fak_nama, prodis in FACULTIES:
            csv_meta = fak_csv.get(fak_id) or {}
            display_name = (csv_meta.get("nama_fakultas") or "").strip() or get_faculty_display_name(fak_id, fak_nama)
            faculty, _ = Faculty.objects.update_or_create(
                id=fak_id,
                defaults={"nama_fakultas": display_name},
            )
            fac_map[fak_id] = faculty

            for p_idx, (_kode_prodi, prodi_id, prodi_nama, _abbr) in enumerate(prodis):
                dept, _ = Department.objects.update_or_create(
                    id=prodi_id,
                    defaults={"fakultas": faculty, "nama_prodi": prodi_nama},
                )
                dept_map[prodi_id] = dept
                if p_idx == 0:
                    default_dept_by_fac[fak_id] = dept
                n_prodi += 1

                if fak_id != "REKTORAT":
                    core = CORE_COURSES[prodi_id]
                    courses_by_sem = {}
                    for sem in range(1, 9):
                        specs = [
                            (f"{prodi_id}-{sem}01", core[(sem - 1) * 2], 3),
                            (f"{prodi_id}-{sem}02", core[(sem - 1) * 2 + 1], 3),
                            (f"{prodi_id}-{sem}03", SHARED_COURSES[sem - 1], 2),
                        ]
                        courses_by_sem[sem] = []
                        for kode, nama, sks in specs:
                            c = existing_courses.get(kode)
                            if c is None:
                                c = Course(kode_matkul=kode, nama_matkul=nama, sks=sks, prodi=dept)
                                new_courses.append(c)
                                existing_courses[kode] = c
                            else:
                                if c.nama_matkul != nama or c.sks != sks or c.prodi_id != dept.id:
                                    c.nama_matkul = nama
                                    c.sks = sks
                                    c.prodi = dept
                                    upd_courses.append(c)
                            courses_by_sem[sem].append(c)
                            n_course += 1
                    courses_by_prodi[prodi_id] = courses_by_sem

        if new_courses:
            Course.objects.bulk_create(new_courses, batch_size=300)
        if upd_courses:
            Course.objects.bulk_update(upd_courses, ["nama_matkul", "sks", "prodi"], batch_size=300)

        # 2. Seed seluruh dosen & pejabat resmi dari accounts/data/data_dosen.csv (739 orang unik!)
        dosen_csv = load_master_csv("data_dosen.csv")
        pen_csv = load_master_csv("data_penandatangan_fakultas.csv")
        pej_csv = load_master_csv("data_pejabat_kampus.csv")

        existing_users_by_id = {u.id: u for u in User.objects.all()}
        existing_users_by_nip = {u.nip_nim: u for u in existing_users_by_id.values() if u.nip_nim}
        existing_lecs_by_id = {l.id: l for l in Lecturer.objects.select_related("user").all()}
        existing_lecs_by_uid = {l.user_id: l for l in existing_lecs_by_id.values()}

        keep_lec_ids: set[str] = set()
        lec_by_nip: dict[str, Lecturer] = {}
        lec_by_norm_name: dict[str, Lecturer] = {}
        lecs_by_prodi: dict[str, list[Lecturer]] = {}
        lecs_by_fac: dict[str, list[Lecturer]] = {}

        def _norm_key(name: str) -> str:
            return re.sub(r"[^a-z]", "", (name or "").lower())

        new_users: list[User] = []
        new_lecs: list[Lecturer] = []
        updated_users: list[User] = []
        updated_lecs: list[Lecturer] = []
        pending_lec_records: list[tuple[dict, User, Faculty, Department, str, list[str]]] = []
        seen_uids: set[str] = set()

        for row in dosen_csv:
            fid = (row.get("fakultas_id") or "").strip()
            if fid not in fac_map:
                continue
            faculty = fac_map[fid]
            pid = (row.get("prodi_id") or "").strip()
            dept = dept_map.get(pid) or default_dept_by_fac[fid]

            nip = re.sub(r"\s+", "", (row.get("nip") or "")).strip()
            nama = (row.get("nama_lengkap") or "").strip()
            if not nama:
                continue
            jabs = [j.strip() for j in (row.get("jabatan_struktural") or "").split(";") if j.strip()]

            if nip and len(nip) == 18 and nip.isdigit():
                uid = nip
                lid = f"L-{nip}"
                nip_val = nip
            else:
                stable = _stable_nonip_key(fid, nama)
                uid = f"U-{stable}"
                lid = f"L-{stable}"
                nip_val = None

            user = (existing_users_by_nip.get(nip_val) if nip_val else None) or existing_users_by_id.get(uid)
            if user is None:
                user = User(
                    id=uid,
                    nip_nim=nip_val,
                    nama=nama,
                    role="LECTURER",
                    password=DEFAULT_PW_HASH,
                    account_origin=User.AccountOrigin.SEED_IMPORT,
                )
                new_users.append(user)
                existing_users_by_id[uid] = user
                if nip_val:
                    existing_users_by_nip[nip_val] = user
            else:
                changed = False
                if user.nama != nama and user.account_origin in (User.AccountOrigin.SEED_IMPORT, User.AccountOrigin.UNKNOWN):
                    user.nama = nama
                    changed = True
                if nip_val and not user.nip_nim and nip_val not in existing_users_by_nip:
                    user.nip_nim = nip_val
                    existing_users_by_nip[nip_val] = user
                    changed = True
                if changed:
                    updated_users.append(user)

            if user.id in seen_uids:
                continue
            seen_uids.add(user.id)
            pending_lec_records.append((row, user, faculty, dept, lid, jabs))

        if new_users:
            User.objects.bulk_create(new_users, batch_size=250)
        if updated_users:
            User.objects.bulk_update(updated_users, ["nama", "nip_nim"], batch_size=250)

        for row, user, faculty, dept, lid, jabs in pending_lec_records:
            lec = existing_lecs_by_uid.get(user.id) or existing_lecs_by_id.get(lid)
            if lec is None:
                lec = Lecturer(
                    id=lid,
                    user=user,
                    fakultas=faculty,
                    prodi=dept,
                    jabatan_struktural=jabs,
                )
                new_lecs.append(lec)
                existing_lecs_by_id[lid] = lec
                existing_lecs_by_uid[user.id] = lec
            else:
                lec.user = user
                lec.fakultas = faculty
                lec.prodi = dept
                lec.jabatan_struktural = jabs
                updated_lecs.append(lec)

            keep_lec_ids.add(lec.id)
            if user.nip_nim:
                lec_by_nip[user.nip_nim] = lec
            lec_by_norm_name[_norm_key(user.nama)] = lec
            lecs_by_prodi.setdefault(dept.id, []).append(lec)
            lecs_by_fac.setdefault(faculty.id, []).append(lec)

        if new_lecs:
            Lecturer.objects.bulk_create(new_lecs, batch_size=250)
        if updated_lecs:
            Lecturer.objects.bulk_update(updated_lecs, ["user", "fakultas", "prodi", "jabatan_struktural"], batch_size=250)

        # 3. Petakan Pejabat Penandatangan Resmi ke relasi Faculty & Department
        def _find_lec(nip_raw: str, nama_raw: str):
            nip_c = re.sub(r"\s+", "", (nip_raw or "")).strip()
            if nip_c and nip_c in lec_by_nip:
                return lec_by_nip[nip_c]
            return lec_by_norm_name.get(_norm_key(nama_raw))

        for r in pen_csv:
            fid = (r.get("fakultas_id") or "").strip()
            kode_jab = (r.get("kode_jabatan") or "").strip().upper()
            pid = (r.get("prodi_id") or "").strip()
            lec = _find_lec(r.get("nip", ""), r.get("nama_lengkap", ""))
            if not lec or fid not in fac_map:
                continue
            fac_obj = fac_map[fid]
            if kode_jab in ("DEKAN", "DIREKTUR"):
                fac_obj.dekan = lec
            elif kode_jab in ("WADEK_1", "WAKIL_DIREKTUR"):
                fac_obj.wadek_1 = lec
            elif kode_jab == "WADEK_3":
                fac_obj.wadek_3 = lec
            elif kode_jab == "KABAG_TU" and fid == "PPS" and not fac_obj.wadek_3_id:
                fac_obj.wadek_3 = lec
            elif kode_jab == "KAPRODI" and pid in dept_map:
                dept_map[pid].kaprodi = lec

        if "REKTORAT" in fac_map:
            rek_fac = fac_map["REKTORAT"]
            for r in pej_csv:
                kj = (r.get("kode_jabatan") or "").strip().upper()
                lec = _find_lec(r.get("nip", ""), r.get("nama_lengkap", ""))
                if not lec:
                    continue
                if kj == "REKTOR":
                    rek_fac.dekan = lec
                elif kj == "WAKIL_REKTOR_1":
                    rek_fac.wadek_1 = lec
                elif kj == "WAKIL_REKTOR_3":
                    rek_fac.wadek_3 = lec

        if "FKIK" in fac_map and not fac_map["FKIK"].dekan_id:
            fkik_pool = lecs_by_fac.get("FKIK") or []
            if fkik_pool:
                fac_map["FKIK"].dekan = fkik_pool[0]
                if len(fkik_pool) > 1:
                    fac_map["FKIK"].wadek_1 = fkik_pool[1]
                if len(fkik_pool) > 2:
                    fac_map["FKIK"].wadek_3 = fkik_pool[2]
                if not fkik_pool[0].jabatan_struktural:
                    fkik_pool[0].jabatan_struktural = ["Koordinator Fakultas Kedokteran dan Ilmu Kesehatan"]
                    fkik_pool[0].save(update_fields=["jabatan_struktural"])
                if "FKIK-KED" in dept_map and not dept_map["FKIK-KED"].kaprodi_id:
                    dept_map["FKIK-KED"].kaprodi = fkik_pool[0]

        for fac_obj in fac_map.values():
            fac_obj.save(update_fields=["dekan", "wadek_1", "wadek_3"])

        for pid, dept_obj in dept_map.items():
            if not dept_obj.kaprodi_id:
                pool = lecs_by_prodi.get(pid) or lecs_by_fac.get(dept_obj.fakultas_id) or []
                if pool:
                    dept_obj.kaprodi = pool[0]
            dept_obj.save(update_fields=["kaprodi"])

        # 4. Seed / perbarui mahasiswa contoh (tanpa menimpa data asli akun aktif / sinkronisasi SIA!)
        keep_nims: set[str] = set()
        stu_counter = 0
        n_stu = 0
        pa_faris = lec_by_nip.get(PA_FARIS_NIP)
        existing_students_by_nim = {
            s.nim: s for s in Student.objects.select_related("user").all()
        }

        for kode_fak, fak_id, _fak_nama, prodis in FACULTIES:
            if fak_id in ("PPS", "REKTORAT"):
                continue
            faculty = fac_map[fak_id]
            for kode_prodi, prodi_id, _prodi_nama, _abbr in prodis:
                dept = dept_map[prodi_id]
                prodi_lecs = lecs_by_prodi.get(prodi_id) or lecs_by_fac.get(fak_id) or lecs_by_fac.get("FST") or []
                default_pa = prodi_lecs[0] if prodi_lecs else None
                courses_by_sem = courses_by_prodi.get(prodi_id) or {}

                for angkatan in ANGKATAN_LIST:
                    urutan = [1]
                    if prodi_id == "FST-IF" and angkatan == 23:
                        urutan.append(31)
                    tahun_akademik, tahun_masuk, semester = academic_year_and_semester(angkatan)
                    semester = min(semester, 8)
                    for urut in urutan:
                        nim = build_nim(angkatan, "GANJIL", kode_fak, kode_prodi, urut)
                        keep_nims.add(nim)
                        is_faris = nim == FARIS_NIM
                        stu_counter += 1
                        nama = "Faris Jihadi Hanif Lubis" if is_faris else person_name(stu_counter, 2)
                        existing_student = existing_students_by_nim.get(nim)

                        if existing_student and existing_student.user.account_origin != User.AccountOrigin.SEED_IMPORT:
                            upd = []
                            if existing_student.fakultas_id != faculty.id:
                                existing_student.fakultas = faculty
                                upd.append("fakultas")
                            if existing_student.prodi_id != dept.id:
                                existing_student.prodi = dept
                                upd.append("prodi")
                            target_pa = pa_faris if (is_faris and pa_faris) else default_pa
                            if target_pa and existing_student.dosen_pembimbing_akademik_id not in keep_lec_ids:
                                existing_student.dosen_pembimbing_akademik = target_pa
                                upd.append("dosen_pembimbing_akademik")
                            if upd:
                                existing_student.save(update_fields=upd)
                            n_stu += 1
                            continue

                        user = existing_student.user if existing_student else _upsert_user(nim, nama, "STUDENT")
                        student, _ = Student.objects.update_or_create(
                            nim=nim,
                            defaults={
                                "user": user,
                                "fakultas": faculty,
                                "prodi": dept,
                                "semester_aktif": semester,
                                "tahun_akademik": tahun_akademik,
                                "tahun_masuk": tahun_masuk,
                                "status_akademik": "AKTIF",
                                "status_pembayaran_ukt": "LUNAS",
                                "dosen_pembimbing_akademik": (pa_faris if (is_faris and pa_faris) else default_pa),
                                "nama_ortu": f"Bapak {person_name(stu_counter, 5).split()[0]}",
                                "pekerjaan_ortu": "Wiraswasta",
                                "status_beasiswa_aktif": False,
                                "nama_beasiswa_aktif": None,
                            },
                        )
                        if courses_by_sem and prodi_lecs and existing_student is None:
                            ips, new_rows = [], []
                            for sem in range(1, semester + 1):
                                done = sem < semester
                                for c_i, course in enumerate(courses_by_sem.get(sem, [])):
                                    ip = Decimal(str(round(rnd.uniform(3.0, 4.0), 2))) if done else None
                                    new_rows.append(StudentCourse(
                                        student=student,
                                        course=course,
                                        lecturer=prodi_lecs[(sem + c_i) % len(prodi_lecs)],
                                        semester_taken=sem,
                                        tahun_akademik=tahun_akademik,
                                        status_krs="LULUS" if done else "AMBIL",
                                        ip=ip,
                                    ))
                                    if done and ip is not None:
                                        ips.append(float(ip))
                            if new_rows:
                                StudentCourse.objects.bulk_create(new_rows, batch_size=250)
                            total_sks = 130 if is_faris else min(132, 19 * (semester - 1))
                            student.total_sks = total_sks
                            student.total_sks_lulus = total_sks
                            student.ipk_kumulatif = Decimal("3.63") if is_faris else (Decimal(str(round(sum(ips) / len(ips), 2))) if ips else Decimal("3.72"))
                            student.save(update_fields=["total_sks", "total_sks_lulus", "ipk_kumulatif"])
                        n_stu += 1

        # 5. Migrasi fakultas dummy lama (FT/FK) & bersihkan dosen dummy lama hasil seed fiktif
        _migrate_legacy_fake_faculties()

        fallback_fst_lec = (lecs_by_prodi.get("FST-IF") or lecs_by_fac.get("FST") or [None])[0]
        stale_lecs = list(
            Lecturer.objects.exclude(id__in=keep_lec_ids)
            .filter(
                user__account_origin=User.AccountOrigin.SEED_IMPORT,
                user__email="",
                user__google_sub__isnull=True,
                suratapproval__isnull=True,
                ttesignature__isnull=True,
                requested_surats__isnull=True,
            )
            .select_related("user")
        )
        if stale_lecs and fallback_fst_lec:
            stale_lec_ids = [l.id for l in stale_lecs]
            stale_lec_uids = [l.user_id for l in stale_lecs]
            # Field FK resmi di accounts.models.Student: dosen_pembimbing_akademik, dosen_pembimbing_skripsi, koordinator_magang_prodi
            for stu in Student.objects.filter(
                Q(dosen_pembimbing_akademik_id__in=stale_lec_ids)
                | Q(dosen_pembimbing_skripsi_id__in=stale_lec_ids)
                | Q(koordinator_magang_prodi_id__in=stale_lec_ids)
            ):
                rep = (lecs_by_prodi.get(stu.prodi_id) or lecs_by_fac.get(stu.fakultas_id) or [fallback_fst_lec])[0]
                changed_f = []
                if stu.dosen_pembimbing_akademik_id in stale_lec_ids:
                    stu.dosen_pembimbing_akademik = pa_faris if (stu.nim == FARIS_NIM and pa_faris) else rep
                    changed_f.append("dosen_pembimbing_akademik")
                if stu.dosen_pembimbing_skripsi_id in stale_lec_ids:
                    stu.dosen_pembimbing_skripsi = rep
                    changed_f.append("dosen_pembimbing_skripsi")
                if stu.koordinator_magang_prodi_id in stale_lec_ids:
                    stu.koordinator_magang_prodi = rep
                    changed_f.append("koordinator_magang_prodi")
                if changed_f:
                    stu.save(update_fields=changed_f)

            StudentCourse.objects.filter(lecturer_id__in=stale_lec_ids).update(lecturer=fallback_fst_lec)
            Lecturer.objects.filter(id__in=stale_lec_ids).delete()
            User.objects.filter(id__in=stale_lec_uids).delete()
            self.stdout.write(f"{len(stale_lec_ids)} dosen dummy seed lama dibersihkan.")

        stale_students = list(
            Student.objects.exclude(nim__in=keep_nims)
            .filter(
                user__account_origin=User.AccountOrigin.SEED_IMPORT,
                user__email="",
                user__google_sub__isnull=True,
                requests__isnull=True,
            )
            .values_list("user_id", flat=True)
        )
        if stale_students:
            User.objects.filter(id__in=stale_students).delete()
            self.stdout.write(f"{len(stale_students)} mahasiswa seed lama (belum aktif) dibersihkan.")

        self.stdout.write(self.style.SUCCESS(
            f"Master data resmi UIN Sunan Kalijaga (v2) selesai: {len(fac_map)} unit/fakultas, "
            f"{n_prodi} prodi, {n_course} mata kuliah, {len(keep_lec_ids)} dosen & pejabat asli, {n_stu} mahasiswa."
        ))
