import logging
import os
from enum import Enum
from typing import List, Optional, Dict, Any
from django.conf import settings
from pydantic import BaseModel, Field
from .campus_catalog import CATALOG_CODES, ensure_campus_surat_types
from .detect_intent import detect_intent_dynamically
logger = logging.getLogger(__name__)
class IntentCategoryEnum(str, Enum):
    OFFICIAL_LETTER = "OFFICIAL_LETTER"
    AMBIGUOUS = "AMBIGUOUS"
    OUT_OF_CONTEXT = "OUT_OF_CONTEXT"
    GREETING_OR_CHITCHAT = "GREETING_OR_CHITCHAT"
class ExtractedSlotItem(BaseModel):
    key: str = Field(description="Nama field parameter seperti instansi_tujuan, keperluan_surat, tanggal_mulai, tanggal_selesai, judul_surat")
    value: str = Field(description="Nilai parameter yang diekstrak dari pesan atau lampiran")
class IntentRouterOutput(BaseModel):
    category: IntentCategoryEnum
    kode_surat: Optional[str] = None
    candidate_kodes: List[str] = Field(default_factory=list)
    detected_document_summary: Optional[str] = None
    explanation_or_response: str = ""
    extracted_items: List[ExtractedSlotItem] = Field(default_factory=list)
    @property
    def extracted_parameters(self) -> Dict[str, Any]:
        return {item.key: item.value for item in self.extracted_items if item.key and item.value}
def _fallback_local_route(cleaned_msg: str) -> IntentRouterOutput:
    lower = cleaned_msg.lower()
    if any(q in lower for q in ("apa aja", "apa saja", "jenis surat", "daftar surat", "bisa buat surat apa", "surat apa")):
        from surat.models import SuratType
        daftar = "\n".join(f"- **{s.nama_surat}**" for s in SuratType.objects.filter(kode_surat__in=CATALOG_CODES).order_by("kategori", "nama_surat"))
        return IntentRouterOutput(
            category=IntentCategoryEnum.GREETING_OR_CHITCHAT,
            explanation_or_response=(
                "ASURA dapat membantu membuatkan berbagai surat akademik resmi maupun surat permohonan/keterangan lainnya, antara lain:\n\n"
                f"{daftar}\n\n"
                "Silakan ketik jenis surat yang ingin Anda buat (misal: *Saya ingin membuat Surat Permohonan Izin Magang*)."
            ),
        )
    if any(g in lower for g in ("halo", "hai", "selamat pagi", "selamat siang", "selamat sore", "selamat malam", "assalamualaikum")) and len(lower.split()) <= 4:
        return IntentRouterOutput(
            category=IntentCategoryEnum.GREETING_OR_CHITCHAT,
            explanation_or_response="Halo! Saya ASURA. Silakan sebutkan jenis surat yang ingin Anda buat beserta detail keperluannya.",
        )
    kode = detect_intent_dynamically(cleaned_msg)
    if kode:
        return IntentRouterOutput(
            category=IntentCategoryEnum.OFFICIAL_LETTER,
            kode_surat=kode,
            extracted_items=[ExtractedSlotItem(key="judul_surat", value=cleaned_msg[:120])],
        )
    if any(
        w in lower
        for w in (
            "buatkan", "bikinkan", "buat surat", "bikin surat", "ingin membuat",
            "mau buat", "mau bikin", "butuh surat", "ajukan surat", "surat izin",
            "surat pernyataan", "surat keterangan", "surat permohonan", "surat pengantar",
            "surat kuasa", "surat rekomendasi", "surat dispensasi", "surat lamaran",
        )
    ):
        return IntentRouterOutput(
            category=IntentCategoryEnum.OFFICIAL_LETTER,
            kode_surat="CUSTOM-UMUM",
            extracted_items=[ExtractedSlotItem(key="judul_surat", value=cleaned_msg[:120])],
        )
    return IntentRouterOutput(
        category=IntentCategoryEnum.GREETING_OR_CHITCHAT,
        kode_surat=None,
    )
