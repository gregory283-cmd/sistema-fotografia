import os
from pathlib import Path
from urllib.parse import urlparse

import dj_database_url
from django.core.exceptions import ImproperlyConfigured
from dotenv import dotenv_values, load_dotenv

BASE_DIR = Path(__file__).resolve().parent.parent
load_dotenv(BASE_DIR / ".env")

_dotenv_settings = dotenv_values(BASE_DIR / ".env")


def _csv_setting_values(name, default=""):
    sources = (_dotenv_settings.get(name), os.getenv(name))
    if not any(sources):
        sources = (default,)
    return list(dict.fromkeys(
        item.strip()
        for source in sources
        if source
        for item in source.split(",")
        if item.strip()
    ))

SECRET_KEY = os.getenv("DJANGO_SECRET_KEY") or os.getenv("SECRET_KEY", "unsafe-local-development-key-change-before-deploy")
DEBUG = (os.getenv("DEBUG") or os.getenv("DJANGO_DEBUG", "False")).lower() in {"1", "true", "yes"}
ALLOWED_HOSTS = _csv_setting_values("DJANGO_ALLOWED_HOSTS", "127.0.0.1,localhost")
for host in (os.getenv("RENDER_EXTERNAL_HOSTNAME"), ".onrender.com", "localhost", "127.0.0.1"):
    if host and host not in ALLOWED_HOSTS:
        ALLOWED_HOSTS.append(host)
CSRF_TRUSTED_ORIGINS = [
    origin.rstrip("/")
    for origin in _csv_setting_values("CSRF_TRUSTED_ORIGINS")
]
if "https://*.onrender.com" not in CSRF_TRUSTED_ORIGINS:
    CSRF_TRUSTED_ORIGINS.append("https://*.onrender.com")
if not DEBUG and (SECRET_KEY.startswith("unsafe-") or len(SECRET_KEY) < 44):
    raise ImproperlyConfigured("En producción define DJANGO_SECRET_KEY con al menos 44 caracteres aleatorios.")
SEASON_MULTIPLIER = float(os.getenv("SEASON_MULTIPLIER", "1.0"))
WA_PHONE = os.getenv("WA_PHONE", "584164338030")
GOOGLE_CLIENT_ID = os.getenv("GOOGLE_CLIENT_ID", "").strip()
PUBLIC_SITE_URL = os.getenv("PUBLIC_SITE_URL", "").rstrip("/")
WEBAUTHN_ORIGIN = os.getenv("WEBAUTHN_ORIGIN", PUBLIC_SITE_URL or "http://127.0.0.1:8000").rstrip("/")
WEBAUTHN_RP_ID = os.getenv("WEBAUTHN_RP_ID", urlparse(WEBAUTHN_ORIGIN).hostname or "localhost").strip().lower()
INSTAGRAM_APP_ID = os.getenv("INSTAGRAM_APP_ID", "").strip()
INSTAGRAM_APP_SECRET = os.getenv("INSTAGRAM_APP_SECRET", "")
INSTAGRAM_CONFIG_ID = os.getenv("INSTAGRAM_CONFIG_ID", "").strip()
INSTAGRAM_REDIRECT_URI = os.getenv("INSTAGRAM_REDIRECT_URI", "").strip()
INSTAGRAM_ACCOUNT_ID = os.getenv("INSTAGRAM_ACCOUNT_ID", "").strip()
INSTAGRAM_SYSTEM_USER_ACCESS_TOKEN = os.getenv(
    "INSTAGRAM_SYSTEM_USER_ACCESS_TOKEN",
    os.getenv("INSTAGRAM_ACCESS_TOKEN", ""),
).strip()
INSTAGRAM_TOKEN_ENCRYPTION_KEY = os.getenv("INSTAGRAM_TOKEN_ENCRYPTION_KEY", "").strip()
INSTAGRAM_GRAPH_API_VERSION = os.getenv("INSTAGRAM_GRAPH_API_VERSION", "v27.0").strip()
INSTAGRAM_SYNC_LIMIT = int(os.getenv("INSTAGRAM_SYNC_LIMIT", "10000"))
INSTAGRAM_SYNC_INTERVAL_SECONDS = int(os.getenv("INSTAGRAM_SYNC_INTERVAL_SECONDS", "900"))
INSTAGRAM_ACCESS_TOKEN_EXPIRES_AT = os.getenv("INSTAGRAM_ACCESS_TOKEN_EXPIRES_AT", "").strip()
instagram_redirect = urlparse(INSTAGRAM_REDIRECT_URI)
if instagram_redirect.scheme == "https" and instagram_redirect.hostname:
    if instagram_redirect.hostname not in ALLOWED_HOSTS:
        ALLOWED_HOSTS.append(instagram_redirect.hostname)
    trusted_redirect_origin = f"https://{instagram_redirect.netloc}"
    if trusted_redirect_origin not in CSRF_TRUSTED_ORIGINS:
        CSRF_TRUSTED_ORIGINS.append(trusted_redirect_origin)
