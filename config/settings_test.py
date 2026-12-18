from .settings import *

DATABASES = {"default": {"ENGINE": "django.db.backends.sqlite3", "NAME": ":memory:"}}
PASSWORD_HASHERS = ["django.contrib.auth.hashers.MD5PasswordHasher"]
SESSION_COOKIE_SECURE = False
CSRF_COOKIE_SECURE = False
PAGO_MOVIL_DEMO = False
PAGO_MOVIL_ENABLED = True
WHATSAPP_OTP_SIMULATE = True
PAGO_MOVIL_BANK = ""
PAGO_MOVIL_PHONE = ""
PAGO_MOVIL_ID = ""
PAGO_MOVIL_HOLDER = ""
PAGO_MOVIL_ACCOUNT_TYPE = ""