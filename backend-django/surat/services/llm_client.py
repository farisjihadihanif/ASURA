"""Unified multi-provider LLM client for ASURA.

Supports Groq, OpenRouter, OpenAI-compatible APIs, and Google Gemini using
already-installed dependencies (`requests`, `pypdf`, `google-genai`).

Provider priority when `AI_PROVIDER=auto` (default):
  1. groq       (if GROQ_API_KEY is set)      — fast, free tier, no Render geo-block
  2. openrouter (if OPENROUTER_API_KEY is set) — multi-model failover, no geo-block
  3. openai     (if OPENAI_API_KEY is set)     — custom OpenAI-compatible base URL
  4. gemini     (if GEMINI_API_KEY / GOOGLE_API_KEY is set)

If an explicit `AI_PROVIDER` (`groq`, `openrouter`, `openai`, `gemini`) is set,
that provider is tried first, with all other configured providers acting as automatic
failover on geo-block (400 FAILED_PRECONDITION), rate-limit (429), billing (402), or outage (5xx).
"""

from __future__ import annotations

import base64
import io
import json
import logging
import os
import re
import time
from types import SimpleNamespace
from typing import Any, Dict, List, Optional, Tuple, Type

import requests

logger = logging.getLogger(__name__)

GROQ_BASE_URL = "https://api.groq.com/openai/v1"
DEFAULT_GROQ_MODELS: Tuple[str, ...] = (
    "llama-3.3-70b-versatile",
    "llama-3.1-8b-instant",
)

DEFAULT_OPENROUTER_BASE_URL = "https://openrouter.ai/api/v1"
DEFAULT_OPENROUTER_MODELS: Tuple[str, ...] = (
    "meta-llama/llama-3.3-70b-instruct:free",
    "openrouter/free",
    "google/gemini-2.5-flash",
)

DEFAULT_OPENAI_BASE_URL = "https://api.openai.com/v1"
DEFAULT_OPENAI_MODELS: Tuple[str, ...] = ("gpt-4o-mini",)

DEFAULT_GEMINI_MODELS: Tuple[str, ...] = (
    "gemini-2.5-flash-lite",
    "gemini-2.5-flash",
    "gemini-flash-lite-latest",
    "gemini-flash-latest",
)


class LLMProviderError(RuntimeError):
    """Raised when an upstream LLM call fails."""

    def __init__(
        self,
        message: str,
        *,
        provider: str = "",
        status_code: Optional[int] = None,
        original_exception: Optional[BaseException] = None,
    ) -> None:
        super().__init__(message)
        self.provider = provider
        self.status_code = status_code
        self.code = status_code
        self.original_exception = original_exception


def _get_setting(name: str, default: str = "") -> str:
    try:
        from django.conf import settings as django_settings

        if getattr(django_settings, "configured", False) and hasattr(django_settings, name):
            val = getattr(django_settings, name)
            if val is not None and str(val).strip() != "":
                return str(val).strip()
    except Exception:
        pass
    return str(os.environ.get(name, default) or "").strip()


def _dedupe(items: List[str]) -> List[str]:
    seen = set()
    out: List[str] = []
    for item in items:
        clean = str(item or "").strip()
        if clean and clean not in seen:
            seen.add(clean)
            out.append(clean)
    return out


def get_provider_api_key(provider: str) -> str:
    p = (provider or "").strip().lower()
    if p == "groq":
        return _get_setting("GROQ_API_KEY")
    if p == "openrouter":
        return _get_setting("OPENROUTER_API_KEY")
    if p == "openai":
        return _get_setting("OPENAI_API_KEY")
    if p == "gemini":
        return _get_setting("GEMINI_API_KEY") or _get_setting("GOOGLE_API_KEY")
    return ""


def get_configured_providers(gemini_api_key_override: Optional[str] = None) -> List[str]:
    """Return ordered list of active providers that have a non-empty API key."""
    preferred = _get_setting("AI_PROVIDER", "auto").lower()
    base_order = ["groq", "openrouter", "openai", "gemini"]

    if preferred in base_order:
        order = [preferred] + [p for p in base_order if p != preferred]
    else:
        order = base_order

    configured: List[str] = []
    for provider in order:
        if provider == "gemini" and gemini_api_key_override is not None:
            key = str(gemini_api_key_override).strip()
        else:
            key = get_provider_api_key(provider)
        if key:
            configured.append(provider)
    return configured


