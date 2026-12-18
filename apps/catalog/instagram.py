from datetime import timedelta
import hashlib
import hmac
from urllib.parse import parse_qsl, urlencode, urlparse, urlunparse

import requests
from cryptography.fernet import Fernet, InvalidToken
from django.conf import settings
from django.core.exceptions import ImproperlyConfigured
from django.db import transaction
from django.utils import timezone
from django.utils.dateparse import parse_datetime

from .models import InstagramAccessToken, InstagramMedia


class InstagramSyncError(RuntimeError):
    pass


def _fernet():
    key = settings.INSTAGRAM_TOKEN_ENCRYPTION_KEY
    if not key:
        raise ImproperlyConfigured("Configura INSTAGRAM_TOKEN_ENCRYPTION_KEY antes de sincronizar Instagram.")
    try:
        return Fernet(key.encode("ascii"))
    except (ValueError, UnicodeEncodeError):
        raise ImproperlyConfigured("INSTAGRAM_TOKEN_ENCRYPTION_KEY no es una clave Fernet válida.") from None


def _decode_response(response):
    try:
        payload = response.json()
    except ValueError:
        raise InstagramSyncError("La API de Instagram devolvió una respuesta no válida.") from None
    if not isinstance(payload, dict):
        raise InstagramSyncError(f"La API de Instagram respondió HTTP {response.status_code}.")
    error = payload.get("error")
    if error or payload.get("error_type"):
        message = error.get("message", "Error de autenticación o permisos") if isinstance(error, dict) else (
            payload.get("error_message") or "Error de autenticación o permisos"
        )
        raise InstagramSyncError(f"Instagram API: {message}")
    if not response.ok:
        raise InstagramSyncError(f"La API de Instagram respondió HTTP {response.status_code}.")
    return payload


def _request_json(url, params=None):
    try:
        response = requests.get(url, params=params, timeout=(5, 25))
    except requests.RequestException:
        raise InstagramSyncError("No se pudo conectar con la API de Instagram.") from None
    return _decode_response(response)


def _extract_access_token(payload):
    result = payload
    if isinstance(payload.get("data"), list) and payload["data"]:
        result = payload["data"][0]
    token = result.get("access_token") if isinstance(result, dict) else None
    if not token:
        raise InstagramSyncError("Meta no devolvió un token de acceso.")
    expires_in = int(result["expires_in"]) if result.get("expires_in") else None
    return token, expires_in


def _graph_version():
    version = settings.INSTAGRAM_GRAPH_API_VERSION
    return version if version.startswith("v") else f"v{version}"


def _graph_api_url(path):
    return f"https://graph.facebook.com/{_graph_version()}/{path.lstrip('/')}"


def _appsecret_proof(token):
    if not settings.INSTAGRAM_APP_SECRET:
        return ""
    return hmac.new(
        settings.INSTAGRAM_APP_SECRET.encode("utf-8"),
        token.encode("utf-8"),
        hashlib.sha256,
    ).hexdigest()


def _authorized_params(token, params=None):
    result = dict(params or {})
    result["access_token"] = token
    proof = _appsecret_proof(token)
    if proof:
        result["appsecret_proof"] = proof
    return result


def graph_get(path, token, params=None):
    return _request_json(_graph_api_url(path), _authorized_params(token, params))


def exchange_unified_login_code(code):
    if not settings.INSTAGRAM_APP_ID or not settings.INSTAGRAM_APP_SECRET:
        raise ImproperlyConfigured("Configura INSTAGRAM_APP_ID y INSTAGRAM_APP_SECRET para conectar Instagram.")
    if not settings.INSTAGRAM_CONFIG_ID:
        raise ImproperlyConfigured("Configura INSTAGRAM_CONFIG_ID para la configuración Unified Login de Instagram.")
    payload = _request_json(_graph_api_url("oauth/access_token"), {
        "client_id": settings.INSTAGRAM_APP_ID,
        "client_secret": settings.INSTAGRAM_APP_SECRET,
        "redirect_uri": settings.INSTAGRAM_REDIRECT_URI,
        "code": code,
    })
    token, expires_in = _extract_access_token(payload)
    business = graph_get("me", token, {"fields": "client_business_id"})
    client_business_id = str(business.get("client_business_id", ""))
    return token, expires_in, client_business_id


