import ipaddress
import logging
import os
import re
import shutil
import tempfile
from urllib.parse import urlparse

import cloudinary.uploader
from django.conf import settings
from django.template.loader import render_to_string

logger = logging.getLogger(__name__)

_HTML = None
_default_url_fetcher = None


def _load_weasyprint():
    """Memuat WeasyPrint hanya ketika PDF benar-benar diminta."""
    global _HTML, _default_url_fetcher
    if _HTML is not None:
        return _HTML, _default_url_fetcher
    try:
        from weasyprint import HTML, default_url_fetcher
    except ImportError:
        try:
            from weasyprint import HTML
            from weasyprint.urls import default_url_fetcher
        except ImportError:
            from weasyprint.urls import URLFetcher
            from weasyprint import HTML
            default_url_fetcher = URLFetcher()
    _HTML = HTML
    _default_url_fetcher = default_url_fetcher
    return _HTML, _default_url_fetcher


def _sanitize_html_for_pdf(raw_html: str) -> str:
    """
    Membersihkan konten HTML surat dari tag dan atribut berbahaya (XSS / SSRF via WeasyPrint)
    namun tetap mempertahankan tag pemformatan surat resmi (<p>, <table>, <tr>, <td>, <b>, <u>, <i>, <br>, dll).
    """
    if not raw_html or not isinstance(raw_html, str):
        return ""

    cleaned = re.sub(
        r"<\s*(script|iframe|object|embed|applet|form|input|button|link|meta|base|style)\b[^>]*>.*?<\s*/\s*\1\s*>",
        "",
        raw_html,
        flags=re.IGNORECASE | re.DOTALL,
    )
    cleaned = re.sub(
        r"<\s*(script|iframe|object|embed|applet|form|input|button|link|meta|base)\b[^>]*/?\s*>",
        "",
        cleaned,
        flags=re.IGNORECASE,
    )
    cleaned = re.sub(
        r"\s+on[a-z]+\s*=\s*(['\"].*?['\"]|[^\s>]+)",
        "",
        cleaned,
        flags=re.IGNORECASE | re.DOTALL,
    )
    cleaned = re.sub(
        r"(href|src)\s*=\s*['\"]\s*(javascript:|file:|vbscript:)[^'\"]*['\"]",
        r'\1="#"',
        cleaned,
        flags=re.IGNORECASE,
    )
    return cleaned


def _safe_weasyprint_url_fetcher(url: str, *args, **kwargs):
    """
    URL fetcher aman untuk WeasyPrint guna mencegah Server-Side Request Forgery (SSRF)
    dan pembacaan file lokal server (`file://`).
    Mengizinkan `data:image/...` (untuk QR Code TTE Base64) dan HTTPS publik yang aman.
    """
    _, default_url_fetcher = _load_weasyprint()
    if url.startswith("data:image/"):
        return default_url_fetcher(url, *args, **kwargs)

    parsed = urlparse(url)
    scheme = (parsed.scheme or "").lower()
    if scheme not in ("http", "https"):
        raise ValueError(f"Skema URL '{scheme}' diblokir demi keamanan pada perender PDF.")

    hostname = (parsed.hostname or "").lower()
    if not hostname or hostname in ("localhost", "127.0.0.1", "0.0.0.0", "::1") or hostname.endswith(".local") or hostname.endswith(".internal"):
        raise ValueError(f"Host internal '{hostname}' diblokir pada perender PDF.")

    try:
        ip_obj = ipaddress.ip_address(hostname)
        if ip_obj.is_private or ip_obj.is_loopback or ip_obj.is_link_local or ip_obj.is_reserved:
            raise ValueError(f"Alamat IP privat/internal '{hostname}' diblokir pada perender PDF.")
    except ValueError as exc:
        if "diblokir" in str(exc):
            raise

    return default_url_fetcher(url, *args, **kwargs)


