from typing import Any
from .numbering_providers import NumberingResult, resolve_official_surat_number


def generate_surat_number_with_meta(
    kode_surat: Any,
    fakultas: Any = None,
    prodi: Any = None,
    surat_request: Any = None,
) -> NumberingResult:
    """Menghasilkan nomor surat resmi beserta sumber penomoran dan referensi eksternal."""
    return resolve_official_surat_number(
        kode_surat=kode_surat,
        fakultas=fakultas,
        prodi=prodi,
        surat_request=surat_request,
    )


def generate_surat_number(
    kode_surat: Any,
    fakultas: Any = None,
    prodi: Any = None,
    surat_request: Any = None,
) -> str:
    """
    Menghasilkan string nomor surat resmi secara sekuensial dan aman dari race condition.
    Menggunakan provider lokal atau API layanan akademik sesuai `settings.SURAT_NUMBER_PROVIDER`.
    """
    return resolve_official_surat_number(
        kode_surat=kode_surat,
        fakultas=fakultas,
        prodi=prodi,
        surat_request=surat_request,
    ).nomor_surat_resmi
