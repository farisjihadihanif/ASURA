"""Typed boundary for authoritative student identity and academic-status data."""

from dataclasses import dataclass
from decimal import Decimal
import re
from typing import Protocol

from django.conf import settings
from django.db import transaction
from django.utils.module_loading import import_string

from .campus_master import FACULTIES, FARIS_NIM, academic_year_and_semester, parse_nim
from .models import Department, Faculty, Lecturer, Student, StudentCourse, User
from .provenance import is_unusable_password

UIN_STUDENT_DOMAIN = "@student.uin-suka.ac.id"


class StudentStatusProviderUnavailable(RuntimeError):
    pass


class StudentStatusProvider(Protocol):
    def get_student_status(self, *, google_sub: str, email: str) -> "StudentStatus | None":
        """Return a current, authoritative record for this verified student identity."""


@dataclass(frozen=True)
class StudentStatus:
    verified: bool
    nim: str
    nama: str
    status_akademik: str
    semester_aktif: int
    total_sks: int
    total_sks_lulus: int
    tahun_akademik: str
    tahun_masuk: int
    status_pembayaran_ukt: str
    ipk_kumulatif: Decimal
    catatan_pelanggaran_etik: bool
    status_disiplin_kampus: bool
    status_beasiswa_aktif: bool
    prodi: str
    fakultas: str
    nama_beasiswa_aktif: str | None = None
    status_krs_skripsi: bool = False
    student_courses_data: tuple[dict, ...] = ()

    def to_validator_data(self) -> dict:
        return {
            "nim": self.nim,
            "status_akademik": self.status_akademik,
            "semester_aktif": self.semester_aktif,
            "total_sks": self.total_sks,
            "total_sks_lulus": self.total_sks_lulus,
            "tahun_akademik": self.tahun_akademik,
            "tahun_masuk": self.tahun_masuk,
            "status_pembayaran_ukt": self.status_pembayaran_ukt,
            "ipk_kumulatif": self.ipk_kumulatif,
            "catatan_pelanggaran_etik": self.catatan_pelanggaran_etik,
            "status_disiplin_kampus": self.status_disiplin_kampus,
            "status_beasiswa_aktif": self.status_beasiswa_aktif,
            "nama_beasiswa_aktif": self.nama_beasiswa_aktif,
            "status_krs_skripsi": self.status_krs_skripsi,
            "prodi": self.prodi,
            "fakultas": self.fakultas,
        }


def is_uin_student_email(email: str | None) -> bool:
    return bool(email and str(email).strip().lower().endswith(UIN_STUDENT_DOMAIN))


def extract_nim_from_user(user: User) -> str | None:
    raw_nim = str(getattr(user, "nip_nim", "") or "").strip()
    if raw_nim:
        return raw_nim
    email = str(getattr(user, "email", "") or "").strip().lower()
    if email.endswith(UIN_STUDENT_DOMAIN):
        local_part = email.rsplit("@", 1)[0]
        if re.fullmatch(r"[0-9]{8,20}", local_part):
            return local_part
    return None


def _resolve_faculty_and_department_for_nim(nim: str) -> tuple[Faculty | None, Department | None]:
    parsed = parse_nim(nim)
    if parsed:
        for kode_fak, fak_id, _fak_nama, prodis in FACULTIES:
            if kode_fak == parsed["kode_fakultas"]:
                faculty = Faculty.objects.filter(pk=fak_id).first()
                for kode_prodi, prodi_id, _prodi_nama, _abbr in prodis:
                    if kode_prodi == parsed["kode_prodi"]:
                        dept = Department.objects.filter(pk=prodi_id).first()
                        if faculty and dept:
                            return faculty, dept
                if faculty:
                    dept = Department.objects.filter(fakultas=faculty).order_by("pk").first()
                    if dept:
                        return faculty, dept
    dept = (
        Department.objects.select_related("fakultas").filter(pk="FST-IF").first()
        or Department.objects.select_related("fakultas").order_by("pk").first()
    )
    if dept:
        return dept.fakultas, dept
    return None, None


def _is_unclaimed_seed_shell(owner: User) -> bool:
    return bool(
        owner.account_origin == User.AccountOrigin.SEED_IMPORT
        and not (owner.email or "").strip()
        and not owner.google_sub
        and is_unusable_password(owner.password)
    )


