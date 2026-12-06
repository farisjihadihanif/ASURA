"""Utilitas jaringan: IP klien di belakang proxy (Render) dan penghitung rate-limit berbasis cache."""
import hashlib

from django.conf import settings
from django.core.cache import cache


def get_client_ip(request) -> str:
    """IP klien yang dapat dipercaya. Server berada di belakang TRUSTED_PROXY_COUNT proxy (default 1, Render)."""
    xff = str(request.META.get("HTTP_X_FORWARDED_FOR", "") or "")
    hops = [h.strip() for h in xff.split(",") if h.strip()]
    try:
        trusted = int(getattr(settings, "TRUSTED_PROXY_COUNT", 1))
    except (TypeError, ValueError):
        trusted = 1
    if hops and trusted > 0:
        return hops[-trusted] if len(hops) >= trusted else hops[0]
    return str(request.META.get("REMOTE_ADDR", "unknown") or "unknown")


def fingerprint(value: str) -> str:
    return hashlib.sha256(str(value).encode("utf-8")).hexdigest()[:32]


def hit(key: str, ttl: int) -> int:
    """Naikkan penghitung secara atomik dan kembalikan nilai terbarunya."""
    if cache.add(key, 1, timeout=ttl):
        return 1
    try:
        return cache.incr(key)
    except ValueError:
        cache.add(key, 1, timeout=ttl)
        return 1
