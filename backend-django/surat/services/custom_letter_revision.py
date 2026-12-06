"""Revisi surat umum (ASURA Created) lewat chat: pengguna cukup bilang apa yang mau diubah.

Contoh: "kepadanya ganti jadi Pak Agung Fatwanto", "judulnya kepotong", "alasannya diganti ada sakit".
Alur: ambil surat umum terakhir di thread -> minta AI menerapkan revisi (slot + badan surat) ->
simpan -> bangun ulang PDF -> beri tahu pengguna apa yang berubah.
Bila AI tidak tersedia, perubahan sederhana (penerima / judul) tetap bisa diterapkan secara deterministik.
"""
from __future__ import annotations

import json
import os
import re
from logging import getLogger
from typing import Any, Dict, List, Optional

from django.conf import settings

logger = getLogger(__name__)

REVISION_RE = re.compile(
    r"\b(revisi|ganti(?:kan|in)?|diganti|ubah|diubah|perbaiki|perbaikan|koreksi|edit|salah|keliru|"
    r"harusnya|seharusnya|tambah(?:kan|in)?|hapus|buang|kurangi|singkat(?:kan)?|panjang(?:kan)?|"
    r"rapikan|lengkapi|sesuaikan|kepada\s?nya|penerimanya|ditujukan|tujuannya|judulnya|alasannya|"
    r"tanggalnya|isinya|namanya|kepotong|terpotong|typo|tidak\s+sesuai|ga\s+sesuai|gak\s+sesuai|"
    r"lebih\s+(?:formal|sopan|singkat|panjang|santai|detail))\b",
    re.IGNORECASE,
)
NEW_LETTER_RE = re.compile(
    r"\b(?:buat|bikin|buatkan|bikinkan)\s+(?:sebuah\s+)?(?:surat\s+)?(?:baru|lain|yang\s+lain)\b|\bsurat\s+(?:baru|lain)\b|\bchat\s+baru\b",
    re.IGNORECASE,
)
_FINAL_STATUSES = ("PENDING_APPROVAL", "SUBMITTED", "IN_REVIEW", "APPROVED", "SENT", "PRINTED")

_RECIPIENT_RE = re.compile(
    r"(?:kepada\s?nya|penerima(?:nya)?|tujuan(?:nya)?|ditujukan\s+(?:ke|kepada))\s+"
    r"(?:ganti(?:kan)?|diganti|ubah|diubah)?\s*(?:jadi|menjadi|ke|kepada|dengan)\s+(.+?)\s*[.!]*\s*$",
    re.IGNORECASE | re.DOTALL,
)
_RECIPIENT_RE_2 = re.compile(
    r"(?:ganti(?:kan)?|ubah)\s+(?:kepada\s?nya|penerima(?:nya)?|tujuan(?:nya)?)\s+(?:jadi|menjadi|ke|kepada|dengan)\s+(.+?)\s*[.!]*\s*$",
    re.IGNORECASE | re.DOTALL,
)
_TITLE_RE = re.compile(
    r"judul(?:nya)?\s+(?:ganti(?:kan)?|diganti|ubah|diubah)?\s*(?:jadi|menjadi)\s+(.+?)\s*[.!]*\s*$",
    re.IGNORECASE | re.DOTALL,
)

_SYSTEM = (
    "Kamu adalah ASURA, asisten pembuat surat yang sigap dan ramah. Pengguna meminta REVISI atas surat umum "
    "yang sudah kamu buat. Terapkan revisinya dengan tepat dan kembalikan HANYA JSON:\n"
    '{"judul_surat": str|null, "instansi_tujuan": str|null, "keperluan_surat": str|null, '
    '"body": str, "ringkasan": str}\n'
    "ATURAN:\n"
    "1. Ubah HANYA bagian yang diminta; pertahankan detail lain (mata kuliah, tanggal, alasan, nama) yang masih berlaku.\n"
    "2. judul_surat harus lengkap, tidak boleh terpotong. instansi_tujuan hanya nama/jabatan penerima "
    "(contoh: 'Pak Agung Fatwanto'), bukan kalimat. Isi null untuk bidang yang tidak berubah.\n"
    "3. body adalah ISI BADAN SURAT yang sudah direvisi secara utuh, sudut pandang orang pertama ('Saya'), "
    "2-3 paragraf yang natural. JANGAN menulis tanggal, 'Kepada Yth.', 'Hormat saya', atau nama di akhir "
    "(sudah dirender template). Tanpa markdown dan tanpa emoji.\n"
    "4. ringkasan: satu kalimat santai-sopan yang menjelaskan apa yang kamu ubah, tanpa emoji.\n"
    "5. Jika pengguna mengeluhkan kesalahan (mis. judul terpotong), perbaiki kesalahannya."
)


def _api_key() -> str:
    return (
        getattr(settings, "GEMINI_API_KEY", None)
        or os.environ.get("GEMINI_API_KEY")
        or os.environ.get("GOOGLE_API_KEY")
        or ""
    ).strip()


def looks_like_revision(message: str) -> bool:
    msg = str(message or "").strip()
    if not msg or NEW_LETTER_RE.search(msg):
        return False
    return bool(REVISION_RE.search(msg))


def latest_final_custom_request(thread) -> Optional[Any]:
    if thread is None:
        return None
    req = thread.surat_requests.select_related("kode_surat").order_by("-created_at").first()
    if req is None:
        return None
    kode = str(getattr(req.kode_surat, "kode_surat", "") or "").upper()
    if not kode.startswith("CUSTOM") or str(req.status or "").upper() not in _FINAL_STATUSES:
        return None
    return req