PAGO_MOVIL_BANK = os.getenv("PAGO_MOVIL_BANK", "").strip()
PAGO_MOVIL_PHONE = os.getenv("PAGO_MOVIL_PHONE", "").strip()
PAGO_MOVIL_ID = os.getenv("PAGO_MOVIL_ID", "").strip()
PAGO_MOVIL_HOLDER = os.getenv("PAGO_MOVIL_HOLDER", "").strip()
PAGO_MOVIL_ACCOUNT_TYPE = os.getenv("PAGO_MOVIL_ACCOUNT_TYPE", "").strip()
PAGO_MOVIL_VES_PER_USD = os.getenv("PAGO_MOVIL_VES_PER_USD", "").strip()
BCV_AUTO_SYNC = os.getenv("BCV_AUTO_SYNC", "true").lower() in {"true", "1", "yes"}
BCV_CA_BUNDLE = os.getenv("BCV_CA_BUNDLE", "").strip()
BCV_USE_SYSTEM_CA = os.getenv("BCV_USE_SYSTEM_CA", "true").lower() in {"true", "1", "yes"}
PAGO_MOVIL_ENABLED = os.getenv("PAGO_MOVIL_ENABLED", "true").strip().lower() in {"1", "true", "yes", "on"}
PAGO_MOVIL_DEMO = DEBUG and not all((PAGO_MOVIL_BANK, PAGO_MOVIL_PHONE, PAGO_MOVIL_ID, PAGO_MOVIL_HOLDER))
if PAGO_MOVIL_DEMO:
    PAGO_MOVIL_BANK = "Banco de prueba"
    PAGO_MOVIL_PHONE = "+584120000000"
    PAGO_MOVIL_ID = "V-00000000"
    PAGO_MOVIL_HOLDER = "EUSNOLIA - DATOS DE PRUEBA"
    PAGO_MOVIL_ACCOUNT_TYPE = "Cuenta de prueba"
    PAGO_MOVIL_VES_PER_USD = PAGO_MOVIL_VES_PER_USD or "1"
EMAIL_BACKEND = os.getenv("EMAIL_BACKEND", "django.core.mail.backends.smtp.EmailBackend")
ANYMAIL = {"RESEND_API_KEY": os.getenv("RESEND_API_KEY", "").strip(), "REQUESTS_TIMEOUT": 10}
EMAIL_HOST = os.getenv("EMAIL_HOST", "")
EMAIL_PORT = int(os.getenv("EMAIL_PORT", "587"))
EMAIL_HOST_USER = os.getenv("EMAIL_HOST_USER", "")
EMAIL_HOST_PASSWORD = os.getenv("EMAIL_HOST_PASSWORD", "")
EMAIL_USE_TLS = os.getenv("EMAIL_USE_TLS", "true").lower() in {"1", "true", "yes"}
EMAIL_USE_SSL = os.getenv("EMAIL_USE_SSL", "false").lower() in {"1", "true", "yes"}
if EMAIL_USE_TLS and EMAIL_USE_SSL:
    raise ImproperlyConfigured("Configura EMAIL_USE_TLS o EMAIL_USE_SSL, pero no ambos.")