def render_and_upload_pdf(template_path, context_data):
    """
    1. Sanitasi konten HTML dinamis dan render template HTML dengan context data.
    2. Cetak menjadi file PDF via WeasyPrint dengan URL fetcher aman (anti-SSRF).
    3. Upload file PDF ke Cloudinary secara mandiri dan kembalikan URL amannya (secure_url).
    4. Selalu hapus file PDF sementara di disk lokal pada blok finally.
    """
    HTML, _ = _load_weasyprint()
    if not template_path:
        template_path = "kerangka-surat/base_surat.html"

    safe_context = dict(context_data or {})
    for content_key in ("final_content", "final_approved_content", "isi_surat"):
        if content_key in safe_context and isinstance(safe_context[content_key], str):
            safe_context[content_key] = _sanitize_html_for_pdf(safe_context[content_key])

    # Render string HTML menggunakan template engine Django dengan mekanisme fallback aman
    try:
        html_string = render_to_string(template_path, safe_context)
    except Exception:
        fallback_path = "kerangka-surat/base_surat.html"
        html_string = render_to_string(fallback_path, safe_context)

    pdf_temp_path = None
    try:
        # Cetak PDF ke file temporary sistem
        with tempfile.NamedTemporaryFile(suffix=".pdf", delete=False) as output_pdf:
            pdf_temp_path = output_pdf.name

        HTML(string=html_string, url_fetcher=_safe_weasyprint_url_fetcher).write_pdf(pdf_temp_path)

        # Bersihkan nomor surat dari garis miring
        nomor_surat_clean = str(safe_context.get("nomor_surat", "unknown")).replace("/", "_")
        surat_id = safe_context.get("id") or safe_context.get("surat_request_id")

        # Simpan berkas PDF secara persisten di disk lokal (Internal Document Gateway)
        try:
            pdf_dir = os.path.join(settings.BASE_DIR, "media", "generated_pdf")
            os.makedirs(pdf_dir, exist_ok=True)
            local_named_path = os.path.join(pdf_dir, f"surat_{nomor_surat_clean}.pdf")
            shutil.copyfile(pdf_temp_path, local_named_path)
            if surat_id:
                local_id_path = os.path.join(pdf_dir, f"surat_{surat_id}.pdf")
                shutil.copyfile(pdf_temp_path, local_id_path)
        except Exception as store_err:
            logger.warning("Gagal menyimpan salinan PDF lokal: %s", store_err)

        secure_url = (
            f"/surat/requests/{surat_id}/preview-pdf/"
            if surat_id
            else f"/media/generated_pdf/surat_{nomor_surat_clean}.pdf"
        )

        local_copy = os.path.join(settings.BASE_DIR, "media", "generated_pdf", f"surat_{nomor_surat_clean}.pdf")
        if (
            getattr(settings, "CLOUDINARY_CLOUD_NAME", "")
            and getattr(settings, "CLOUDINARY_API_KEY", "")
            and os.path.exists(local_copy)
        ):
            import threading

            def _bg_upload(path_on_disk: str, pub_id: str) -> None:
                try:
                    cloudinary.uploader.upload(
                        path_on_disk,
                        resource_type="image",
                        type="upload",
                        access_mode="public",
                        folder="autosurat_output",
                        public_id=pub_id,
                        format="pdf",
                        overwrite=True,
                    )
                except Exception as cloud_err:
                    logger.debug("Background Cloudinary upload skipped: %s", cloud_err)

            threading.Thread(
                target=_bg_upload,
                args=(local_copy, f"surat_{nomor_surat_clean}"),
                daemon=True,
            ).start()

    except Exception as e:
        logger.error("Kendala render PDF: %s", e)
        raise RuntimeError(f"Gagal memproses dokumen PDF: {str(e)}")
    finally:
        if pdf_temp_path and os.path.exists(pdf_temp_path):
            try:
                os.remove(pdf_temp_path)
            except OSError:
                pass

    return secure_url.strip() if secure_url else None
