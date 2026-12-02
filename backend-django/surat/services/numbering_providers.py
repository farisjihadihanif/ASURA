import logging
from dataclasses import dataclass
from typing import Any, Dict, Optional

import requests
from django.conf import settings
from django.db import transaction
from django.utils import timezone

from ..models import SuratNumberCounter

logger = logging.getLogger(__name__)


class AcademicNumberingError(RuntimeError):
    """Kesalahan saat mengambil nomor surat dari API layanan akademik."""


@dataclass
class NumberingResult:
    """Hasil penerbitan nomor surat resmi beserta metadata asalnya."""

    nomor_surat_resmi: str
    source: str = "LOCAL"  # LOCAL | ACADEMIC_API | LOCAL_FALLBACK
    external_ref_id: Optional[str] = None
    fallback_reason: Optional[str] = None


class LocalNumberingProvider:
    """Generator nomor surat atomik berbasis tabel counter lokal `SuratNumberCounter`."""

    def generate(
        self,
        kode_surat: Any,
        fakultas: Any = None,
        prodi: Any = None,
        surat_request: Any = None,
    ) -> NumberingResult:
        now = timezone.now()
        year = now.year
        month = now.month

        with transaction.atomic():
            counter, _created = SuratNumberCounter.objects.select_for_update().get_or_create(
                kode_surat=kode_surat,
                fakultas=fakultas,
                prodi=prodi,
                tahun=year,
                bulan=month,
                defaults={"last_number": 0},
            )
            counter.last_number += 1
            counter.save()

            seq_str = str(counter.last_number).zfill(3)
            kode_str = getattr(kode_surat, "kode_surat", None) or str(kode_surat)
            fakultas_code = getattr(fakultas, "id", None) or "UNIV"
            nomor_resmi = f"{seq_str}/{kode_str}/{fakultas_code}/{month}/{year}"
            return NumberingResult(nomor_surat_resmi=nomor_resmi, source="LOCAL")


