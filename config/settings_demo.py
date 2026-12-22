import tempfile
from pathlib import Path

from .settings_test import *

DEBUG = True
DATABASES = {
    "default": {
        "ENGINE": "django.db.backends.sqlite3",
        "NAME": str(Path(tempfile.gettempdir()) / "eusnolia-demo.sqlite3"),
    }
}
EMAIL_BACKEND = "django.core.mail.backends.console.EmailBackend"
PAGO_MOVIL_BANK = "Banco de prueba"
PAGO_MOVIL_PHONE = "+584120000000"
PAGO_MOVIL_ID = "V-00000000"
PAGO_MOVIL_HOLDER = "EUSNOLIA - DATOS DE PRUEBA"
PAGO_MOVIL_ACCOUNT_TYPE = "Cuenta de prueba"
PAGO_MOVIL_VES_PER_USD = "1"
PAGO_MOVIL_DEMO = True
PAGO_MOVIL_ENABLED = True
WHATSAPP_ACCESS_TOKEN = ""
BOOKING_ALERT_EMAIL = ""
BOOKING_ALERT_WHATSAPP = ""