def has_any_llm_api_key(gemini_api_key_override: Optional[str] = None) -> bool:
    return bool(get_configured_providers(gemini_api_key_override=gemini_api_key_override))


def _extract_attachment_material(attachments: Optional[List[Any]]) -> Tuple[str, List[Dict[str, str]]]:
    """Extract text from PDF/text attachments and collect base64 image payloads."""
    if not attachments:
        return "", []

    text_chunks: List[str] = []
    image_items: List[Dict[str, str]] = []

    for idx, item in enumerate(attachments, start=1):
        try:
            raw_bytes: Optional[bytes] = None
            mime_type = "application/pdf"
            filename = f"lampiran_{idx}"

            if isinstance(item, dict):
                raw_bytes = item.get("bytes") or item.get("content") or item.get("data")
                mime_type = str(item.get("mime_type") or item.get("content_type") or "application/pdf")
                filename = str(item.get("name") or item.get("filename") or filename)
            elif hasattr(item, "read") and callable(item.read):
                if hasattr(item, "seek") and callable(item.seek):
                    try:
                        item.seek(0)
                    except Exception:
                        pass
                raw_bytes = item.read()
                if hasattr(item, "seek") and callable(item.seek):
                    try:
                        item.seek(0)
                    except Exception:
                        pass
                mime_type = str(getattr(item, "content_type", None) or "application/pdf")
                filename = str(getattr(item, "name", None) or filename)
            elif isinstance(item, (bytes, bytearray)):
                raw_bytes = bytes(item)

            if not raw_bytes:
                continue

            low_mime = mime_type.lower()
            if "pdf" in low_mime or filename.lower().endswith(".pdf"):
                try:
                    from pypdf import PdfReader

                    reader = PdfReader(io.BytesIO(raw_bytes))
                    extracted_pages = []
                    for page in reader.pages[:8]:
                        page_txt = (page.extract_text() or "").strip()
                        if page_txt:
                            extracted_pages.append(page_txt)
                    joined = "\n".join(extracted_pages).strip()
                    if joined:
                        text_chunks.append(f"[ISI LAMPIRAN PDF '{filename}']:\n{joined[:6000]}")
                    else:
                        text_chunks.append(f"[LAMPIRAN PDF '{filename}': tidak mengandung teks yang dapat diekstrak]")
                except Exception as pdf_exc:
                    logger.warning("Gagal mengekstrak teks PDF '%s': %s", filename, pdf_exc)
                    text_chunks.append(f"[LAMPIRAN PDF '{filename}' terlampir]")
            elif low_mime.startswith("text/") or filename.lower().endswith((".txt", ".csv", ".md")):
                decoded = raw_bytes.decode("utf-8", errors="replace").strip()
                if decoded:
                    text_chunks.append(f"[ISI LAMPIRAN TEKS '{filename}']:\n{decoded[:6000]}")
            elif low_mime.startswith("image/"):
                b64 = base64.b64encode(raw_bytes).decode("ascii")
                image_items.append(
                    {"mime_type": mime_type, "data_uri": f"data:{mime_type};base64,{b64}", "filename": filename}
                )
        except Exception as exc:
            logger.warning("Gagal memproses lampiran #%s: %s", idx, exc)

    return "\n\n".join(text_chunks), image_items


def describe_attachments_as_text(attachments: Optional[List[Any]]) -> str:
    """Ubah lampiran (PDF/teks/gambar) menjadi catatan teks agar bisa disimpan dan dipakai lintas giliran chat."""
    if not attachments:
        return ""
    try:
        text, image_items = _extract_attachment_material(attachments)
    except Exception as exc:
        logger.warning("Gagal merangkum lampiran: %s", exc)
        return ""
    parts = [text] if text else []
    api_key = _get_setting("GROQ_API_KEY")
    if image_items and api_key:
        vision = _describe_images_with_vision(
            base_url=GROQ_BASE_URL, api_key=api_key, image_items=image_items, timeout=40.0
        )
        if vision:
            parts.append(vision)
        else:
            names = ", ".join(i.get("filename", "gambar") for i in image_items)
            parts.append(f"[Pengguna melampirkan gambar: {names} (isi gambar tidak berhasil dibaca)]")
    return "\n\n".join(p for p in parts if p).strip()[:8000]