def ensure_student_profile(user: User) -> Student | None:
    """Pastikan akun STUDENT yang valid memiliki profil Student di database lokal."""
    if not user or getattr(user, "role", "") != "STUDENT":
        return None

    existing = Student.objects.select_related("user", "prodi", "fakultas").filter(user=user).first()
    if existing:
        if not user.nip_nim:
            user.nip_nim = existing.nim
            user.save(update_fields=["nip_nim"])
        if existing.fakultas_id in ("FT", "FK"):
            fac_new, dept_new = _resolve_faculty_and_department_for_nim(existing.nim)
            if fac_new and dept_new and fac_new.pk not in ("FT", "FK"):
                existing.fakultas = fac_new
                existing.prodi = dept_new
                existing.save(update_fields=["fakultas", "prodi"])
        return existing

    nim = extract_nim_from_user(user)
    if not nim:
        return None

    with transaction.atomic():
        existing = Student.objects.select_related("user", "prodi", "fakultas").filter(user=user).first()
        if existing:
            return existing

        matched = Student.objects.select_related("user", "prodi", "fakultas").filter(nim=nim).first()
        if matched:
            if matched.user_id == user.pk:
                return matched
            if _is_unclaimed_seed_shell(matched.user):
                old_shell = matched.user
                matched.user = user
                matched.save(update_fields=["user"])
                old_shell.nip_nim = None
                old_shell.is_active = False
                old_shell.save(update_fields=["nip_nim", "is_active"])
                if not user.nip_nim:
                    user.nip_nim = nim
                    user.save(update_fields=["nip_nim"])
                return matched
            return None

        faculty, dept = _resolve_faculty_and_department_for_nim(nim)
        if not faculty or not dept:
            return None

        parsed = parse_nim(nim)
        angkatan = parsed["angkatan"] if parsed else 23
        tahun_akademik, tahun_masuk, semester_aktif = academic_year_and_semester(angkatan)
        semester_aktif = max(1, min(semester_aktif, 8))
        is_faris_nim = nim == FARIS_NIM
        is_pascasarjana = bool(parsed and parsed.get("kode_jenjang") in ("20", "30"))
        if is_faris_nim:
            est_sks = 114
        elif is_pascasarjana:
            est_sks = min(42, max(12, (semester_aktif - 1) * 14))
        else:
            est_sks = min(132, max(18, (semester_aktif - 1) * 19))

        lecturers = list(
            Lecturer.objects.filter(prodi=dept, user__is_active=True).order_by("pk")[:3]
        ) or list(Lecturer.objects.filter(fakultas=faculty, user__is_active=True).order_by("pk")[:3])
        pa = lecturers[0] if lecturers else None
        dosbing = lecturers[1] if len(lecturers) > 1 else pa
        koord = lecturers[2] if len(lecturers) > 2 else pa

        if not user.nip_nim and not User.objects.filter(nip_nim=nim).exclude(pk=user.pk).exists():
            user.nip_nim = nim
            user.save(update_fields=["nip_nim"])

        student = Student.objects.create(
            nim=nim,
            user=user,
            fakultas=faculty,
            prodi=dept,
            semester_aktif=semester_aktif,
            tahun_akademik=tahun_akademik,
            status_akademik="AKTIF",
            tahun_masuk=tahun_masuk,
            status_pembayaran_ukt="LUNAS",
            ipk_kumulatif=Decimal("3.72"),
            total_sks=est_sks,
            total_sks_lulus=est_sks,
            catatan_pelanggaran_etik=False,
            status_disiplin_kampus=True,
            status_beasiswa_aktif=False,
            nama_beasiswa_aktif=None,
            status_krs_skripsi=False,
            dosen_pembimbing_akademik=pa,
            dosen_pembimbing_skripsi=dosbing,
            koordinator_magang_prodi=koord,
        )
        return Student.objects.select_related("user", "prodi", "fakultas").get(pk=student.pk)


def can_access_campus_documents(user: User) -> bool:
    """Buka akses penuh surat kampus untuk mahasiswa UIN terverifikasi OTP atau akun mahasiswa aktif."""
    if not user or not getattr(user, "is_authenticated", False) or not getattr(user, "is_active", False):
        return False
    if getattr(user, "role", "") != "STUDENT":
        return False

    has_verified_or_uin = bool(
        getattr(user, "student_email_verified", False)
        or is_uin_student_email(getattr(user, "email", ""))
    )
    has_active_login = bool(
        (getattr(user, "email", "") or "").strip()
        or getattr(user, "google_sub", None)
        or not is_unusable_password(getattr(user, "password", ""))
    )

    student = Student.objects.filter(user=user).first()
    if student is None and has_verified_or_uin:
        student = ensure_student_profile(user)

    if student is None:
        return False

    return bool(has_verified_or_uin or has_active_login)


