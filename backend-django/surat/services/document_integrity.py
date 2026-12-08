"""Pencocokan berkas PDF dengan surat yang tersimpan (integritas isi).

Hash TTE lama mengikat metadata + token sehingga tidak bisa dicek dari berkas. Di sini berkas PDF yang
diunggah dibaca teksnya, lalu dicocokkan dengan nomor surat dan isi surat final di database. Berkas yang
isinya diubah (kalimat diganti/dihapus/ditambah, nomor diganti) akan terdeteksi, sedangkan perbedaan
tata letak, spasi, dan pemotongan baris tidak memengaruhi hasil.
"""
from __future__ import annotations

import io
import re
from typing import Any, Dict, List

MAX_PDF_BYTES = 5 * 1024 * 1024
MAX_PDF_PAGES = 12
MATCH_THRESHOLD = 0.97  # porsi kalimat isi surat yang harus ditemukan di PDF


def _compact(text: str) -> str:
    """Huruf/angka saja, huruf kecil: kebal terhadap spasi, pemotongan baris, dan tanda baca."""
    return re.sub(r"[^0-9a-z]+", "", str(text or "").lower())


def extract_pdf_text(raw: bytes) -> str:
    from pypdf import PdfReader

    reader = PdfReader(io.BytesIO(raw))
    if reader.is_encrypted:
        raise ValueError("PDF terenkripsi tidak dapat diperiksa.")
    pages = reader.pages[:MAX_PDF_PAGES]
    return "\n".join((p.extract_text() or "") for p in pages)


def _sentences(body: str) -> List[str]:
    parts = re.split(r"(?<=[.!?;:])\s+|\n+", str(body or ""))
    out = []
    for part in parts:
        c = _compact(part)
        if len(c) >= 12:  # abaikan potongan sangat pendek
            out.append(c)
    return out


def compare_document(surat_request: Any, pdf_text: str) -> Dict[str, Any]:
    doc = _compact(pdf_text)
    nomor = str(getattr(surat_request, "nomor_surat_resmi", "") or "").strip()
    body = (
        getattr(surat_request, "final_approved_content", None)
        or getattr(surat_request, "ai_original_draft", None)
        or ""
    )
    sentences = _sentences(body)
    found = sum(1 for s in sentences if s in doc)
    ratio = (found / len(sentences)) if sentences else 0.0
    nomor_ok = bool(nomor) and _compact(nomor) in doc if nomor else None
    has_text = len(doc) >= 40

    reasons: List[str] = []
    if not has_text:
        reasons.append("Berkas tidak mengandung teks yang dapat dibaca (mungkin hasil pindai/foto).")
    if nomor and not nomor_ok:
        reasons.append("Nomor surat pada berkas tidak sama dengan yang terdaftar.")
    if sentences and ratio < MATCH_THRESHOLD:
        reasons.append("Isi surat pada berkas berbeda dari naskah yang terdaftar.")
    if not sentences:
        reasons.append("Naskah surat terdaftar tidak tersedia untuk dibandingkan.")

    match = has_text and bool(sentences) and ratio >= MATCH_THRESHOLD and (nomor_ok in (True, None))
    return {
        "match": match,
        "nomor_match": nomor_ok,
        "isi_match_persen": round(ratio * 100, 1),
        "alasan": reasons,
    }