def store_unified_login_token(token, expires_in=None, instagram_account_id="", client_business_id=""):
    return _store_token(token, expires_in, instagram_account_id, client_business_id)


def resolve_instagram_account(token, preferred_id=""):
    accounts = graph_get("me/assigned_instagram_accounts", token, {"fields": "id,username"}).get("data", [])
    if not isinstance(accounts, list) or not accounts:
        raise InstagramSyncError("Unified Login no devolvió cuentas Instagram. Revisa los activos compartidos.")
    if preferred_id:
        match = next((account for account in accounts if str(account.get("id")) == preferred_id), None)
        if not match:
            raise InstagramSyncError("INSTAGRAM_ACCOUNT_ID no está asignada a esta conexión Unified Login.")
        return str(match["id"])
    if len(accounts) > 1:
        raise ImproperlyConfigured(
            "El token comparte varias cuentas Instagram; configura INSTAGRAM_ACCOUNT_ID con la cuenta correcta."
        )
    account_id = str(accounts[0].get("id", ""))
    if not account_id:
        raise InstagramSyncError("Meta no devolvió una cuenta Instagram con ID.")
    return account_id


def _store_token(token, expires_in=None, instagram_account_id="", client_business_id=""):
    now = timezone.now()
    expires_at = now + timedelta(seconds=max(1, int(expires_in))) if expires_in else None
    encrypted = _fernet().encrypt(token.encode("utf-8")).decode("ascii")
    with transaction.atomic():
        credential, _ = InstagramAccessToken.objects.select_for_update().get_or_create(
            pk=1,
            defaults={
                "encrypted_access_token": encrypted,
                "expires_at": expires_at,
                "refreshed_at": now,
                "instagram_account_id": instagram_account_id,
                "client_business_id": client_business_id,
            },
        )
        credential.encrypted_access_token = encrypted
        credential.expires_at = expires_at
        credential.refreshed_at = now
        if instagram_account_id:
            credential.instagram_account_id = instagram_account_id
        if client_business_id:
            credential.client_business_id = client_business_id
        credential.save(update_fields=[
            "encrypted_access_token", "expires_at", "refreshed_at", "instagram_account_id",
            "client_business_id", "updated_at",
        ])
    return token


def _bootstrap_token():
    token = settings.INSTAGRAM_SYSTEM_USER_ACCESS_TOKEN
    if not token:
        raise ImproperlyConfigured("Conecta Instagram en /instagram/connect/ o configura INSTAGRAM_SYSTEM_USER_ACCESS_TOKEN.")
    expires_at = parse_datetime(settings.INSTAGRAM_ACCESS_TOKEN_EXPIRES_AT) if settings.INSTAGRAM_ACCESS_TOKEN_EXPIRES_AT else None
    if expires_at and timezone.is_naive(expires_at):
        expires_at = timezone.make_aware(expires_at)
    expires_in = max(1, int((expires_at - timezone.now()).total_seconds())) if expires_at else None
    return _store_token(token, expires_in, instagram_account_id=settings.INSTAGRAM_ACCOUNT_ID)


def _access_token():
    credential = InstagramAccessToken.objects.filter(pk=1).first()
    if credential is None:
        return _bootstrap_token()
    try:
        token = _fernet().decrypt(credential.encrypted_access_token.encode("ascii")).decode("utf-8")
    except (InvalidToken, UnicodeDecodeError, ValueError):
        raise ImproperlyConfigured("No se pudo descifrar el token guardado; revisa INSTAGRAM_TOKEN_ENCRYPTION_KEY.") from None

    now = timezone.now()
    if credential.expires_at and credential.expires_at <= now:
        raise ImproperlyConfigured("El token de Instagram expiró; vuelve a conectar la cuenta desde el panel.")
    return token


