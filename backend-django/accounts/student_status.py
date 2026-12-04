"""Typed boundary for authoritative student identity and academic-status data."""

from dataclasses import dataclass
from decimal import Decimal
from typing import Protocol

from django.conf import settings
from django.utils.module_loading import import_string


class StudentStatusProviderUnavailable(RuntimeError):
    pass


class StudentStatusProvider(Protocol):
    def get_student_status(self, *, google_sub: str, email: str) -> "StudentStatus | None":
        """Return a current, authoritative record for this verified Google identity."""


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
            "prodi": self.prodi,
            "fakultas": self.fakultas,
        }


class UnconfiguredStudentStatusProvider:
    def get_student_status(self, *, google_sub: str, email: str) -> StudentStatus | None:
        return None


class LocalDemoStudentStatusProvider:
    """Deprecated fail-closed adapter; seeded records are not academic evidence."""

    def get_student_status(self, *, google_sub: str, email: str) -> StudentStatus | None:
        return None


def get_student_status_provider() -> StudentStatusProvider:
    provider_path = str(getattr(settings, "STUDENT_STATUS_PROVIDER", "") or "").strip()
    if not provider_path:
        raise StudentStatusProviderUnavailable(
            "STUDENT_STATUS_PROVIDER is not configured."
        )
    try:
        provider_class = import_string(provider_path)
        provider = provider_class()
    except (ImportError, AttributeError, TypeError, ValueError) as exc:
        raise StudentStatusProviderUnavailable(
            "The configured student-status provider could not be loaded."
        ) from exc
    return provider


def resolve_student_status(*, google_sub: str, email: str) -> StudentStatus | None:
    provider = get_student_status_provider()
    status = provider.get_student_status(google_sub=google_sub, email=email)
    if status is not None and not isinstance(status, StudentStatus):
        raise StudentStatusProviderUnavailable(
            "The student-status provider returned an unsupported record."
        )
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
            raise StudentStatusProviderUnavailable(
                "The verified student record is missing required identity or academic fields."
            )
        if any(
            not isinstance(value, int) or isinstance(value, bool)
            for value in (
                status.semester_aktif,
                status.total_sks,
                status.total_sks_lulus,
                status.tahun_masuk,
            )
        ):
            raise StudentStatusProviderUnavailable(
                "The verified student record contains invalid numeric academic fields."
            )
        if not isinstance(status.ipk_kumulatif, Decimal) or any(
            not isinstance(value, bool)
            for value in (
                status.catatan_pelanggaran_etik,
                status.status_disiplin_kampus,
                status.status_beasiswa_aktif,
            )
        ):
            raise StudentStatusProviderUnavailable(
                "The verified student record contains invalid eligibility fields."
            )
        if not isinstance(status.student_courses_data, tuple) or not all(
            isinstance(course, dict) for course in status.student_courses_data
        ):
            raise StudentStatusProviderUnavailable(
                "The verified student record contains invalid course data."
            )
    return status
