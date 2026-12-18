import hashlib
import hmac
from datetime import timedelta

from django.conf import settings
from django.core.cache import cache
from django.db import transaction
from django.http import JsonResponse
from django.utils import timezone

from .models import RateLimitBucket

DISPOSABLE_EMAIL_DOMAINS = {
    "10minutemail.com",
    "dispostable.com",
    "fakeinbox.com",
    "grr.la",
    "guerrillamail.com",
    "guerrillamailblock.com",
    "getnada.com",
    "mailinator.com",
    "maildrop.cc",
    "mintemail.com",
    "sharklasers.com",
    "tempmail.com",
    "temp-mail.org",
    "throwawaymail.com",
    "yopmail.com",
}


def is_disposable_email(email):
    domain = str(email or "").strip().lower().rsplit("@", 1)[-1]
    return any(domain == item or domain.endswith(f".{item}") for item in DISPOSABLE_EMAIL_DOMAINS)


def consume_hourly_cache_limit(scope, identity, limit):
    if limit <= 0:
        return False
    digest = hmac.new(
        settings.SECRET_KEY.encode(),
        f"{scope}:{identity}".encode(),
        hashlib.sha256,
    ).hexdigest()
    key = f"security-hourly:{digest}"
    if cache.add(key, 1, timeout=3600):
        return True
    try:
        count = cache.incr(key)
    except ValueError:
        if cache.add(key, 1, timeout=3600):
            return True
        count = cache.incr(key)
    return count <= limit


def consume_rate_limit(scope, identity, limit, window_seconds):
    now = timezone.now()
    window = timedelta(seconds=window_seconds)
    digest = hmac.new(
        settings.SECRET_KEY.encode(),
        f"{scope}:{identity}".encode(),
        hashlib.sha256,
    ).hexdigest()
    with transaction.atomic():
        bucket, _created = RateLimitBucket.objects.select_for_update().get_or_create(
            key_hash=digest,
            defaults={
                "window_started_at": now,
                "request_count": 0,
                "expires_at": now + window,
            },
        )
        window_end = bucket.window_started_at + window
        if now >= window_end:
            bucket.window_started_at = now
            bucket.request_count = 0
            window_end = now + window
        if bucket.request_count >= limit:
            retry_after = max(1, int((window_end - now).total_seconds()))
            bucket.expires_at = window_end
            bucket.save(update_fields=["expires_at"])
            return False, retry_after
        bucket.request_count += 1
        bucket.expires_at = window_end
        bucket.save(update_fields=["window_started_at", "request_count", "expires_at"])
    return True, 0


def enforce_rate_limit(request, scope, identity, limit, window_seconds=None):
    window_seconds = window_seconds or settings.API_RATE_LIMIT_WINDOW_SECONDS
    address = request.META.get("REMOTE_ADDR", "unknown")
    allowed, retry_after = consume_rate_limit(scope, f"{address}:{identity}", limit, window_seconds)
    if allowed:
        return None
    response = JsonResponse({"error": "Demasiados intentos. Espera antes de volver a probar."}, status=429)
    response["Retry-After"] = str(retry_after)
    return response