def _build_json_schema_instruction(json_schema: Optional[Dict[str, Any]]) -> str:
    if not json_schema:
        return (
            "\n\nFORMAT OUTPUT WAJIB: Balas HANYA dengan satu objek JSON valid (tanpa markdown ```json, "
            "tanpa komentar atau teks tambahan di luar JSON)."
        )
    try:
        schema_str = json.dumps(json_schema, ensure_ascii=False)
    except Exception:
        schema_str = str(json_schema)
    return (
        "\n\nFORMAT OUTPUT WAJIB:\n"
        "1. Balas HANYA berupa satu objek JSON valid yang mematuhi JSON Schema berikut.\n"
        "2. JANGAN menulis teks penjelasan di luar objek JSON.\n"
        "3. Pastikan semua key wajib hadir dan bertipe sesuai skema. Untuk nilai yang tidak disebutkan, gunakan null.\n"
        f"JSON SCHEMA:\n{schema_str}"
    )


def strip_json_fences(raw_text: str) -> str:
    cleaned = str(raw_text or "").strip()
    if cleaned.startswith("```"):
        cleaned = re.sub(r"^```(?:json)?\s*", "", cleaned, flags=re.IGNORECASE)
        cleaned = re.sub(r"\s*```$", "", cleaned)
        cleaned = cleaned.strip()
    if not cleaned.startswith("{"):
        start = cleaned.find("{")
        end = cleaned.rfind("}")
        if start != -1 and end != -1 and end > start:
            cleaned = cleaned[start : end + 1].strip()
    return cleaned


def normalize_json_for_schema(
    raw_text: str,
    response_schema: Optional[Type[Any]] = None,
) -> str:
    """Clean and lightly normalize LLM JSON so strict Pydantic sub-models (e.g. SelfEvaluationSchema
    with extra='forbid') do not fail on benign extra keys or minor type differences."""
    cleaned = strip_json_fences(raw_text)
    if not cleaned:
        return cleaned

    try:
        data = json.loads(cleaned)
    except Exception:
        return cleaned

    if not isinstance(data, dict):
        return cleaned

    if "ai_original_draft" in data and isinstance(data["ai_original_draft"], list):
        data["ai_original_draft"] = "\n\n".join(str(p) for p in data["ai_original_draft"] if p)

    if "evaluation" in data:
        ev = data.get("evaluation")
        if isinstance(ev, dict):
            raw_score = ev.get("self_critique_score", ev.get("score", 8))
            try:
                score_int = int(round(float(raw_score)))
            except Exception:
                score_int = 8
            score_int = max(1, min(10, score_int))

            raw_notes = ev.get("revision_notes", ev.get("notes", []))
            if isinstance(raw_notes, str):
                notes_list = [raw_notes.strip()] if raw_notes.strip() else []
            elif isinstance(raw_notes, list):
                notes_list = [str(n).strip() for n in raw_notes if n is not None and str(n).strip()]
            else:
                notes_list = []

            data["evaluation"] = {
                "self_critique_score": score_int,
                "revision_notes": notes_list,
            }
        elif ev is None:
            data["evaluation"] = {
                "self_critique_score": 8,
                "revision_notes": [],
            }

    if "extracted_payload" in data and data["extracted_payload"] is None:
        data["extracted_payload"] = {}

    if "has_meaningful_style_change" in data and "should_store_memory" in data:
        allowed_mem_keys = {
            "has_meaningful_style_change",
            "change_summary",
            "extracted_style_rule",
            "should_store_memory",
        }
        data = {k: v for k, v in data.items() if k in allowed_mem_keys}

    if response_schema is not None and getattr(response_schema, "__name__", "") == "IntentRouterOutput":
        items = data.get("extracted_items")
        if isinstance(items, dict):
            data["extracted_items"] = [
                {"key": str(k), "value": str(v)}
                for k, v in items.items()
                if k and v is not None and str(v).strip()
            ]
        elif items is None:
            data["extracted_items"] = []
        if data.get("candidate_kodes") is None:
            data["candidate_kodes"] = []
        if data.get("explanation_or_response") is None:
            data["explanation_or_response"] = ""

    return json.dumps(data, ensure_ascii=False)