DEFAULT_FROM_EMAIL = os.getenv("DEFAULT_FROM_EMAIL", "Eusnolia Fotografía <noreply@eusnolia.com>")
EMAIL_TIMEOUT = 10
WHATSAPP_ACCESS_TOKEN = os.getenv("WHATSAPP_ACCESS_TOKEN", "") or os.getenv("WHATSAPP_TOKEN", "")
WHATSAPP_DELIVERY_MODE = os.getenv("WHATSAPP_DELIVERY_MODE", "link")
WHATSAPP_FREE_SERVICE_URL = os.getenv("WHATSAPP_FREE_SERVICE_URL", "").strip()
WHATSAPP_FREE_SERVICE_TOKEN = os.getenv("WHATSAPP_FREE_SERVICE_TOKEN", "")
WHATSAPP_PHONE_NUMBER_ID = os.getenv("WHATSAPP_PHONE_NUMBER_ID", "") or os.getenv("WHATSAPP_PHONE_ID", "")
WHATSAPP_API_VERSION = os.getenv("WHATSAPP_API_VERSION", "v23.0")
WHATSAPP_TEMPLATE_NAME = os.getenv("WHATSAPP_TEMPLATE_NAME", "appointment_update")
WHATSAPP_TEMPLATE_URL_BUTTON_INDEX = os.getenv("WHATSAPP_TEMPLATE_URL_BUTTON_INDEX", "").strip()
WHATSAPP_TEMPLATE_LANGUAGE = os.getenv("WHATSAPP_TEMPLATE_LANGUAGE", "es")
WHATSAPP_CONFIRMATION_TEMPLATE_NAME = os.getenv("WHATSAPP_CONFIRMATION_TEMPLATE_NAME", "confirmacion_sesion").strip()
WHATSAPP_CONFIRMATION_TEMPLATE_LANGUAGE = os.getenv("WHATSAPP_CONFIRMATION_TEMPLATE_LANGUAGE", WHATSAPP_TEMPLATE_LANGUAGE).strip()
WHATSAPP_OTP_TEMPLATE_NAME = os.getenv("WHATSAPP_OTP_TEMPLATE_NAME", "verification_code").strip()
WHATSAPP_OTP_TEMPLATE_LANGUAGE = os.getenv("WHATSAPP_OTP_TEMPLATE_LANGUAGE", "es").strip()
_whatsapp_otp_simulate = os.getenv("WHATSAPP_OTP_SIMULATE", "").strip().lower()
WHATSAPP_OTP_SIMULATE = _whatsapp_otp_simulate in {"1", "true", "yes"} if _whatsapp_otp_simulate else DEBUG
WHATSAPP_OTP_MAX_PER_HOUR = int(os.getenv("WHATSAPP_OTP_MAX_PER_HOUR", "3"))
BOOKING_MAX_PER_HOUR = int(os.getenv("BOOKING_MAX_PER_HOUR", "5"))
BOOKING_ALERT_EMAIL = os.getenv("BOOKING_ALERT_EMAIL", "").strip()
BOOKING_ALERT_WHATSAPP = os.getenv("BOOKING_ALERT_WHATSAPP", "").strip()
NOTIFICATION_MAX_ATTEMPTS = int(os.getenv("NOTIFICATION_MAX_ATTEMPTS", "5"))
NOTIFICATION_LEASE_SECONDS = int(os.getenv("NOTIFICATION_LEASE_SECONDS", "600"))
NOTIFICATIONS_SYNC = os.getenv("NOTIFICATIONS_SYNC", "true").strip().lower() in {"1", "true", "yes"}
CRON_SECRET_TOKEN = os.getenv("CRON_SECRET_TOKEN", "").strip()
API_RATE_LIMIT_WINDOW_SECONDS = int(os.getenv("API_RATE_LIMIT_WINDOW_SECONDS", "900"))
ADMIN_LOGIN_MAX_PER_IP = int(os.getenv("ADMIN_LOGIN_MAX_PER_IP", "20"))
ADMIN_LOGIN_MAX_PER_USERNAME = int(os.getenv("ADMIN_LOGIN_MAX_PER_USERNAME", "8"))
OTP_SEND_MAX_PER_IP = int(os.getenv("OTP_SEND_MAX_PER_IP", "20"))
OTP_SEND_MAX_PER_EMAIL = int(os.getenv("OTP_SEND_MAX_PER_EMAIL", "5"))
OTP_VERIFY_MAX_PER_IP = int(os.getenv("OTP_VERIFY_MAX_PER_IP", "30"))
OTP_VERIFY_MAX_PER_EMAIL = int(os.getenv("OTP_VERIFY_MAX_PER_EMAIL", "12"))
GALLERY_PIN_MAX_PER_IP = int(os.getenv("GALLERY_PIN_MAX_PER_IP", "20"))
GALLERY_PIN_MAX_PER_GALLERY = int(os.getenv("GALLERY_PIN_MAX_PER_GALLERY", "8"))
SECURE_HSTS_SECONDS = int(os.getenv("DJANGO_SECURE_HSTS_SECONDS", "0"))
GALLERY_LOCAL_ROOT = Path(os.getenv("GALLERY_LOCAL_ROOT", str(BASE_DIR / "media")))
GALLERY_MAX_UPLOAD_BYTES = int(os.getenv("GALLERY_MAX_UPLOAD_BYTES", str(20 * 1024 * 1024)))
GALLERY_MAX_UPLOAD_BATCH_BYTES = int(os.getenv("GALLERY_MAX_UPLOAD_BATCH_BYTES", str(100 * 1024 * 1024)))
GALLERY_MAX_IMAGE_PIXELS = int(os.getenv("GALLERY_MAX_IMAGE_PIXELS", "50000000"))
GALLERY_PURGE_AFTER_EXPIRED_DAYS = int(os.getenv("GALLERY_PURGE_AFTER_EXPIRED_DAYS", "90"))
VERIFICATION_PURGE_AFTER_EXPIRED_DAYS = int(os.getenv("VERIFICATION_PURGE_AFTER_EXPIRED_DAYS", "7"))
AWS_ACCESS_KEY_ID = os.getenv("AWS_ACCESS_KEY_ID", "").strip()
AWS_SECRET_ACCESS_KEY = os.getenv("AWS_SECRET_ACCESS_KEY", "")
AWS_STORAGE_BUCKET_NAME = os.getenv("AWS_STORAGE_BUCKET_NAME", "").strip()
AWS_S3_ENDPOINT_URL = os.getenv("AWS_S3_ENDPOINT_URL", "").strip()
AWS_S3_CUSTOM_DOMAIN = os.getenv("AWS_S3_CUSTOM_DOMAIN", "").strip() or None
AWS_S3_REGION_NAME = "auto"
AWS_S3_SIGNATURE_VERSION = "s3v4"
AWS_DEFAULT_ACL = None
AWS_QUERYSTRING_AUTH = True
GALLERY_STORAGE_BACKEND = os.getenv("GALLERY_STORAGE_BACKEND", "").strip().lower()
if not GALLERY_STORAGE_BACKEND:
    GALLERY_STORAGE_BACKEND = "s3" if AWS_STORAGE_BUCKET_NAME else "filesystem"
