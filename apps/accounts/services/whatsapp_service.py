import logging
import re

import requests
from django.conf import settings

logger = logging.getLogger(__name__)


def enviar_otp_whatsapp(telefono, codigo):
    if settings.WHATSAPP_OTP_SIMULATE:
        print(f"OTP WhatsApp simulado para {telefono}: {codigo}")
        return {"sent": True, "simulated": True, "testCode": codigo}

    access_token = settings.WHATSAPP_ACCESS_TOKEN
    phone_number_id = settings.WHATSAPP_PHONE_NUMBER_ID
    template_name = settings.WHATSAPP_OTP_TEMPLATE_NAME
    template_language = settings.WHATSAPP_OTP_TEMPLATE_LANGUAGE
    if not all((access_token, phone_number_id, template_name, template_language)):
        logger.error("WhatsApp OTP no configurado: falta token, phone number ID o plantilla de autenticación.")
        return {"sent": False, "simulated": False, "error": "not_configured"}

    recipient = re.sub(r"\D", "", telefono)
    if not re.fullmatch(r"[1-9][0-9]{6,14}", recipient):
        logger.warning("WhatsApp OTP rechazado por formato de destinatario inválido.")
        return {"sent": False, "simulated": False, "error": "invalid_recipient"}

    message = {
        "messaging_product": "whatsapp",
        "recipient_type": "individual",
        "to": recipient,
        "type": "template",
        "template": {
            "name": template_name,
            "language": {"code": template_language},
            "components": [
                {
                    "type": "body",
                    "parameters": [{"type": "text", "text": codigo}],
                },
                {
                    "type": "button",
                    "sub_type": "url",
                    "index": "0",
                    "parameters": [{"type": "text", "text": codigo}],
                },
            ],
        },
    }
    url = f"https://graph.facebook.com/{settings.WHATSAPP_API_VERSION}/{phone_number_id}/messages"
    try:
        response = requests.post(
            url,
            headers={
                "Authorization": f"Bearer {access_token}",
                "Content-Type": "application/json",
            },
            json=message,
            timeout=settings.EMAIL_TIMEOUT,
        )
        response.raise_for_status()
    except requests.HTTPError as error:
        status_code = error.response.status_code if error.response is not None else "desconocido"
        logger.error("WhatsApp Cloud API rechazó el OTP (HTTP %s).", status_code)
        return {"sent": False, "simulated": False, "error": "provider_rejected"}
    except requests.RequestException:
        logger.warning("No se pudo conectar con WhatsApp Cloud API para enviar el OTP.", exc_info=True)
        return {"sent": False, "simulated": False, "error": "provider_unavailable"}
    return {"sent": True, "simulated": False}