_VISION_MODEL_CANDIDATES = ("qwen/qwen3.8-27b", "meta-llama/llama-4-scout-17b-16e-instruct")
_WORKING_VISION_MODEL: Optional[str] = None


def _describe_images_with_vision(
    *,
    base_url: str,
    api_key: str,
    image_items: List[Dict[str, str]],
    timeout: float,
) -> str:
    """Baca isi gambar lampiran (poster/undangan/foto dokumen) lewat model vision Groq.

    Model teks utama (mis. gpt-oss) tidak bisa melihat gambar, sehingga gambar diubah
    lebih dulu menjadi teks. Mencoba beberapa model vision (env GROQ_VISION_MODEL didahulukan)
    dan mengingat yang berhasil. Gagal -> string kosong; alur utama tetap jalan tanpa gambar.
    """
    global _WORKING_VISION_MODEL
    if not image_items:
        return ""
    configured = str(_get_setting("GROQ_VISION_MODEL", "") or "").strip()
    candidates: List[str] = []
    for m in (_WORKING_VISION_MODEL, configured, *_VISION_MODEL_CANDIDATES):
        if m and m not in candidates:
            candidates.append(m)
    endpoint = base_url.rstrip("/") + "/chat/completions"
    prompt_text = (
        "Salin semua teks yang terbaca pada gambar ini apa adanya, lalu tulis ringkasan "
        "informasi penting (nama acara/kegiatan, tanggal, waktu, tempat, penyelenggara, "
        "nama orang, nomor surat). Jangan menebak hal yang tidak terlihat."
    )
    chunks: List[str] = []
    for img in image_items[:3]:
        text = ""
        for model in candidates:
            base_body = {
                "model": model,
                "temperature": 0,
                "messages": [
                    {
                        "role": "user",
                        "content": [
                            {"type": "text", "text": prompt_text},
                            {"type": "image_url", "image_url": {"url": img["data_uri"]}},
                        ],
                    }
                ],
            }
            # Model reasoning (mis. qwen3) bisa menghabiskan token untuk "berpikir" sehingga content kosong:
            # beri anggaran besar dan sembunyikan reasoning; ulangi tanpa opsi tambahan bila ditolak (400).
            attempts = (
                {**base_body, "max_tokens": 3000, "reasoning_format": "hidden"},
                {**base_body, "max_tokens": 2000},
            )
            for body in attempts:
                try:
                    resp = requests.post(
                        endpoint,
                        headers={"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"},
                        json=body,
                        timeout=min(float(timeout or 30), 45.0),
                    )
                    if resp.status_code == 400 and "reasoning_format" in body:
                        logger.warning("Vision groq (%s) menolak reasoning_format; ulangi tanpa opsi.", model)
                        continue
                    if resp.status_code != 200:
                        logger.warning("Vision groq (%s) gagal: HTTP %s", model, resp.status_code)
                        break
                    choices = resp.json().get("choices") or []
                    msg = (choices[0] or {}).get("message") or {} if choices else {}
                    text = str(msg.get("content") or "").strip()
                    text = re.sub(r"<think>.*?</think>", "", text, flags=re.S).strip()
                    if text:
                        _WORKING_VISION_MODEL = model
                        break
                    logger.warning("Vision groq (%s) membalas 200 tetapi content kosong.", model)
                    break
                except Exception as exc:
                    logger.warning("Vision groq (%s) gagal membaca '%s': %s", model, img.get("filename"), exc)
                    break
            if text:
                break
        if text:
            chunks.append(f"[ISI LAMPIRAN GAMBAR '{img.get('filename', 'gambar')}']:\n{text[:4000]}")
    return "\n\n".join(chunks)