class AcademicApiNumberingProvider:
    """Adapter HTTP siap-colok ke API penomoran surat layanan akademik/PTIPD."""

    def _build_headers(self, surat_request: Any = None) -> Dict[str, str]:
        headers: Dict[str, str] = {
            "Accept": "application/json",
            "Content-Type": "application/json",
        }
        token = str(getattr(settings, "ACADEMIC_NUMBER_API_TOKEN", "") or "").strip()
        auth_mode = str(getattr(settings, "ACADEMIC_NUMBER_API_AUTH_MODE", "bearer") or "bearer").strip().lower()
        key_header = str(getattr(settings, "ACADEMIC_NUMBER_API_KEY_HEADER", "X-API-Key") or "X-API-Key").strip()

        if token:
            if auth_mode == "api_key":
                headers[key_header] = token
            elif auth_mode == "basic":
                headers["Authorization"] = f"Basic {token}"
            else:
                headers["Authorization"] = f"Bearer {token}"

        req_id = getattr(surat_request, "id", None)
        if req_id:
            headers["X-Idempotency-Key"] = f"asura-surat-{req_id}"
        return headers

    def _build_request_payload(
        self,
        kode_surat: Any,
        fakultas: Any = None,
        prodi: Any = None,
        surat_request: Any = None,
    ) -> Dict[str, Any]:
        kode_internal = getattr(kode_surat, "kode_surat", None) or str(kode_surat)
        external_kode = getattr(kode_surat, "external_kode_surat", None) or kode_internal
        nama_surat = getattr(kode_surat, "nama_surat", None) or kode_internal

        req_fakultas = fakultas or getattr(surat_request, "requester_fakultas", None)
        req_prodi = prodi or getattr(surat_request, "requester_prodi", None)
        req_user = getattr(surat_request, "requester_user", None)

        return {
            "kode_surat": external_kode,
            "kode_surat_internal": kode_internal,
            "nama_surat": nama_surat,
            "fakultas_id": getattr(req_fakultas, "id", None),
            "fakultas_nama": getattr(req_fakultas, "nama_fakultas", None),
            "prodi_id": getattr(req_prodi, "id", None),
            "prodi_nama": getattr(req_prodi, "nama_prodi", None),
            "requester_identifier": getattr(surat_request, "requester_identifier", None) if surat_request else None,
            "requester_nama": getattr(req_user, "nama", None) if req_user else None,
            "requester_role": getattr(surat_request, "requester_role", None) if surat_request else None,
            "request_id": getattr(surat_request, "id", None) if surat_request else None,
            "tanggal": timezone.localdate().isoformat(),
        }

    def _extract_number_from_response(self, data: Any) -> NumberingResult:
        if not isinstance(data, dict):
            raise AcademicNumberingError("Respon API nomor surat bukan objek JSON valid.")

        nested = data.get("data") if isinstance(data.get("data"), dict) else {}
        merged = {**data, **nested}

        nomor = next(
            (
                str(merged.get(k)).strip()
                for k in ("nomor_surat", "nomor_surat_resmi", "letter_number", "number")
                if merged.get(k) and str(merged.get(k)).strip()
            ),
            "",
        )
        if not nomor:
            raise AcademicNumberingError("Field nomor surat tidak ditemukan pada respon API layanan akademik.")

        ref_id = next(
            (
                str(merged.get(k)).strip()
                for k in ("reference_id", "external_ref_id", "transaction_id", "id")
                if merged.get(k) and str(merged.get(k)).strip()
            ),
            None,
        )
        return NumberingResult(
            nomor_surat_resmi=nomor,
            source="ACADEMIC_API",
            external_ref_id=ref_id,
        )

    def generate(
        self,
        kode_surat: Any,
        fakultas: Any = None,
        prodi: Any = None,
        surat_request: Any = None,
    ) -> NumberingResult:
        url = str(getattr(settings, "ACADEMIC_NUMBER_API_URL", "") or "").strip()
        if not url:
            raise AcademicNumberingError("ACADEMIC_NUMBER_API_URL belum dikonfigurasi.")

        method = str(getattr(settings, "ACADEMIC_NUMBER_API_METHOD", "POST") or "POST").strip().upper()
        timeout = float(getattr(settings, "ACADEMIC_NUMBER_API_TIMEOUT", 10) or 10)
        headers = self._build_headers(surat_request=surat_request)
        payload = self._build_request_payload(kode_surat, fakultas=fakultas, prodi=prodi, surat_request=surat_request)

        try:
            resp = requests.request(
                method=method,
                url=url,
                json=payload if method != "GET" else None,
                params=payload if method == "GET" else None,
                headers=headers,
                timeout=timeout,
            )
        except requests.RequestException as exc:
            raise AcademicNumberingError(f"Koneksi ke API nomor surat gagal: {exc}") from exc

        if resp.status_code >= 400:
            body_preview = (resp.text or "")[:200]
            raise AcademicNumberingError(
                f"API nomor surat mengembalikan HTTP {resp.status_code}: {body_preview}"
            )

        try:
            data = resp.json()
        except ValueError as exc:
            raise AcademicNumberingError("Respon API nomor surat tidak dapat di-parse sebagai JSON.") from exc

        return self._extract_number_from_response(data)


def resolve_official_surat_number(
    kode_surat: Any,
    fakultas: Any = None,
    prodi: Any = None,
    surat_request: Any = None,
) -> NumberingResult:
    """
    Memilih provider penomoran berdasarkan `settings.SURAT_NUMBER_PROVIDER`:
    - `local` (default): memakai `LocalNumberingProvider` (`SuratNumberCounter`).
    - `academic_api`: memanggil `AcademicApiNumberingProvider`; bila gagal/down dan
      `ACADEMIC_NUMBER_FALLBACK_TO_LOCAL=True` (default), otomatis fallback ke counter lokal.
    """
    provider_mode = str(getattr(settings, "SURAT_NUMBER_PROVIDER", "local") or "local").strip().lower()
    local_provider = LocalNumberingProvider()

    if provider_mode == "academic_api":
        api_provider = AcademicApiNumberingProvider()
        try:
            return api_provider.generate(
                kode_surat,
                fakultas=fakultas,
                prodi=prodi,
                surat_request=surat_request,
            )
        except Exception as exc:
            allow_fallback = bool(getattr(settings, "ACADEMIC_NUMBER_FALLBACK_TO_LOCAL", True))
            if not allow_fallback:
                raise
            logger.warning(
                "API nomor surat akademik bermasalah (%s); beralih sementara ke penomoran lokal.",
                exc,
            )
            local_res = local_provider.generate(
                kode_surat,
                fakultas=fakultas,
                prodi=prodi,
                surat_request=surat_request,
            )
            return NumberingResult(
                nomor_surat_resmi=local_res.nomor_surat_resmi,
                source="LOCAL_FALLBACK",
                external_ref_id=None,
                fallback_reason=str(exc),
            )

    return local_provider.generate(
        kode_surat,
        fakultas=fakultas,
        prodi=prodi,
        surat_request=surat_request,
    )
