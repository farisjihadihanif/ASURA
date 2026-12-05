import random
from decimal import Decimal
from django.core.management.base import BaseCommand
from django.contrib.auth.hashers import make_password
from django.db import transaction
from django.db.models import Q

from accounts.models import Course, Department, Faculty, Lecturer, Student, StudentCourse, User
from accounts.campus_master import (
    ANGKATAN_LIST,
    CORE_COURSES,
    DEGREES,
    DEKAN_FST_NAME,
    DEKAN_FST_NIP,
    FACULTIES,
    FARIS_NIM,
    KABAG_TU_FST_NAME,
    KABAG_TU_FST_NIP,
    LECTURERS_PER_PRODI,
    SHARED_COURSES,
    TITLES,
    academic_year_and_semester,
    build_nim,
    lecturer_nip,
    parse_nim,
    person_name,
)
from accounts.provenance import has_deterministic_seed_signature
from surat.services.campus_catalog import ensure_campus_surat_types

DEFAULT_PW_HASH = make_password("asura123")


def _upsert_user(nip_nim: str, nama: str, role: str) -> User:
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
            if stu.nim == FARIS_NIM and stu.status_beasiswa_aktif:
                stu.status_beasiswa_aktif = False
                stu.nama_beasiswa_aktif = None
                stu.save(update_fields=["fakultas", "prodi", "status_beasiswa_aktif", "nama_beasiswa_aktif"])
            else:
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
        "Mengisi master data resmi UIN Sunan Kalijaga Yogyakarta (8 fakultas, 41 prodi S1, "
        "mata kuliah, dosen/pejabat penandatangan, mahasiswa contoh, dan 13 surat kampus autosurat + Surat Umum)."
    )

    def add_arguments(self, parser):
        parser.add_argument("--skip-if-seeded", action="store_true", help="Lewati bila master data UIN resmi sudah terisi.")
        parser.add_argument("--wipe", action="store_true", help="Hapus user/fakultas/prodi/matkul lama sebelum seed.")

    def handle(self, *args, **opts):
        if (
            opts.get("skip_if_seeded")
            and Faculty.objects.filter(id="FST").exists()
            and Faculty.objects.filter(id="FADIB").exists()
            and not Faculty.objects.filter(id="FT").exists()
            and Department.objects.filter(id="FST-IF").exists()
            and Student.objects.filter(nim=FARIS_NIM, prodi_id="FST-IF").exists()
        ):
            self.stdout.write("Master data resmi UIN Sunan Kalijaga sudah terisi — dilewati.")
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

        lec_counter = 0
        stu_counter = 0
        n_prodi = n_course = n_lec = n_stu = 0
        keep_nims = set()

        for kode_fak, fak_id, fak_nama, prodis in FACULTIES:
            faculty, _ = Faculty.objects.update_or_create(
                id=fak_id,
                defaults={"nama_fakultas": f"Fakultas {fak_nama}"},
            )
            first_prodi_pool = []

            for p_idx, (kode_prodi, prodi_id, prodi_nama, abbr) in enumerate(prodis):
                dept, _ = Department.objects.update_or_create(
                    id=prodi_id,
                    defaults={"fakultas": faculty, "nama_prodi": prodi_nama},
                )
                n_prodi += 1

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
                        c, _ = Course.objects.update_or_create(
                            kode_matkul=kode,
                            defaults={"nama_matkul": nama, "sks": sks, "prodi": dept},
                        )
                        courses_by_sem[sem].append(c)
                        n_course += 1

                lecturers = []
                for i in range(LECTURERS_PER_PRODI):
                    lec_counter += 1
                    is_dekan_fst = (fak_id == "FST" and p_idx == 0 and i == 1)
                    is_kabag_tu_fst = (fak_id == "FST" and p_idx == 0 and i == 2)
                    if is_dekan_fst:
                        nip = DEKAN_FST_NIP
                        nama = DEKAN_FST_NAME
                    elif is_kabag_tu_fst:
                        nip = KABAG_TU_FST_NIP
                        nama = KABAG_TU_FST_NAME
                    else:
                        nip = lecturer_nip(lec_counter)
                        title = TITLES[i % len(TITLES)]
                        deg = DEGREES[(lec_counter + i) % len(DEGREES)]
                        nama = f"{title} {person_name(lec_counter, i)}, {deg}".strip()

                    user = _upsert_user(nip, nama, "LECTURER")
                    if user.nama != nama and user.account_origin == User.AccountOrigin.SEED_IMPORT:
                        user.nama = nama
                        user.save(update_fields=["nama"])

                    lec = Lecturer.objects.filter(user=user).first() or Lecturer.objects.filter(id=f"L-{nip}").first()
                    if lec is None:
                        lec = Lecturer.objects.create(
                            id=f"L-{nip}",
                            user=user,
                            fakultas=faculty,
                            prodi=dept,
                            jabatan_struktural=[],
                        )
                    else:
                        lec.user = user
                        lec.fakultas = faculty
                        lec.prodi = dept
                        lec.save(update_fields=["user", "fakultas", "prodi"])
                    lecturers.append(lec)
                    n_lec += 1

                kaprodi = lecturers[0]
                kaprodi.jabatan_struktural = [f"Ketua Program Studi {prodi_nama}"]
                kaprodi.save(update_fields=["jabatan_struktural"])
                dept.kaprodi = kaprodi
                dept.save(update_fields=["kaprodi"])
                if p_idx == 0:
                    first_prodi_pool = lecturers

                for angkatan in ANGKATAN_LIST:
                    urutan = [1, 2]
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
                        existing_student = Student.objects.filter(nim=nim).select_related("user").first()
                        if existing_student and existing_student.user.account_origin != User.AccountOrigin.SEED_IMPORT:
                            existing_student.fakultas = faculty
                            existing_student.prodi = dept
                            existing_student.semester_aktif = semester
                            existing_student.tahun_akademik = tahun_akademik
                            if is_faris:
                                existing_student.status_beasiswa_aktif = False
                                existing_student.nama_beasiswa_aktif = None
                            existing_student.save(
                                update_fields=[
                                    "fakultas",
                                    "prodi",
                                    "semester_aktif",
                                    "tahun_akademik",
                                    "status_beasiswa_aktif",
                                    "nama_beasiswa_aktif",
                                ]
                            )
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
                                "dosen_pembimbing_akademik": lecturers[-1],
                                "nama_ortu": f"Bapak {person_name(stu_counter, 5).split()[0]}",
                                "pekerjaan_ortu": "Wiraswasta",
                                "status_beasiswa_aktif": False,
                                "nama_beasiswa_aktif": None,
                            },
                        )
                        have = set(StudentCourse.objects.filter(student=student).values_list("course_id", flat=True))
                        ips, new_rows = [], []
                        for sem in range(1, semester + 1):
                            done = sem < semester
                            for c_i, course in enumerate(courses_by_sem[sem]):
                                ip = Decimal(str(round(rnd.uniform(3.0, 4.0), 2))) if done else None
                                if course.kode_matkul not in have:
                                    new_rows.append(StudentCourse(
                                        student=student,
                                        course=course,
                                        lecturer=lecturers[(sem + c_i) % len(lecturers)],
                                        semester_taken=sem,
                                        tahun_akademik=tahun_akademik,
                                        status_krs="LULUS" if done else "AMBIL",
                                        ip=ip,
                                    ))
                                if done:
                                    ips.append(float(ip))
                        if new_rows:
                            StudentCourse.objects.bulk_create(new_rows, batch_size=200)
                        total_sks = 114 if is_faris else min(132, 19 * (semester - 1))
                        student.total_sks = total_sks
                        student.total_sks_lulus = total_sks
                        student.ipk_kumulatif = Decimal(str(round(sum(ips) / len(ips), 2))) if ips else Decimal("3.72")
                        student.save(update_fields=["total_sks", "total_sks_lulus", "ipk_kumulatif"])
                        n_stu += 1

            if first_prodi_pool:
                dekan = first_prodi_pool[1]
                dekan.jabatan_struktural = [f"Dekan Fakultas {fak_nama}"]
                dekan.save(update_fields=["jabatan_struktural"])
                kabag_tu = first_prodi_pool[2]
                kabag_tu.jabatan_struktural = ["Kepala Bagian Tata Usaha"]
                kabag_tu.save(update_fields=["jabatan_struktural"])
                faculty.dekan = dekan
                faculty.wadek_1 = first_prodi_pool[0]
                faculty.wadek_3 = kabag_tu
                faculty.save(update_fields=["dekan", "wadek_1", "wadek_3"])

        _migrate_legacy_fake_faculties()

        stale = list(
            Student.objects.exclude(nim__in=keep_nims)
            .filter(
                user__account_origin=User.AccountOrigin.SEED_IMPORT,
                user__email="",
                user__google_sub__isnull=True,
                requests__isnull=True,
            )
            .values_list("user_id", flat=True)
        )
        if stale:
            User.objects.filter(id__in=stale).delete()
            self.stdout.write(f"{len(stale)} mahasiswa seed lama (belum aktif) dibersihkan.")

        self.stdout.write(self.style.SUCCESS(
            f"Master data resmi UIN Sunan Kalijaga selesai: {len(FACULTIES)} fakultas, "
            f"{n_prodi} prodi, {n_course} mata kuliah, {n_lec} dosen, {n_stu} mahasiswa."
        ))
