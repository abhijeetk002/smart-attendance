"""Security utilities: Rate limiting, IP detection, and security audit logging."""
import time
from django.core.cache import cache
from .models import AuditLog


def get_client_ip(request) -> str:
    """Extract real client IP address handling reverse proxies securely."""
    x_forwarded_for = request.META.get("HTTP_X_FORWARDED_FOR")
    if x_forwarded_for:
        ip = x_forwarded_for.split(",")[0].strip()
    else:
        ip = request.META.get("REMOTE_ADDR", "0.0.0.0")
    return ip


def is_rate_limited(key: str, limit: int, window_seconds: int) -> tuple[bool, int]:
    """Check if key has reached or exceeded rate limit without incrementing.

    Returns:
        (is_blocked: bool, seconds_remaining: int)
    """
    now = time.time()
    cache_key = f"rl:{key}"
    timestamps = cache.get(cache_key, [])
    valid_timestamps = [t for t in timestamps if now - t < window_seconds]

    if len(valid_timestamps) >= limit:
        oldest = min(valid_timestamps)
        seconds_remaining = max(1, int(window_seconds - (now - oldest)))
        return True, seconds_remaining

    return False, 0


def record_failed_attempt(key: str, window_seconds: int):
    """Record a failed or rate-counted event."""
    now = time.time()
    cache_key = f"rl:{key}"
    timestamps = cache.get(cache_key, [])
    valid_timestamps = [t for t in timestamps if now - t < window_seconds]
    valid_timestamps.append(now)
    cache.set(cache_key, valid_timestamps, timeout=window_seconds)


def reset_rate_limit(key: str):
    """Clear rate limit counter after successful action (e.g. valid login)."""
    cache_key = f"rl:{key}"
    cache.delete(cache_key)


def record_security_audit(
    request,
    reason: str,
    success: bool = False,
    student=None,
    subject: str = "",
    distance_m: float = None,
    lat: float = 0.0,
    lon: float = 0.0,
):
    """Helper to log security incidents directly into AuditLog."""
    user = student or (request.user if getattr(request, "user", None) and request.user.is_authenticated else None)
    name = user.full_name if user else "Anonymous"
    email = user.email if user else get_client_ip(request)

    AuditLog.objects.create(
        student=user if (user and getattr(user, "is_authenticated", False)) else None,
        student_name=name,
        student_email=email,
        subject=subject or f"IP: {get_client_ip(request)}",
        success=success,
        reason=reason,
        distance_m=distance_m,
        student_lat=lat,
        student_lon=lon,
    )