def _call_openai_compatible_once(
    *,
    provider: str,
    base_url: str,
    api_key: str,
    models: List[str],
    system_instruction: str,
    prompt: str,
    temperature: float,
    timeout: float,
    want_json: bool,
    json_schema: Optional[Dict[str, Any]],
    attachments: Optional[List[Any]],
) -> SimpleNamespace:
    endpoint = base_url.rstrip("/") + "/chat/completions"
    headers = {
        "Authorization": f"Bearer {api_key}",
        "Content-Type": "application/json",
    }
    if provider == "openrouter":
        headers["HTTP-Referer"] = _get_setting(
            "OPENROUTER_SITE_URL", "https://asura-autosurat.vercel.app"
        )
        headers["X-Title"] = _get_setting("OPENROUTER_APP_NAME", "ASURA Auto Surat")

    effective_system = system_instruction or ""
    if want_json:
        effective_system = (effective_system + _build_json_schema_instruction(json_schema)).strip()

    attachment_text, image_items = _extract_attachment_material(attachments)
    if image_items and provider == "groq":
        vision_text = _describe_images_with_vision(
            base_url=base_url, api_key=api_key, image_items=image_items, timeout=timeout
        )
        if vision_text:
            attachment_text = (attachment_text + "\n\n" + vision_text).strip()
            image_items = []
    effective_prompt = str(prompt or "")
    if attachment_text:
        effective_prompt = f"{effective_prompt}\n\n{attachment_text}".strip()

    def _build_messages(include_images: bool) -> List[Dict[str, Any]]:
        msgs: List[Dict[str, Any]] = []
        if effective_system:
            msgs.append({"role": "system", "content": effective_system})
        if include_images and image_items:
            content_parts: List[Dict[str, Any]] = [{"type": "text", "text": effective_prompt}]
            for img in image_items[:3]:
                content_parts.append(
                    {"type": "image_url", "image_url": {"url": img["data_uri"]}}
                )
            msgs.append({"role": "user", "content": content_parts})
        else:
            extra_img_note = ""
            if image_items:
                names = ", ".join(img["filename"] for img in image_items)
                extra_img_note = f"\n\n[Catatan: pengguna melampirkan berkas gambar: {names}]"
            msgs.append({"role": "user", "content": effective_prompt + extra_img_note})
        return msgs

    last_error: Optional[LLMProviderError] = None
    for model_name in models:
        use_images = bool(image_items) and provider in ("openrouter", "openai")
        attempts = [True] if not want_json else [True, False]
        for use_json_mode in attempts:
            body: Dict[str, Any] = {
                "model": model_name,
                "messages": _build_messages(use_images),
                "temperature": temperature,
            }
            if want_json and use_json_mode:
                body["response_format"] = {"type": "json_object"}

            try:
                resp = requests.post(
                    endpoint,
                    headers=headers,
                    json=body,
                    timeout=timeout,
                )
            except requests.Timeout as exc:
                last_error = LLMProviderError(
                    f"{provider} timeout ({timeout}s) pada model {model_name}: {exc}",
                    provider=provider,
                    status_code=504,
                    original_exception=exc,
                )
                break
            except requests.RequestException as exc:
                last_error = LLMProviderError(
                    f"{provider} network error pada model {model_name}: {exc}",
                    provider=provider,
                    status_code=502,
                    original_exception=exc,
                )
                break

            if resp.status_code == 200:
                try:
                    data = resp.json()
                    choices = data.get("choices") or []
                    msg = choices[0].get("message") if choices else {}
                    content = msg.get("content") if isinstance(msg, dict) else ""
                    if isinstance(content, list):
                        content = "\n".join(
                            str(part.get("text", ""))
                            for part in content
                            if isinstance(part, dict) and part.get("text")
                        )
                    text_out = str(content or "").strip()
                    if text_out:
                        return SimpleNamespace(
                            text=text_out,
                            parsed=None,
                            provider=provider,
                            model=model_name,
                        )
                    last_error = LLMProviderError(
                        f"{provider} mengembalikan respons kosong untuk model {model_name}.",
                        provider=provider,
                        status_code=502,
                    )
                    break
                except Exception as parse_exc:
                    last_error = LLMProviderError(
                        f"Gagal mem-parse respons JSON dari {provider}: {parse_exc}",
                        provider=provider,
                        status_code=502,
                        original_exception=parse_exc,
                    )
                    break

            err_preview = (resp.text or "")[:500]
            last_error = LLMProviderError(
                f"{provider} HTTP {resp.status_code} ({model_name}): {err_preview}",
                provider=provider,
                status_code=resp.status_code,
            )

            # Retry same model without response_format if json_object rejected with 400
            if resp.status_code == 400 and want_json and use_json_mode:
                logger.warning(
                    "%s model '%s' menolak response_format=json_object (HTTP 400), mencoba ulang tanpa response_format.",
                    provider,
                    model_name,
                )
                continue

            if resp.status_code in (401, 403):
                raise last_error

            logger.warning(
                "%s model '%s' gagal (HTTP %s), mencoba model fallback berikutnya.",
                provider,
                model_name,
                resp.status_code,
            )
            break

    raise last_error or LLMProviderError(
        f"Seluruh model pada provider {provider} gagal diakses.",
        provider=provider,
        status_code=502,
    )