GALLERY_S3_BUCKET = os.getenv("GALLERY_S3_BUCKET", "").strip() or AWS_STORAGE_BUCKET_NAME
GALLERY_S3_REGION = os.getenv("GALLERY_S3_REGION", AWS_S3_REGION_NAME).strip()
GALLERY_S3_ENDPOINT_URL = os.getenv("GALLERY_S3_ENDPOINT_URL", "").strip() or AWS_S3_ENDPOINT_URL
GALLERY_S3_ACCESS_KEY = os.getenv("GALLERY_S3_ACCESS_KEY", "") or AWS_ACCESS_KEY_ID
GALLERY_S3_SECRET_KEY = os.getenv("GALLERY_S3_SECRET_KEY", "") or AWS_SECRET_ACCESS_KEY
GALLERY_S3_PREFIX = os.getenv("GALLERY_S3_PREFIX", "private-galleries").strip("/")

INSTALLED_APPS = [
    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    "anymail",
    "apps.accounts.apps.AccountsConfig",
    "apps.bookings.apps.BookingsConfig",
    "apps.catalog.apps.CatalogConfig",
    "apps.core.apps.CoreConfig",
    "apps.dashboard.apps.DashboardConfig",
    "apps.galleries.apps.GalleriesConfig",
]
if GALLERY_STORAGE_BACKEND == "s3" or AWS_STORAGE_BUCKET_NAME:
    INSTALLED_APPS.append("storages")

MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "whitenoise.middleware.WhiteNoiseMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
]

