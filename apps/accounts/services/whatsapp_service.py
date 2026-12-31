import logging
import os
import re
from urllib.parse import quote, urlsplit

import requests
from django.conf import settings
from django.urls import reverse

logger = logging.getLogger(__name__)


def normalize_whatsapp_digits(phone):
    digits = re.sub(r"\D", "", str(phone or ""))
    if digits.startswith("0") and len(digits) == 11:
        digits = f"58{digits[1:]}"
    if not re.fullmatch(r"[1-9][0-9]{6,14}", digits):
        return ""
    return digits


def normalize_whatsapp_phone(phone):
    digits = normalize_whatsapp_digits(phone)
    return f"+{digits}" if digits else ""


def client_portal_url():
    base = (settings.PUBLIC_SITE_URL or os.getenv("RENDER_EXTERNAL_URL", "")).rstrip("/")
    parsed = urlsplit(base)
    if not parsed.netloc or parsed.username or parsed.password or parsed.query or parsed.fragment:
        return ""
    if parsed.scheme != "https" and not (settings.DEBUG and parsed.scheme == "http"):
        return ""
    return f"{base}{reverse('client_account')}"


class WhatsAppMessageBuilder:
    @staticmethod
    def link(phone, text):
        digits = normalize_whatsapp_digits(phone)
        if not digits:
            raise ValueError("Numero WhatsApp internacional no valido.")
        return f"https://wa.me/{digits}?text={quote(text, safe='')}"

    @staticmethod
    def pre_reservation(appointment, payment):
        return (
            f"Hola Estudio Eusnolia! Acabo de registrar mi reserva para la sesion *{appointment.service.title}* con Nolia.\n\n"
            f"Detalles de mi reserva #{appointment.pk}:\n"
            f"\U0001f4c5 Fecha: {appointment.date:%d/%m/%Y}\n\u23f0 Hora: {appointment.time_slot}\n"
            f"\U0001f4cd Lugar: {appointment.location_detail or appointment.get_location_display()}\n"
            f"\U0001f4b0 Total: ${appointment.total_usd} USD ({appointment.deposit_ves + appointment.balance_due_ves} Bs.)\n"
            f"\u2728 *Abono del 30% hoy*: ${appointment.deposit_usd} USD (*{appointment.deposit_ves} Bs.*)\n"
            f"\U0001f4b5 Restante 70% el dia de la cita: ${appointment.balance_due_usd} USD\n"
            f"Referencia: {payment.transaction_ref}\nBanco: {payment.sender_bank}\n"
            "Adjunto la captura del comprobante para confirmacion."
        )

    @staticmethod
    def confirmation(appointment):
        message = (
            f"Hola {appointment.client.name}! \U0001f389 Tu abono del 30% ({appointment.deposit_ves} Bs.) "
            f"ha sido verificado.\nTu sesion *{appointment.service.title}* esta *CONFIRMADA*:\n"
            f"\U0001f4c5 Fecha: {appointment.date:%d/%m/%Y}\n\u23f0 Hora: {appointment.time_slot}\n"
            f"\U0001f4cd Lugar: {appointment.location_detail or appointment.get_location_display()}\n"
            f"Saldo el dia de la cita: ${appointment.balance_due_usd} USD ({appointment.balance_due_ves} Bs.).\n"
            "Nos vemos pronto en Estudio Eusnolia! \U0001f4f8"
        )
        portal = client_portal_url()
        return f"{message}\n\nVer mi cuenta: {portal}" if portal else message

    @staticmethod
    def reminder(appointment):
        return (
            f"Hola {appointment.client.name}, te recordamos tu sesion de fotos manana "
            f"{appointment.date:%d/%m/%Y} a las {appointment.time_slot}. Recuerda llegar 10 minutos antes. "
            f"Saldo pendiente: ${appointment.balance_due_usd or appointment.balance_due} USD "
            f"({appointment.balance_due_ves if appointment.balance_due_ves is not None else 'por actualizar'} Bs.)."
        )

    @staticmethod
    def gallery_ready(client, gallery_url, pin=None):
        return (
            f"Hola {client}! Tus fotos ya estan listas en tu galeria privada. "
            f"Accede aqui: {gallery_url}. " + (f"Pin: {pin}." if pin else "Inicia sesion con tu cuenta para verlas.")
        )


def send_free_whatsapp_notification(phone, text, idempotency_key=None):
    digits = normalize_whatsapp_digits(phone)
    if not digits:
        raise ValueError("Numero WhatsApp internacional no valido.")
    link = WhatsAppMessageBuilder.link(digits, text)
    url = getattr(settings, "WHATSAPP_FREE_SERVICE_URL", "").rstrip("/")
    token = getattr(settings, "WHATSAPP_FREE_SERVICE_TOKEN", "")
    if not url or not token:
        return {"sent": False, "url": link, "mode": "link"}
    try:
        response = requests.post(
            f"{url}/send-message", headers={"Authorization": f"Bearer {token}"},
            json={"phone": digits, "text": text, "idempotencyKey": idempotency_key},
            timeout=(3, 20), allow_redirects=False,
        )
        response.raise_for_status()
        if response.status_code == 200 and response.json().get("sent") is True:
            return {"sent": True, "url": link, "mode": "service"}
    except (requests.RequestException, ValueError):
        logger.warning("Microservicio WhatsApp no disponible; usar enlace manual.")
    return {"sent": False, "url": link, "mode": "link"}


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