def build_local_student_status(student: Student) -> StudentStatus:
    courses = tuple(
        {
            "kode_matkul": sc.course_id,
            "nama_matkul": sc.course.nama_matkul,
            "sks": sc.course.sks,
            "semester_taken": sc.semester_taken,
            "tahun_akademik": sc.tahun_akademik,
            "status_krs": sc.status_krs,
            "ip": float(sc.ip) if sc.ip is not None else None,
        }
        for sc in StudentCourse.objects.filter(student=student).select_related("course")
    )
    ipk = (
        student.ipk_kumulatif
        if isinstance(student.ipk_kumulatif, Decimal)
        else Decimal(str(student.ipk_kumulatif or "0.00"))
    )
    return StudentStatus(
        verified=True,
        nim=student.nim,
        nama=student.user.nama,
        status_akademik=student.status_akademik or "AKTIF",
        semester_aktif=int(student.semester_aktif or 1),
        total_sks=int(student.total_sks or 0),
        total_sks_lulus=int(student.total_sks_lulus or 0),
        tahun_akademik=student.tahun_akademik or "2026/2027",
        tahun_masuk=int(student.tahun_masuk or 2023),
        status_pembayaran_ukt=student.status_pembayaran_ukt or "LUNAS",
        ipk_kumulatif=ipk,
        catatan_pelanggaran_etik=bool(student.catatan_pelanggaran_etik),
        status_disiplin_kampus=bool(student.status_disiplin_kampus),
        status_beasiswa_aktif=bool(student.status_beasiswa_aktif),
        prodi=student.prodi.nama_prodi,
        fakultas=student.fakultas.nama_fakultas,
        nama_beasiswa_aktif=student.nama_beasiswa_aktif,
        status_krs_skripsi=bool(student.status_krs_skripsi),
        student_courses_data=courses,
    )


class UnconfiguredStudentStatusProvider:
    def get_student_status(self, *, google_sub: str, email: str) -> StudentStatus | None:
        return None


class LocalDemoStudentStatusProvider:
    """Adapter lokal berbasis database Student ASURA."""

    def get_student_status(self, *, google_sub: str = "", email: str = "") -> StudentStatus | None:
        student = None
        if google_sub:
            student = Student.objects.select_related("user", "prodi", "fakultas").filter(user__google_sub=google_sub).first()
        if student is None and email:
            student = Student.objects.select_related("user", "prodi", "fakultas").filter(user__email__iexact=email).first()
        if student is None:
            return None
        return build_local_student_status(student)


def get_student_status_provider() -> StudentStatusProvider:
    provider_path = str(getattr(settings, "STUDENT_STATUS_PROVIDER", "") or "").strip()
    if not provider_path:
        raise StudentStatusProviderUnavailable("STUDENT_STATUS_PROVIDER is not configured.")
    try:
        provider_class = import_string(provider_path)
        provider = provider_class()
    except (ImportError, AttributeError, TypeError, ValueError) as exc:
        raise StudentStatusProviderUnavailable("The configured student-status provider could not be loaded.") from exc
    return provider


def resolve_student_status(*, google_sub: str, email: str) -> StudentStatus | None:
    provider = get_student_status_provider()
    status = provider.get_student_status(google_sub=google_sub, email=email)
    if status is not None and not isinstance(status, StudentStatus):
        raise StudentStatusProviderUnavailable("The student-status provider returned an unsupported record.")
    if status is not None and status.verified:
        if type(status.verified) is not bool or not all(
            isinstance(value, str) and value.strip()
            for value in (
                status.nim,
                status.nama,
                status.status_akademik,
                status.tahun_akademik,
                status.status_pembayaran_ukt,
                status.prodi,
                status.fakultas,
            )
        ):
            raise StudentStatusProviderUnavailable("The verified student record is missing required identity or academic fields.")
        if any(
            not isinstance(value, int) or isinstance(value, bool)
            for value in (status.semester_aktif, status.total_sks, status.total_sks_lulus, status.tahun_masuk)
        ):
            raise StudentStatusProviderUnavailable("The verified student record contains invalid numeric academic fields.")
        if not isinstance(status.ipk_kumulatif, Decimal) or any(
            not isinstance(value, bool)
            for value in (status.catatan_pelanggaran_etik, status.status_disiplin_kampus, status.status_beasiswa_aktif)
        ):
            raise StudentStatusProviderUnavailable("The verified student record contains invalid eligibility fields.")
        if not isinstance(status.student_courses_data, tuple) or not all(
            isinstance(course, dict) for course in status.student_courses_data
        ):
            raise StudentStatusProviderUnavailable("The verified student record contains invalid course data.")
    return status