def _next_page_url(value):
    if not value:
        return ""
    parsed = urlparse(value)
    if parsed.scheme != "https" or parsed.hostname != "graph.facebook.com":
        raise InstagramSyncError("Instagram devolvió un enlace de paginación no permitido.")
    query = [(key, item) for key, item in parse_qsl(parsed.query, keep_blank_values=True)
             if key not in {"access_token", "appsecret_proof"}]
    return urlunparse(parsed._replace(query=urlencode(query)))


def _https_url(value):
    value = str(value or "")
    return value if value.startswith("https://") else ""


def _media_items(media):
    media_type = str(media.get("media_type", "")).upper()
    children = media.get("children", {}).get("data", []) if media_type == "CAROUSEL_ALBUM" else []
    candidates = children if isinstance(children, list) and children else [media]
    items = []
    for candidate in candidates:
        if not isinstance(candidate, dict):
            continue
        item_type = str(candidate.get("media_type", "IMAGE")).upper()
        media_url = _https_url(candidate.get("media_url"))
        thumbnail_url = _https_url(candidate.get("thumbnail_url"))
        if item_type in {"VIDEO", "REELS"} and media_url:
            items.append({
                "type": "VIDEO",
                "url": media_url,
                "thumbnail_url": thumbnail_url or media_url,
            })
        else:
            image_url = media_url or thumbnail_url
            if image_url:
                items.append({
                    "type": "IMAGE",
                    "url": image_url,
                    "thumbnail_url": image_url,
                })
    return items


def _normalize_media(media):
    if not isinstance(media, dict):
        return None
    instagram_id = str(media.get("id", "")).strip()
    items = _media_items(media)
    if not items:
        return None
    image_url = items[0]["thumbnail_url"] or items[0]["url"]
    published_at = parse_datetime(str(media.get("timestamp", "")))
    if not instagram_id or not image_url or not published_at:
        return None
    if timezone.is_naive(published_at):
        published_at = timezone.make_aware(published_at)
    return {
        "instagram_id": instagram_id,
        "media_type": str(media.get("media_type", "IMAGE"))[:24],
        "media_items": items,
        "caption": str(media.get("caption", ""))[:10000],
        "image_url": image_url,
        "permalink": str(media.get("permalink", ""))[:2048],
        "published_at": published_at,
    }


def sync_instagram_media(limit=None):
    limit = settings.INSTAGRAM_SYNC_LIMIT if limit is None else int(limit)
    if limit < 1:
        raise ValueError("El límite de sincronización debe ser mayor que cero.")
    token = _access_token()
    credential = InstagramAccessToken.objects.get(pk=1)
    instagram_account_id = settings.INSTAGRAM_ACCOUNT_ID or credential.instagram_account_id
    if not instagram_account_id:
        instagram_account_id = resolve_instagram_account(token)
        credential.instagram_account_id = instagram_account_id
        credential.save(update_fields=["instagram_account_id", "updated_at"])

    version = settings.INSTAGRAM_GRAPH_API_VERSION
    if not version.startswith("v"):
        version = f"v{version}"
    url = f"https://graph.facebook.com/{version}/{instagram_account_id}/media"
    params = {
        "fields": "id,caption,media_type,media_url,permalink,timestamp,thumbnail_url,children{media_url,media_type,thumbnail_url}",
        "limit": min(100, limit),
    }
    normalized = []
    seen_pages = set()
    while url and len(normalized) < limit:
        if url in seen_pages:
            break
        seen_pages.add(url)
        payload = _request_json(url, _authorized_params(token, params))
        params = None
        media_items = payload.get("data", [])
        if not isinstance(media_items, list):
            raise InstagramSyncError("La API devolvió una lista de publicaciones no válida.")
        for media in media_items:
            item = _normalize_media(media)
            if item:
                normalized.append(item)
                if len(normalized) >= limit:
                    break
        url = _next_page_url(payload.get("paging", {}).get("next"))

    now = timezone.now()
    with transaction.atomic():
        for item in normalized:
            InstagramMedia.objects.update_or_create(
                instagram_id=item.pop("instagram_id"),
                defaults={**item, "synced_at": now},
            )
    return len(normalized)