def _llm_revision(payload: Dict[str, Any], body: str, message: str, history: List[str]) -> Optional[dict]:
    key = _api_key()
    try:
        from .llm_client import generate_llm_response, has_any_llm_api_key, strip_json_fences

        if not has_any_llm_api_key(gemini_api_key_override=key or None):
            return None
        slots = {k: payload.get(k) for k in ("judul_surat", "instansi_tujuan", "keperluan_surat")}
        prompt = (
            f"Data surat saat ini: {json.dumps(slots, ensure_ascii=False)}\n\n"
            f"Isi surat saat ini:\n{(body or '').strip()[:2500]}\n\n"
            f"Percakapan terakhir:\n" + "\n".join(history[-8:]) + "\n\n"
            f"Permintaan revisi pengguna: {message}"
        )
        resp = generate_llm_response(
            system_instruction=_SYSTEM,
            prompt=prompt,
            temperature=0.3,
            timeout=25.0,
            want_json=True,
            gemini_api_key_override=key or None,
            gemini_models=[getattr(settings, "GEMINI_MODEL_NAME", None), "gemini-2.5-flash", "gemini-2.0-flash"],
        )
        data = json.loads(strip_json_fences(getattr(resp, "text", "") or ""))
        return data if isinstance(data, dict) else None
    except Exception:
        logger.exception("LLM revisi surat umum gagal")
        return None


def _deterministic_updates(message: str) -> Dict[str, str]:
    msg = str(message or "").strip()
    updates: Dict[str, str] = {}
    m = _RECIPIENT_RE.search(msg) or _RECIPIENT_RE_2.search(msg)
    if m:
        rcpt = " ".join(m.group(1).split()).strip(" .,;")
        if 2 <= len(rcpt) <= 80:
            updates["instansi_tujuan"] = rcpt
    t = _TITLE_RE.search(msg)
    if t:
        title = " ".join(t.group(1).split()).strip(" .,;")
        if 3 <= len(title) <= 120:
            updates["judul_surat"] = title
    return updates


def _clean_str(v: Any, limit: int) -> str:
    s = " ".join(str(v or "").split()).strip()
    if s.lower() in ("", "null", "none", "-"):
        return ""
    return s[:limit]


def revise_latest_custom_letter(thread, message: str) -> Optional[str]:
    """Kembalikan balasan chat bila ini revisi atas surat umum terakhir; None bila bukan."""
    if not looks_like_revision(message):
        return None
    req = latest_final_custom_request(thread)
    if req is None:
        return None

    payload = dict(req.payload_data or {})
    body_now = str(req.final_approved_content or req.ai_original_draft or "")
    history = [
        f"{'Pengguna' if m.sender == 'user' else 'ASURA'}: {m.message}"
        for m in thread.messages.order_by("-created_at")[:10][::-1]
        if m.message
    ]

    data = _llm_revision(payload, body_now, message, history)
    updates: Dict[str, str] = {}
    new_body = ""
    summary = ""
    if data:
        for k, lim in (("judul_surat", 120), ("instansi_tujuan", 120), ("keperluan_surat", 600)):
            v = _clean_str(data.get(k), lim)
            if v and v != str(payload.get(k) or ""):
                updates[k] = v
        raw_body = str(data.get("body") or "").strip()
        if len(raw_body) >= 40:
            from .custom_letter_ai import _strip_redundant_header_footer

            new_body = _strip_redundant_header_footer(re.sub(r"\*\*(.*?)\*\*", r"\1", raw_body).replace("`", ""))
        summary = _clean_str(data.get("ringkasan"), 300)
    if not updates and not new_body:
        updates = _deterministic_updates(message)
    if not updates and not new_body:
        return (
            "Aku belum berhasil menerapkan revisi itu karena layanan AI sedang sibuk. "
            "Coba sebutkan bagian yang mau diubah dengan lebih spesifik, misalnya "
            "\"kepadanya ganti jadi Pak Agung Fatwanto\" atau \"judulnya jadi Surat Izin Tidak Mengikuti Kelas\", "
            "atau ulangi sebentar lagi."
        )

    payload.update(updates)
    payload["revisi_ke"] = int(payload.get("revisi_ke") or 0) + 1
    req.payload_data = payload
    fields = ["payload_data"]
    if new_body:
        req.ai_original_draft = new_body
        req.final_approved_content = new_body
        fields += ["ai_original_draft", "final_approved_content"]
    req.save(update_fields=fields)

    try:
        from ..views_extra import _regenerate_official_pdf_for_request

        _regenerate_official_pdf_for_request(req)
    except Exception:
        logger.exception("Gagal membangun ulang PDF setelah revisi surat id=%s", req.id)

    labels = {"judul_surat": "judul", "instansi_tujuan": "penerima", "keperluan_surat": "alasan/isi"}
    changed = ", ".join(f"{labels[k]} menjadi \"{v}\"" for k, v in updates.items() if k in labels)
    lead = summary or (f"Sudah kuperbarui: {changed}." if changed else "Sudah kurevisi isi suratnya.")
    tail = (
        "Klik **Lihat PDF** untuk memeriksa hasilnya. "
        "Kalau surat sebelumnya sudah terkirim lewat email, kirim ulang dengan **Kirim ke Email** agar versi terbaru yang diterima."
        if str(req.status).upper() in ("SENT", "PRINTED")
        else "Klik **Lihat PDF** untuk memeriksa hasilnya. Masih ada yang mau diubah?"
    )
    return f"{lead}\n\n{tail}"