def route_intent_with_ai(user_message: str, attachments: Optional[List[Any]] = None) -> IntentRouterOutput:
    ensure_campus_surat_types()
    cleaned_msg = (user_message or "").strip()
    if cleaned_msg and not attachments:
        low_msg = cleaned_msg.lower()
        if any(k in low_msg for k in ("tte", "tanda tangan elektronik", "tanda tangan digital", "qr code", "barcode")) and any(
            k in low_msg for k in ("verifikasi", "memverifikasi", "validasi", "keaslian", "asli", "cek", "scan", "pindai")
        ) and not any(k in low_msg for k in ("buatkan", "bikinkan", "buat surat", "bikin surat")):
            return IntentRouterOutput(
                category=IntentCategoryEnum.GREETING_OR_CHITCHAT,
                kode_surat=None,
                explanation_or_response=(
                    "TTE (Tanda Tangan Elektronik) adalah tanda tangan dalam bentuk data elektronik yang menyatakan surat disahkan oleh penandatangannya; "
                    "pada surat ASURA, TTE ditampilkan sebagai QR Code. "
                    "Untuk memverifikasi keaslian surat dari ASURA, pindai QR Code pada surat dengan kamera ponsel. "
                    "QR Code membuka halaman verifikasi ASURA (/verify/...) yang menampilkan status VALID, nomor surat, dan penandatangan. "
                    "Pada halaman itu kamu juga bisa mengunggah berkas PDF surat untuk dicocokkan dengan arsip resmi: "
                    "hasilnya SESUAI bila isinya sama, atau TIDAK SESUAI bila ada yang diubah. "
                    "Verifikasi ini berjalan di halaman ASURA sendiri, bukan lewat ikon tanda tangan di aplikasi pembaca PDF."
                ),
            )
        if any(
            q in low_msg
            for q in (
                "apa aja",
                "apa saja",
                "surat apa",
                "jenis surat",
                "daftar surat",
                "bisa buat surat",
                "bisa bikin surat",
                "layanan surat",
            )
        ):
            return IntentRouterOutput(
                category=IntentCategoryEnum.GREETING_OR_CHITCHAT,
                kode_surat=None,
            )
        if any(
            g in low_msg
            for g in ("halo", "hai", "hello", "selamat pagi", "selamat siang", "selamat sore", "selamat malam", "assalamualaikum")
        ) and len(low_msg.split()) <= 4:
            return IntentRouterOutput(
                category=IntentCategoryEnum.GREETING_OR_CHITCHAT,
                kode_surat=None,
            )
        if any(
            c in low_msg
            for c in (
                "jadi nyatu",
                "nyatu",
                "nyampur",
                "tercampur",
                "jangan disatu",
                "disatuin",
                "surat sebelumnya",
                "suratku sebelumnya",
                "suratku sblmnya",
                "kenapa surat",
                "kok suratnya",
                "isi suratnya salah",
                "isi suratnya ngaco",
                "mana surat",
                "suratnya mana",
                "kok lama",
                "lama bgt",
                "lama banget",
                "belum muncul",
                "blm muncul",
                "ga muncul",
                "gak muncul",
                "ga ada opsi",
                "gak ada opsi",
                "mana pdf",
                "status surat",
                "belum terbit",
                "blm terbit",
                "masih loading",
                "masih proses",
            )
        ):
            return IntentRouterOutput(
                category=IntentCategoryEnum.GREETING_OR_CHITCHAT,
                kode_surat=None,
            )
        fast_kode = detect_intent_dynamically(cleaned_msg)
        if fast_kode and not str(fast_kode).upper().startswith("CUSTOM"):
            return IntentRouterOutput(
                category=IntentCategoryEnum.OFFICIAL_LETTER,
                kode_surat=fast_kode,
            )
    from .llm_client import generate_llm_response, has_any_llm_api_key

    api_key = getattr(settings, "GEMINI_API_KEY", None) or os.environ.get("GEMINI_API_KEY") or os.environ.get("GOOGLE_API_KEY", "")
    if not has_any_llm_api_key(gemini_api_key_override=str(api_key).strip() or None):
        return _fallback_local_route(cleaned_msg)
    from surat.models import SuratType
    surat_types = list(SuratType.objects.filter(kode_surat__in=CATALOG_CODES))
    catalog_text = "\n".join(f"- {s.kode_surat}: {s.nama_surat}" for s in surat_types)
    try:
        model_name = getattr(settings, "GEMINI_MODEL_NAME", "gemini-2.5-flash")
        prompt = f"""Klasifikasikan pesan pengguna berikut ke salah satu kategori `category`:
- "GREETING_OR_CHITCHAT": jika pengguna menyapa, bertanya hal umum (daftar surat, cara pakai ASURA), atau menyampaikan keluhan/komentar/pertanyaan atas surat yang baru dibuat tanpa menyebut jenis surat baru yang spesifik — set `kode_surat` menjadi null.
- "OFFICIAL_LETTER": jika pengguna benar-benar meminta dibuatkan surat tertentu. Pilih kode dari Katalog Surat, atau gunakan "CUSTOM-UMUM" (dan isi key "judul_surat") jika suratnya di luar daftar spesifik.
- "AMBIGUOUS": jika permintaan surat masih samar dan ada beberapa kemungkinan kode.
- "OUT_OF_CONTEXT": jika sama sekali tidak berkaitan dengan persuratan.

Aturan penting: pilih kode katalog HANYA bila jenis suratnya benar-benar sama dengan nama surat di katalog. Jangan memilih kode hanya karena satu kata kebetulan sama (misal kata "tugas" pada "telat ngumpulin tugas" BUKAN Surat Izin Tugas Lapangan). Surat pribadi seperti surat maaf, permohonan, pernyataan, atau izin tidak hadir memakai "CUSTOM-UMUM".

Katalog Surat:
{catalog_text}
Pesan Pengguna:
"{cleaned_msg}"
"""
        resp = generate_llm_response(
            system_instruction="Anda adalah router intent persuratan akademik ASURA. Kembalikan output JSON sesuai skema.",
            prompt=prompt,
            temperature=0.1,
            timeout=20.0,
            want_json=True,
            json_schema=IntentRouterOutput.model_json_schema(),
            response_schema=IntentRouterOutput,
            attachments=attachments,
            gemini_api_key_override=str(api_key).strip() or None,
            gemini_models=[model_name, "gemini-2.5-flash", "gemini-2.5-flash-lite"],
        )
        parsed = IntentRouterOutput.model_validate_json(resp.text)
        valid_kodes = {s.kode_surat for s in surat_types}
        if parsed.category == IntentCategoryEnum.OFFICIAL_LETTER:
            if not parsed.kode_surat or parsed.kode_surat not in valid_kodes:
                parsed.kode_surat = "CUSTOM-UMUM"
        return parsed
    except Exception as exc:
        logger.warning("Fallback router lokal aktif: %s", exc)
        return _fallback_local_route(cleaned_msg)