ROOT_URLCONF = "config.urls"
TEMPLATES = [{
    "BACKEND": "django.template.backends.django.DjangoTemplates",
    "DIRS": [BASE_DIR / "templates"],
    "APP_DIRS": True,
    "OPTIONS": {"context_processors": [
        "django.template.context_processors.debug",
        "django.template.context_processors.request",
        "django.contrib.auth.context_processors.auth",
        "django.contrib.messages.context_processors.messages",
        "apps.accounts.context_processors.admin_access",
    ]},
}]

WSGI_APPLICATION = "config.wsgi.application"
ASGI_APPLICATION = "config.asgi.application"

database_url = os.getenv("DATABASE_URL", "")
if database_url:
    if urlparse(database_url).scheme not in {"postgres", "postgresql", "postgresql+psycopg"}:
        raise ValueError("DATABASE_URL debe apuntar a PostgreSQL.")
    DATABASES = {"default": dj_database_url.parse(database_url, conn_max_age=600, ssl_require=True)}
else:
    DATABASES = {"default": {
        "ENGINE": "django.db.backends.postgresql",
        "NAME": os.getenv("POSTGRES_DB", "eusnolia"),
        "USER": os.getenv("POSTGRES_USER", "postgres"),
        "PASSWORD": os.getenv("POSTGRES_PASSWORD", ""),
        "HOST": os.getenv("POSTGRES_HOST", "127.0.0.1"),
        "PORT": os.getenv("POSTGRES_PORT", "5432"),
        "CONN_MAX_AGE": 60,
        "OPTIONS": {"connect_timeout": 5},
    }}

AUTH_PASSWORD_VALIDATORS = [
    {"NAME": "django.contrib.auth.password_validation.UserAttributeSimilarityValidator"},
    {"NAME": "django.contrib.auth.password_validation.MinimumLengthValidator"},
    {"NAME": "django.contrib.auth.password_validation.CommonPasswordValidator"},
    {"NAME": "django.contrib.auth.password_validation.NumericPasswordValidator"},
]

LANGUAGE_CODE = "es"
TIME_ZONE = "America/Caracas"
USE_I18N = True
USE_TZ = True

STATIC_URL = "/static/"
STATIC_ROOT = BASE_DIR / "staticfiles"
STATICFILES_DIRS = [BASE_DIR / "static"]
MEDIA_ROOT = BASE_DIR / "media"
MEDIA_URL = "/media/"
staticfiles_backend = (
    "django.contrib.staticfiles.storage.StaticFilesStorage"
    if DEBUG else "whitenoise.storage.CompressedManifestStaticFilesStorage"
)
STORAGES = {
    "default": (
        {
            "BACKEND": "storages.backends.s3.S3Storage",
            "OPTIONS": {
                "access_key": AWS_ACCESS_KEY_ID or None,
                "secret_key": AWS_SECRET_ACCESS_KEY or None,
                "bucket_name": AWS_STORAGE_BUCKET_NAME,
                "endpoint_url": AWS_S3_ENDPOINT_URL or None,
                "custom_domain": AWS_S3_CUSTOM_DOMAIN,
                "region_name": AWS_S3_REGION_NAME,
                "signature_version": AWS_S3_SIGNATURE_VERSION,
                "default_acl": AWS_DEFAULT_ACL,
                "querystring_auth": AWS_QUERYSTRING_AUTH,
            },
        }
        if AWS_STORAGE_BUCKET_NAME
        else {"BACKEND": "django.core.files.storage.FileSystemStorage"}
    ),
    "staticfiles": {"BACKEND": staticfiles_backend},
}

DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"
SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")
SECURE_CONTENT_TYPE_NOSNIFF = True
SESSION_COOKIE_HTTPONLY = True
SESSION_COOKIE_AGE = 60 * 60 * 8
SESSION_COOKIE_SAMESITE = "Lax"
SESSION_COOKIE_SECURE = not DEBUG
CSRF_COOKIE_HTTPONLY = True
CSRF_COOKIE_SAMESITE = "Lax"
CSRF_COOKIE_SECURE = not DEBUG
X_FRAME_OPTIONS = "DENY"
SECURE_CROSS_ORIGIN_OPENER_POLICY = "same-origin-allow-popups"
SECURE_REFERRER_POLICY = "strict-origin-when-cross-origin"