_DISCOVERED_MODELS: Dict[str, Tuple[float, List[str]]] = {}
_NON_CHAT_HINTS = (
    "whisper", "tts", "guard", "embed", "moderation", "orpheus", "playai", "transcribe",
    "image", "vision-preview", "safeguard", "rerank", "diffusion",
)


def _discover_chat_models(provider: str, base_url: str, api_key: str) -> List[str]:
    """Ambil daftar model yang BENAR-BENAR tersedia di akun (nama model default bisa usang)."""
    cached = _DISCOVERED_MODELS.get(provider)
    if cached and time.time() - cached[0] < 3600:
        return list(cached[1])
    found: List[str] = []
    try:
        resp = requests.get(
            base_url.rstrip("/") + "/models",
            headers={"Authorization": f"Bearer {api_key}"},
            timeout=10,
        )
        if resp.status_code == 200:
            ids = [str(m.get("id") or "") for m in (resp.json().get("data") or []) if isinstance(m, dict)]
            ids = [i for i in ids if i and not any(h in i.lower() for h in _NON_CHAT_HINTS)]
            if provider == "openrouter":
                ids = [i for i in ids if i.endswith(":free")]

            def _score(i: str) -> int:
                low = i.lower()
                sc = 0
                for k, w in (("llama-3.3", 5), ("gpt-oss", 5), ("llama-4", 4), ("qwen", 4), ("kimi", 3), ("gemma", 2), ("instruct", 1)):
                    if k in low:
                        sc += w
                if any(k in low for k in ("120b", "70b", "scout", "maverick", "32b")):
                    sc += 2
                return -sc

            found = sorted(ids, key=_score)[:6]
        else:
            logger.warning("Gagal mengambil daftar model %s (HTTP %s).", provider, resp.status_code)
    except Exception as exc:
        logger.warning("Gagal mengambil daftar model %s: %s", provider, exc)
    _DISCOVERED_MODELS[provider] = (time.time(), found)
    if found:
        logger.warning("Model otomatis untuk %s: %s", provider, ", ".join(found))
    return found


def _call_openai_compatible(*, provider: str, base_url: str, api_key: str, models: List[str], **kwargs) -> SimpleNamespace:
    try:
        return _call_openai_compatible_once(
            provider=provider, base_url=base_url, api_key=api_key, models=models, **kwargs
        )
    except LLMProviderError as exc:
        if exc.status_code not in (404, 400) or provider not in ("groq", "openrouter", "openai"):
            raise
        extra = [m for m in _discover_chat_models(provider, base_url, api_key) if m not in models]
        if not extra:
            raise
        return _call_openai_compatible_once(
            provider=provider, base_url=base_url, api_key=api_key, models=extra, **kwargs
        )


def _call_gemini(
    *,
    api_key: str,
    models: List[str],
    system_instruction: str,
    prompt: str,
    temperature: float,
    timeout: float,
    want_json: bool,
    json_schema: Optional[Dict[str, Any]],
    attachments: Optional[List[Any]],
) -> SimpleNamespace:
    try:
        from google import genai
        from google.genai import types
    except ImportError as exc:
        raise LLMProviderError(
            "Pustaka 'google-genai' belum terpasang.",
            provider="gemini",
            status_code=500,
            original_exception=exc,
        ) from exc

    timeout_ms = int(float(timeout) * 1000)
    http_options = types.HttpOptions(api_version="v1beta", timeout=timeout_ms)
    client = genai.Client(api_key=api_key, http_options=http_options)

    contents_payload: Any = prompt
    if attachments:
        parts: List[Any] = [prompt]
        for item in attachments:
            try:
                raw_bytes: Optional[bytes] = None
                mime_type = "application/pdf"
                if isinstance(item, dict):
                    raw_bytes = item.get("bytes") or item.get("content") or item.get("data")
                    mime_type = str(item.get("mime_type") or item.get("content_type") or "application/pdf")
                elif hasattr(item, "read") and callable(item.read):
                    if hasattr(item, "seek") and callable(item.seek):
                        try:
                            item.seek(0)
                        except Exception:
                            pass
                    raw_bytes = item.read()
                    if hasattr(item, "seek") and callable(item.seek):
                        try:
                            item.seek(0)
                        except Exception:
                            pass
                    mime_type = str(getattr(item, "content_type", None) or "application/pdf")
                elif isinstance(item, (bytes, bytearray)):
                    raw_bytes = bytes(item)
                if raw_bytes:
                    parts.append(types.Part.from_bytes(data=raw_bytes, mime_type=mime_type))
            except Exception as att_exc:
                logger.warning("Gagal melampirkan berkas ke Gemini: %s", att_exc)
        if len(parts) > 1:
            contents_payload = parts

    cfg_kwargs: Dict[str, Any] = {"temperature": temperature}
    if system_instruction:
        cfg_kwargs["system_instruction"] = system_instruction
    if want_json:
        cfg_kwargs["response_mime_type"] = "application/json"
        if json_schema:
            cfg_kwargs["response_json_schema"] = json_schema
    config = types.GenerateContentConfig(**cfg_kwargs)

    last_exc: Optional[BaseException] = None
    for model_name in models:
        try:
            resp = client.models.generate_content(
                model=model_name,
                contents=contents_payload,
                config=config,
            )
            text_out = str(getattr(resp, "text", "") or "").strip()
            parsed_out = getattr(resp, "parsed", None)
            if text_out or parsed_out is not None:
                return SimpleNamespace(
                    text=text_out,
                    parsed=parsed_out,
                    provider="gemini",
                    model=model_name,
                )
        except Exception as exc:
            last_exc = exc
            exc_low = str(exc).lower()
            status_code = getattr(exc, "code", None) or getattr(exc, "status_code", None)
            if "user location is not supported" in exc_low or "failed_precondition" in exc_low:
                raise LLMProviderError(
                    str(exc),
                    provider="gemini",
                    status_code=status_code or 400,
                    original_exception=exc,
                ) from exc
            if status_code in (401, 403) or "api_key_invalid" in exc_low:
                raise LLMProviderError(
                    str(exc),
                    provider="gemini",
                    status_code=status_code or 401,
                    original_exception=exc,
                ) from exc
            logger.warning("Gemini model '%s' gagal (%s), mencoba fallback...", model_name, exc)

    status_code = getattr(last_exc, "code", None) or getattr(last_exc, "status_code", None)
    raise LLMProviderError(
        str(last_exc or "Gemini gagal merespons."),
        provider="gemini",
        status_code=status_code or 502,
        original_exception=last_exc,
    )


# Provider yang baru saja gagal dicoba paling akhir agar permintaan tidak menunggu model yang pasti error.
_PROVIDER_COOLDOWN_UNTIL: Dict[str, float] = {}


def _provider_is_cooling(provider: str) -> bool:
    return _PROVIDER_COOLDOWN_UNTIL.get(provider, 0.0) > time.monotonic()


def _mark_provider_failed(provider: str, status_code: Optional[int]) -> None:
    seconds = 90.0 if status_code == 429 else 300.0
    _PROVIDER_COOLDOWN_UNTIL[provider] = time.monotonic() + seconds


def generate_llm_response(
    *,
    system_instruction: str = "",
    prompt: str = "",
    temperature: float = 0.2,
    timeout: float = 30.0,
    want_json: bool = False,
    json_schema: Optional[Dict[str, Any]] = None,
    response_schema: Optional[Type[Any]] = None,
    attachments: Optional[List[Any]] = None,
    gemini_api_key_override: Optional[str] = None,
    gemini_models: Optional[List[str]] = None,
) -> SimpleNamespace:
    """Invoke the first available LLM provider with automatic cross-provider failover."""
    providers = get_configured_providers(gemini_api_key_override=gemini_api_key_override)
    if not providers:
        raise LLMProviderError(
            "Belum ada API Key AI yang dikonfigurasi (atur GROQ_API_KEY, OPENROUTER_API_KEY, OPENAI_API_KEY, atau GEMINI_API_KEY).",
            provider="none",
            status_code=401,
        )

    # Urutkan ulang: provider sehat dulu, yang sedang cooldown dicoba terakhir (tetap dicoba bila semuanya gagal).
    providers = [p for p in providers if not _provider_is_cooling(p)] + [
        p for p in providers if _provider_is_cooling(p)
    ]

    last_error: Optional[LLMProviderError] = None
    for provider in providers:
        try:
            if provider == "groq":
                models = _dedupe([_get_setting("GROQ_MODEL_NAME"), *DEFAULT_GROQ_MODELS])
                res = _call_openai_compatible(
                    provider="groq",
                    base_url=_get_setting("GROQ_BASE_URL", GROQ_BASE_URL),
                    api_key=get_provider_api_key("groq"),
                    models=models,
                    system_instruction=system_instruction,
                    prompt=prompt,
                    temperature=temperature,
                    timeout=timeout,
                    want_json=want_json,
                    json_schema=json_schema,
                    attachments=attachments,
                )
            elif provider == "openrouter":
                models = _dedupe([_get_setting("OPENROUTER_MODEL_NAME"), *DEFAULT_OPENROUTER_MODELS])
                res = _call_openai_compatible(
                    provider="openrouter",
                    base_url=_get_setting("OPENROUTER_BASE_URL", DEFAULT_OPENROUTER_BASE_URL),
                    api_key=get_provider_api_key("openrouter"),
                    models=models,
                    system_instruction=system_instruction,
                    prompt=prompt,
                    temperature=temperature,
                    timeout=timeout,
                    want_json=want_json,
                    json_schema=json_schema,
                    attachments=attachments,
                )
            elif provider == "openai":
                models = _dedupe([_get_setting("OPENAI_MODEL_NAME"), *DEFAULT_OPENAI_MODELS])
                res = _call_openai_compatible(
                    provider="openai",
                    base_url=_get_setting("OPENAI_BASE_URL", DEFAULT_OPENAI_BASE_URL),
                    api_key=get_provider_api_key("openai"),
                    models=models,
                    system_instruction=system_instruction,
                    prompt=prompt,
                    temperature=temperature,
                    timeout=timeout,
                    want_json=want_json,
                    json_schema=json_schema,
                    attachments=attachments,
                )
            else:
                g_key = (
                    str(gemini_api_key_override).strip()
                    if gemini_api_key_override is not None
                    else get_provider_api_key("gemini")
                )
                g_models = _dedupe(
                    (gemini_models or [])
                    + [_get_setting("GEMINI_MODEL_NAME")]
                    + list(DEFAULT_GEMINI_MODELS)
                )
                res = _call_gemini(
                    api_key=g_key,
                    models=g_models,
                    system_instruction=system_instruction,
                    prompt=prompt,
                    temperature=temperature,
                    timeout=timeout,
                    want_json=want_json,
                    json_schema=json_schema,
                    attachments=attachments,
                )

            if want_json and isinstance(getattr(res, "text", None), str) and res.text.strip():
                res.text = normalize_json_for_schema(res.text, response_schema=response_schema)
            logger.info("LLM sukses via provider=%s model=%s", res.provider, res.model)
            _PROVIDER_COOLDOWN_UNTIL.pop(provider, None)
            return res
        except LLMProviderError as exc:
            last_error = exc
            _mark_provider_failed(provider, getattr(exc, "status_code", None))
            logger.warning(
                "Provider AI '%s' gagal (%s). Mencoba provider cadangan berikutnya jika tersedia.",
                provider,
                exc,
            )
            continue

    raise last_error or LLMProviderError("Semua layanan AI gagal merespons.", status_code=502)
