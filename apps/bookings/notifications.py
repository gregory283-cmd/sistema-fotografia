import json
import logging
import mimetypes
import os
import re
import smtplib
from datetime import datetime, time, timedelta
from urllib.parse import quote, urlencode, urlsplit
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from django.conf import settings
from django.contrib.auth import get_user_model
from django.core.mail import EmailMultiAlternatives, get_connection, send_mail
from django.db import OperationalError, ProgrammingError, transaction
from django.db.models import Q
from django.template.loader import render_to_string
from django.urls import reverse
from django.utils import timezone


from .models import Appointment, NotificationDelivery, StudioNotificationSettings

logger = logging.getLogger(__name__)

EVENT_LABELS = {
    "studio_booking_received": "Nueva reserva recibida",
    "booking_received": "Recibimos tu comprobante de pago",
    "booking_confirmed": "Tu sesión está confirmada",
    "payment_approved": "Tu abono fue aprobado",
    "payment_rejected": "Necesitamos revisar nuevamente tu comprobante",
    "appointment_status_changed": "Actualizamos el estado de tu sesión",
    "booking_cancelled": "Tu sesión fue cancelada",
    "gallery_ready": "Tu galería está lista",
    "deposit_due": "Recuerda registrar el abono de tu sesión",
    "reminder_7d": "Tu sesión es en 7 días",
    "reminder_48h": "Tu sesión es en 48 horas",
    "reminder_24h": "Tu sesión es mañana",
    "reminder_same_day": "Tu sesión es hoy",
    "gallery_expiring": "Tu galería está por vencer",
}
APPOINTMENT_REMINDER_TYPES = ["reminder_7d", "reminder_48h", "reminder_24h", "reminder_same_day"]
REMINDER_DETAILS = {
    "reminder_7d": "Es un buen momento para elegir el vestuario y compartir tus referencias con el estudio.",
    "reminder_48h": "Revisa la ubicación y el tiempo de traslado. Si tienes alguna duda, escríbenos.",
    "reminder_24h": "Deja listos tus cambios de ropa y accesorios. ¡Nos vemos mañana!",
    "reminder_same_day": "¡Hoy nos vemos! Te esperamos unos minutos antes para empezar con calma.",
}


class PermanentDeliveryError(Exception):
    pass


def get_studio_notification_settings():
    try:
        return StudioNotificationSettings.objects.filter(pk=1).first()
    except (ProgrammingError, OperationalError):
        return None


def effective_whatsapp_delivery_mode():
    record = get_studio_notification_settings()
    if record and record.whatsapp_delivery_mode:
        return record.whatsapp_delivery_mode
    return getattr(settings, "WHATSAPP_DELIVERY_MODE", "link")


def resolve_registered_admin_contacts(preferred_user=None):
    from apps.accounts.models import Client
    from apps.accounts.services.whatsapp_service import normalize_whatsapp_phone

    email = ""
    whatsapp = ""
    if preferred_user is not None and getattr(preferred_user, "is_authenticated", False):
        candidate_email = (getattr(preferred_user, "email", "") or "").strip()
        if "@" in candidate_email:
            email = candidate_email
        linked_client = Client.objects.filter(user=preferred_user).only("telefono_whatsapp", "phone", "email").first()
        if linked_client:
            if not email and "@" in (linked_client.email or ""):
                email = linked_client.email.strip()
            whatsapp = normalize_whatsapp_phone(linked_client.telefono_whatsapp or linked_client.phone)

    if not email:
        user_model = get_user_model()
        admin_email = (
            user_model.objects.filter(is_active=True, is_staff=True)
            .exclude(email="")
            .filter(Q(is_superuser=True) | Q(staff_account__role="admin"))
            .order_by("-is_superuser", "pk")
            .values_list("email", flat=True)
            .first()
        )
        if admin_email and "@" in admin_email:
            email = admin_email.strip()

    if not email:
        client_admin_email = (
            Client.objects.filter(role=Client.Role.ADMIN)
            .exclude(email="")
            .order_by("created_at")
            .values_list("email", flat=True)
            .first()
        )
        if client_admin_email and "@" in client_admin_email:
            email = client_admin_email.strip()

    if not email:
        smtp_user = (getattr(settings, "EMAIL_HOST_USER", "") or "").strip()
        if "@" in smtp_user:
            email = smtp_user

    if not whatsapp:
        admin_clients = Client.objects.filter(
            Q(role=Client.Role.ADMIN) | Q(user__is_superuser=True) | Q(user__staff_account__role="admin")
        ).order_by("created_at")
        for admin_client in admin_clients:
            candidate_wa = normalize_whatsapp_phone(admin_client.telefono_whatsapp or admin_client.phone)
            if candidate_wa:
                whatsapp = candidate_wa
                break

    if not whatsapp:
        whatsapp = normalize_whatsapp_phone(getattr(settings, "WA_PHONE", ""))

    return {"email": email, "whatsapp": whatsapp}


def get_studio_alert_destinations(preferred_user=None):
    from apps.accounts.services.whatsapp_service import normalize_whatsapp_phone

    record = get_studio_notification_settings()
    env_email = (getattr(settings, "BOOKING_ALERT_EMAIL", "") or "").strip()
    env_whatsapp = normalize_whatsapp_phone(getattr(settings, "BOOKING_ALERT_WHATSAPP", ""))
    registered = resolve_registered_admin_contacts(preferred_user=preferred_user)
    auto_fallback = bool(getattr(settings, "STUDIO_ALERT_FALLBACK_ADMIN_USER", False))

    fallback_email = env_email or (registered["email"] if auto_fallback else "")
    fallback_whatsapp = env_whatsapp or (registered["whatsapp"] if auto_fallback else "")

    if record:
        configured_email = record.booking_alert_email.strip()
        configured_whatsapp = normalize_whatsapp_phone(record.booking_alert_whatsapp)
        resolved_email = configured_email or fallback_email
        resolved_whatsapp = configured_whatsapp or fallback_whatsapp
        email_source = "panel" if configured_email else ("env" if env_email else ("account" if resolved_email else "none"))
        whatsapp_source = "panel" if configured_whatsapp else ("env" if env_whatsapp else ("account" if resolved_whatsapp else "none"))
        return {
            "email": resolved_email if record.email_alerts_enabled else "",
            "whatsapp": resolved_whatsapp if record.whatsapp_alerts_enabled else "",
            "configured_email": configured_email,
            "configured_whatsapp": configured_whatsapp,
            "resolved_email": resolved_email,
            "resolved_whatsapp": resolved_whatsapp,
            "suggested_email": registered["email"] or env_email,
            "suggested_whatsapp": registered["whatsapp"] or env_whatsapp,
            "email_enabled": record.email_alerts_enabled,
            "whatsapp_enabled": record.whatsapp_alerts_enabled,
            "email_source": email_source,
            "whatsapp_source": whatsapp_source,
            "whatsapp_delivery_mode": record.whatsapp_delivery_mode,
            "effective_whatsapp_mode": record.whatsapp_delivery_mode or getattr(settings, "WHATSAPP_DELIVERY_MODE", "link"),
            "notify_on_public_booking": record.notify_on_public_booking,
            "notify_on_admin_booking": record.notify_on_admin_booking,
            "has_saved_settings": True,
            "updated_at": record.updated_at.isoformat() if record.updated_at else None,
        }

    email_source = "env" if env_email else ("account" if fallback_email else "none")
    whatsapp_source = "env" if env_whatsapp else ("account" if fallback_whatsapp else "none")
    return {
        "email": fallback_email,
        "whatsapp": fallback_whatsapp,
        "configured_email": "",
        "configured_whatsapp": "",
        "resolved_email": fallback_email,
        "resolved_whatsapp": fallback_whatsapp,
        "suggested_email": registered["email"] or env_email,
        "suggested_whatsapp": registered["whatsapp"] or env_whatsapp,
        "email_enabled": True,
        "whatsapp_enabled": True,
        "email_source": email_source,
        "whatsapp_source": whatsapp_source,
        "whatsapp_delivery_mode": "",
        "effective_whatsapp_mode": getattr(settings, "WHATSAPP_DELIVERY_MODE", "link"),
        "notify_on_public_booking": True,
        "notify_on_admin_booking": False,
        "has_saved_settings": False,
        "updated_at": None,
    }


def get_notification_channels_health():
    email_backend = getattr(settings, "EMAIL_BACKEND", "")
    if email_backend == "anymail.backends.resend.EmailBackend":
        email_ready = bool(getattr(settings, "ANYMAIL", {}).get("RESEND_API_KEY"))
        email_provider = "Resend HTTPS"
    elif email_backend == "anymail.backends.brevo.EmailBackend":
        email_ready = bool(getattr(settings, "ANYMAIL", {}).get("BREVO_API_KEY"))
        email_provider = "Brevo HTTPS"
    elif email_backend.endswith(".console.EmailBackend"):
        email_ready = True
        email_provider = "Consola local (desarrollo)"
    elif email_backend.endswith(".locmem.EmailBackend"):
        email_ready = True
        email_provider = "Memoria local (pruebas)"
    elif email_backend.endswith(".smtp.EmailBackend"):
        email_ready = bool(getattr(settings, "EMAIL_HOST", ""))
        email_provider = f"SMTP ({settings.EMAIL_HOST})" if email_ready else "SMTP sin servidor configurado"
    else:
        email_ready = bool(email_backend)
        email_provider = email_backend or "Sin configurar"

    effective_wa_mode = effective_whatsapp_delivery_mode()
    cloud_configured = bool(
        getattr(settings, "WHATSAPP_ACCESS_TOKEN", "")
        and getattr(settings, "WHATSAPP_PHONE_NUMBER_ID", "")
        and getattr(settings, "WHATSAPP_TEMPLATE_NAME", "")
    )
    free_service_configured = bool(
        getattr(settings, "WHATSAPP_FREE_SERVICE_URL", "").strip()
        and getattr(settings, "WHATSAPP_FREE_SERVICE_TOKEN", "")
    )
    if effective_wa_mode == "cloud":
        wa_ready = cloud_configured
        wa_provider = "WhatsApp Cloud API (Meta)" if cloud_configured else "Cloud API seleccionada (faltan credenciales Meta)"
    elif effective_wa_mode == "cloud_confirmations":
        wa_ready = cloud_configured or free_service_configured
        wa_provider = "Cloud API (confirmaciones) + servicio/enlace"
    else:
        wa_ready = True
        wa_provider = "Microservicio WhatsApp automático" if free_service_configured else "Enlace directo wa.me (envío manual)"

    return {
        "email": {
            "ready": email_ready,
            "provider": email_provider,
            "fromEmail": getattr(settings, "DEFAULT_FROM_EMAIL", ""),
        },
        "whatsapp": {
            "ready": wa_ready,
            "automatic": (effective_wa_mode == "cloud" and cloud_configured) or (effective_wa_mode != "cloud" and free_service_configured),
            "provider": wa_provider,
            "mode": effective_wa_mode,
            "cloudConfigured": cloud_configured,
            "freeServiceConfigured": free_service_configured,
        },
        "syncEnabled": bool(getattr(settings, "NOTIFICATIONS_SYNC", True)),
    }


def _snapshot(appointment, event_type, extra):
    from apps.catalog.services import convert_ves_to_cop

    balance_ves = appointment.balance_due_ves
    return {
        "eventType": event_type,
        "clientName": appointment.client.name,
        "service": appointment.service.title,
        "date": appointment.date.isoformat(),
        "time": appointment.time_slot,
        "location": appointment.get_location_display(),
        "status": appointment.get_status_display(),
        "totalAmount": appointment.total_amount,
        "depositAmount": float(appointment.deposit_usd) if appointment.deposit_usd is not None else appointment.deposit_amount,
        "balanceDue": float(appointment.balance_due_usd) if appointment.balance_due_usd is not None else appointment.balance_due,
        "balanceDueVes": str(balance_ves) if balance_ves is not None else None,
        "balanceDueCop": str(convert_ves_to_cop(balance_ves)) if balance_ves is not None else None,
        "cashDueAtSession": appointment.cash_due_at_session,
        **extra,
    }


def enqueue_notification(appointment, event_type, idempotency_key, extra=None, scheduled_for=None):
    client = appointment.client
    payload = _snapshot(appointment, event_type, extra or {})
    recipients = (
        (
            NotificationDelivery.Channel.EMAIL,
            client.email,
            client.email_notifications_consented_at,
        ),
        (
            NotificationDelivery.Channel.WHATSAPP,
            client.telefono_whatsapp or client.phone,
            client.whatsapp_notifications_consented_at,
        ),
    )
    deliveries = []
    new_deliveries = []
    for channel, recipient, consent_at in recipients:
        if not consent_at or not recipient:
            continue
        delivery, created = NotificationDelivery.objects.get_or_create(
            idempotency_key=f"{idempotency_key}:{channel}",
            channel=channel,
            defaults={
                "appointment": appointment,
                "event_type": event_type,
                "recipient": recipient,
                "payload": payload,
                "consent_recorded_at": consent_at,
                "next_attempt_at": scheduled_for or timezone.now(),
            },
        )
        deliveries.append(delivery)
        if created:
            new_deliveries.append(delivery)
    _schedule_synchronous_delivery(new_deliveries)
    return deliveries


def enqueue_studio_booking_alert(appointment, payment):
    from apps.catalog.models import AddOn

    destinations = get_studio_alert_destinations()
    is_admin_booking = appointment.booking_source == Appointment.BookingSource.ADMIN
    if is_admin_booking and not destinations["notify_on_admin_booking"]:
        return []
    if not is_admin_booking and not destinations["notify_on_public_booking"]:
        return []

    alert_id = payment.pk if payment else f"request:{appointment.pk}"
    recipients = (
        (NotificationDelivery.Channel.EMAIL, destinations["email"]),
        (NotificationDelivery.Channel.WHATSAPP, destinations["whatsapp"]),
    )
    client_phone = appointment.client.telefono_whatsapp or appointment.client.phone
    addon_names = dict(AddOn.objects.filter(pk__in=appointment.addon_ids).values_list("pk", "name"))
    payload = _snapshot(appointment, "studio_booking_received", {
        "paymentId": str(payment.pk) if payment else None,
        "paymentReference": payment.transaction_ref if payment else "",
        "reportedAmount": str(payment.reported_amount) if payment else "",
        "clientEmail": appointment.client.email,
        "clientPhone": client_phone,
        "bookingSource": appointment.booking_source,
        "hours": appointment.selected_hours,
        "addons": [addon_names.get(addon_id, addon_id) for addon_id in appointment.addon_ids],
        "locationDetail": appointment.location_detail,
        "peopleCount": appointment.people_count,
        "wardrobeChanges": appointment.wardrobe_changes,
        "creativeNote": appointment.creative_note,
        "adminReviewUrl": _admin_review_url(appointment),
    })
    deliveries = []
    new_deliveries = []
    for channel, recipient in recipients:
        if not recipient:
            continue
        delivery, created = NotificationDelivery.objects.get_or_create(
            idempotency_key=f"studio-booking:{alert_id}:{channel}",
            channel=channel,
            defaults={
                "appointment": appointment,
                "event_type": "studio_booking_received",
                "recipient": recipient,
                "payload": payload,
                "next_attempt_at": timezone.now(),
            },
        )
        deliveries.append(delivery)
        if created:
            new_deliveries.append(delivery)
    _schedule_synchronous_delivery(new_deliveries)
    return deliveries


def _admin_review_url(appointment):
    base = (settings.PUBLIC_SITE_URL or os.getenv("RENDER_EXTERNAL_URL", "")).rstrip("/")
    parsed = urlsplit(base)
    if not parsed.netloc or parsed.username or parsed.password or parsed.query or parsed.fragment:
        return ""
    if parsed.scheme != "https" and not (settings.DEBUG and parsed.scheme == "http"):
        return ""
    return f"{base}{reverse('admin-agenda')}?{urlencode({'appointment': str(appointment.pk)})}"


def _schedule_synchronous_delivery(deliveries):
    if not settings.NOTIFICATIONS_SYNC:
        return
    now = timezone.now()
    delivery_ids = tuple(
        delivery.pk for delivery in deliveries
        if delivery.status == NotificationDelivery.Status.QUEUED and delivery.next_attempt_at <= now
    )
    if not delivery_ids:
        return

    def dispatch():
        try:
            process_due_notifications(limit=len(delivery_ids), delivery_ids=delivery_ids, reconcile=False)
        except Exception:
            logger.exception("Error al entregar notificaciones síncronas %s", delivery_ids)

    transaction.on_commit(dispatch)


def _contact_link(delivery):
    from apps.accounts.services.whatsapp_service import normalize_whatsapp_digits

    studio = delivery.event_type == "studio_booking_received"
    payload = delivery.payload
    studio_phone = get_studio_alert_destinations()["resolved_whatsapp"] or getattr(settings, "WA_PHONE", "")
    phone = payload.get("clientPhone") if studio else studio_phone
    digits = normalize_whatsapp_digits(phone)
    if not digits:
        return ""
    greeting = "Hola, te escribimos de Eusnolia Fotografía" if studio else "Hola, Eusnolia. Tengo una consulta"
    message = f"{greeting} sobre la sesión de {payload['service']} del {payload['date']} a las {payload['time']}."
    return f"https://wa.me/{digits}?text={quote(message)}"


def _message(delivery):
    payload = delivery.payload
    event_type = delivery.event_type
    label = EVENT_LABELS.get(event_type, "Hay una actualización sobre tu sesión")
    if event_type == "studio_booking_received":
        lines = [
            "Revisa el comprobante en la agenda." if payload.get("paymentId") else "Revisa la solicitud en la agenda. Pago en efectivo el día de la sesión.",
            "",
            f"Cliente: {payload['clientName']}",
            f"Correo: {payload.get('clientEmail', '')}",
            f"Teléfono: {payload.get('clientPhone', '')}",
            "",
            f"Servicio: {payload['service']}",
            f"Duración: {payload.get('hours', 1)} h",
            f"Fecha y hora: {payload['date']} a las {payload['time']}",
            f"Ubicación: {payload['location']}",
            f"Total: {payload['totalAmount']} USD",
        ]
        if payload.get("addons"):
            lines.append(f"Adicionales: {', '.join(payload['addons'])}")
        if payload.get("locationDetail"):
            lines.append(f"Detalle de ubicación: {payload['locationDetail']}")
        if payload.get("peopleCount") is not None:
            lines.append(f"Personas: {payload['peopleCount']}")
        if payload.get("wardrobeChanges") is not None:
            lines.append(f"Cambios de vestuario: {payload['wardrobeChanges']}")
        if payload.get("creativeNote"):
            lines.append(f"Notas del cliente: {payload['creativeNote']}")
        if payload.get("paymentId"):
            lines.extend([f"Abono declarado: {payload['reportedAmount']} VES", f"Referencia: {payload['paymentReference']}"])
        if payload.get("adminReviewUrl"):
            lines.extend(["", f"Revisar reserva y comprobante: {payload['adminReviewUrl']}"])
        return label, "\n".join(lines)
    detail = payload.get("detail", "")
    if event_type == "payment_rejected":
        detail = f"Motivo: {payload.get('reviewNote') or 'Contacta al estudio para coordinar.'}"
    elif event_type == "appointment_status_changed":
        detail = f"Nuevo estado: {payload.get('status', 'actualizado')}"
    elif event_type == "booking_received" and payload.get("cashDueAtSession"):
        label = "Recibimos tu solicitud de sesión"
        detail = "El estudio revisará el horario. Espera la confirmación antes de acudir. El pago será en efectivo el día de la sesión."
    elif event_type == "booking_received":
        detail = "Recibimos tu comprobante y está pendiente de revisión. Te avisaremos cuando sea revisado."
    elif event_type == "booking_confirmed":
        detail = (
            "Tu reserva está confirmada. El pago completo se realiza en efectivo el día de la sesión."
            if payload.get("cashDueAtSession")
            else "El estudio registró tu cita."
        )
    elif event_type == "payment_approved":
        detail = "El abono quedó registrado y tu sesión está confirmada."
    elif event_type == "gallery_ready":
        detail = "Tus fotos están listas. Inicia sesión en Mi cuenta para ver y descargar tu galería."
    elif event_type in REMINDER_DETAILS:
        detail = REMINDER_DETAILS[event_type]
    elif event_type == "deposit_due":
        detail = "Todavía no registramos el abono. Completa el pago antes de que venza la reserva del horario."
    elif event_type == "gallery_expiring":
        detail = f"Tu galería vence el {payload.get('galleryExpiresAt', '')}. Descarga tus fotografías antes de esa fecha."

    lines = [
        f"Hola {payload['clientName']},",
        "",
        label + ".",
        detail,
        "",
        f"Servicio: {payload['service']}",
        f"Fecha y hora: {payload['date']} a las {payload['time']}",
        f"Ubicación: {payload['location']}",
        f"Total pendiente: {payload['balanceDue']} USD" if payload.get("cashDueAtSession") else f"Saldo pendiente: {payload['balanceDue']} USD",
    ]
    if payload.get("cashDueAtSession") and payload.get("balanceDueVes") and payload.get("balanceDueCop"):
        lines.extend([
            f"Saldo en VES: {payload['balanceDueVes']} Bs.",
            f"Monto a llevar en efectivo: {payload['balanceDueCop']} COP",
        ])
    if event_type in {"gallery_ready", "gallery_expiring"} and payload.get("galleryUrl"):
        lines.extend(["", f"Accede a tu galería: {payload['galleryUrl']}"])
    return label, "\n".join(line for line in lines if line is not None)


def _retry_email_via_ssl_465(subject, body, recipient, html, attachments=()):
    if not getattr(settings, "EMAIL_BACKEND", "").endswith(".smtp.EmailBackend"):
        return 0
    if not getattr(settings, "EMAIL_HOST", "") or getattr(settings, "EMAIL_USE_SSL", False):
        return 0
    if int(getattr(settings, "EMAIL_PORT", 587)) != 587:
        return 0
    raw_pwd = getattr(settings, "EMAIL_HOST_PASSWORD", "") or ""
    compact_pwd = re.sub(r"\s+", "", raw_pwd)
    password = compact_pwd if "gmail.com" in settings.EMAIL_HOST.lower() and len(compact_pwd) == 16 else raw_pwd
    conn = get_connection(
        backend=settings.EMAIL_BACKEND,
        host=settings.EMAIL_HOST,
        port=465,
        username=settings.EMAIL_HOST_USER,
        password=password,
        use_tls=False,
        use_ssl=True,
        timeout=getattr(settings, "EMAIL_TIMEOUT", 10),
    )
    msg = EmailMultiAlternatives(subject, body, settings.DEFAULT_FROM_EMAIL, [recipient], connection=conn)
    if html:
        msg.attach_alternative(html, "text/html")
    for filename, content, mimetype in attachments:
        msg.attach(filename, content, mimetype)
    return msg.send(fail_silently=False)


def _format_smtp_error(error):
    raw_pwd = getattr(settings, "EMAIL_HOST_PASSWORD", "") or ""
    compact_len = len(re.sub(r"\s+", "", raw_pwd))
    is_gmail = "gmail.com" in (getattr(settings, "EMAIL_HOST", "") or "").lower()
    pwd_hint = ""
    if is_gmail and compact_len and compact_len != 16:
        pwd_hint = " Revisa EMAIL_HOST_PASSWORD en .env: para Gmail debe ser una sola Contraseña de aplicación de 16 letras."
    if isinstance(error, smtplib.SMTPAuthenticationError):
        return f"Gmail/SMTP rechazó el usuario o contraseña (código {error.smtp_code}).{pwd_hint}"
    if isinstance(error, (smtplib.SMTPServerDisconnected, TimeoutError, ConnectionError, OSError)):
        return (
            "El servidor cerró la conexión SMTP (puertos 587/465 bloqueados por la red o por Render gratuito, "
            f"o credenciales inválidas).{pwd_hint}"
        )
    return f"{str(error)[:260]}{pwd_hint}"


def _format_whatsapp_http_error(error):
    meta_detail = ""
    code = getattr(error, "code", None)
    try:
        body_bytes = error.read() if hasattr(error, "read") else b""
        if body_bytes:
            parsed = json.loads(body_bytes.decode("utf-8", errors="ignore"))
            err_obj = parsed.get("error", {}) if isinstance(parsed, dict) else {}
            meta_msg = err_obj.get("message", "")
            meta_code = err_obj.get("code")
            if meta_code == 132001:
                return (
                    f"La plantilla '{settings.WHATSAPP_TEMPLATE_NAME}' no existe o aún no está aprobada en Meta "
                    f"(idioma '{settings.WHATSAPP_TEMPLATE_LANGUAGE}'). Cambia el modo a 'Microservicio local o enlace manual' mientras Meta la aprueba."
                )
            if meta_code == 131030:
                return "El número destino no está en la lista de números de prueba autorizados en tu app de Meta Developers."
            if meta_msg:
                meta_detail = f" ({meta_msg[:140]})"
    except Exception:
        pass
    if code == 401:
        return (
            "Token de WhatsApp Cloud API vencido o inválido (HTTP 401). Los tokens temporales de Meta duran 24 h: "
            "genera uno nuevo en Meta Developers y actualiza WHATSAPP_ACCESS_TOKEN en .env, o elige 'Microservicio local o enlace manual'."
        )
    return f"{str(error)[:220]}{meta_detail}"


def _send_email(delivery):
    subject, body = _message(delivery)
    full_subject = f"{subject} · Eusnolia Fotografía"
    contact = _contact_link(delivery)
    html = render_to_string("booking_email.html", {
        "subject": subject, "body": body, "contact": contact,
        "studio": delivery.event_type == "studio_booking_received",
        "admin_review_url": delivery.payload.get("adminReviewUrl", ""),
    })
    if contact:
        body += f"\n\nWhatsApp: {contact}"
    attachments = []
    if delivery.event_type == "studio_booking_received" and delivery.payload.get("paymentId"):
        payment = delivery.appointment.payments.filter(pk=delivery.payload["paymentId"]).first()
        message = EmailMultiAlternatives(full_subject, body, settings.DEFAULT_FROM_EMAIL, [delivery.recipient])
        message.attach_alternative(html, "text/html")
        if payment and payment.evidence:
            try:
                with payment.evidence.open("rb") as evidence:
                    content = evidence.read(5 * 1024 * 1024 + 1)
                if len(content) <= 5 * 1024 * 1024:
                    filename = os.path.basename(payment.evidence.name)
                    mimetype = mimetypes.guess_type(filename)[0] or "application/octet-stream"
                    attachments.append((filename, content, mimetype))
                    message.attach(filename, content, mimetype)
                else:
                    logger.warning("Comprobante %s supera 5 MB; se envía alerta sin adjunto.", payment.pk)
            except OSError:
                logger.warning("No se pudo adjuntar el comprobante %s en la alerta al estudio.", payment.pk, exc_info=True)
        try:
            sent = message.send(fail_silently=False)
        except (smtplib.SMTPServerDisconnected, TimeoutError, OSError):
            sent = _retry_email_via_ssl_465(full_subject, body, delivery.recipient, html, attachments)
            if not sent:
                raise
    else:
        try:
            sent = send_mail(
                full_subject, body, settings.DEFAULT_FROM_EMAIL,
                [delivery.recipient], html_message=html, fail_silently=False,
            )
        except (smtplib.SMTPServerDisconnected, TimeoutError, OSError):
            sent = _retry_email_via_ssl_465(full_subject, body, delivery.recipient, html)
            if not sent:
                raise
    if not sent:
        raise RuntimeError("El servidor de correo no aceptó el mensaje.")


def build_whatsapp_text_for_delivery(delivery):
    from apps.accounts.services.whatsapp_service import WhatsAppMessageBuilder, client_portal_url

    appointment = delivery.appointment
    if delivery.event_type == "payment_approved":
        text = WhatsAppMessageBuilder.confirmation(appointment)
    elif delivery.event_type == "reminder_24h":
        text = WhatsAppMessageBuilder.reminder(appointment)
    elif delivery.event_type == "gallery_ready":
        text = WhatsAppMessageBuilder.gallery_ready(
            delivery.payload["clientName"], delivery.payload.get("galleryUrl", ""), delivery.payload.get("pin"),
        )
    else:
        title, body = _message(delivery)
        text = f"*{title} · Eusnolia Fotografía*\n{body}" if delivery.event_type == "studio_booking_received" else f"{title}\n{body}"
    portal = client_portal_url()
    if delivery.event_type != "studio_booking_received" and portal and portal not in text:
        text += f"\n\nVer mi cuenta: {portal}"
    return text


def build_whatsapp_fallback_url(delivery):
    from apps.accounts.services.whatsapp_service import WhatsAppMessageBuilder

    try:
        return WhatsAppMessageBuilder.link(delivery.recipient, build_whatsapp_text_for_delivery(delivery))
    except ValueError:
        return ""


def _store_whatsapp_fallback_url(delivery):
    fallback_url = build_whatsapp_fallback_url(delivery)
    if fallback_url and delivery.payload.get("whatsappUrl") != fallback_url:
        delivery.payload["whatsappUrl"] = fallback_url
        delivery.save(update_fields=["payload"])
    return fallback_url


def _send_whatsapp(delivery):
    from apps.accounts.services.whatsapp_service import (
        client_portal_url,
        normalize_whatsapp_digits,
        send_free_whatsapp_notification,
    )

    mode = effective_whatsapp_delivery_mode()
    cloud_enabled = mode == "cloud" or (mode == "cloud_confirmations" and delivery.event_type == "payment_approved")
    if not cloud_enabled:
        text = build_whatsapp_text_for_delivery(delivery)
        result = send_free_whatsapp_notification(delivery.recipient, text, delivery.idempotency_key)
        if not result["sent"]:
            delivery.payload["whatsappUrl"] = result["url"]
            delivery.save(update_fields=["payload"])
            raise PermanentDeliveryError("Enlace WhatsApp listo; requiere envio manual.")
        return
    token = settings.WHATSAPP_ACCESS_TOKEN
    phone_number_id = settings.WHATSAPP_PHONE_NUMBER_ID
    confirmation = delivery.event_type == "payment_approved"
    template_name = settings.WHATSAPP_CONFIRMATION_TEMPLATE_NAME if confirmation else settings.WHATSAPP_TEMPLATE_NAME
    if not token or not phone_number_id or not template_name:
        _store_whatsapp_fallback_url(delivery)
        raise PermanentDeliveryError("WhatsApp Cloud API no está configurado.")

    recipient = normalize_whatsapp_digits(delivery.recipient)
    if not recipient:
        raise PermanentDeliveryError("El número de WhatsApp no es válido.")

    payload = delivery.payload
    title, _body = _message(delivery)
    recipient_name = payload["clientName"]
    if delivery.event_type == "studio_booking_received":
        recipient_name = "Equipo Eusnolia"
        action = "Revisar comprobante" if payload.get("paymentId") else "Revisar nueva reserva"
        if not payload.get("paymentId") and payload.get("cashDueAtSession"):
            action = "Revisar solicitud en efectivo"
        title = f"{action}: {payload['clientName']} · {payload.get('clientPhone', '')}"
    elif delivery.event_type in REMINDER_DETAILS:
        title = f"{title}. {REMINDER_DETAILS[delivery.event_type]}"
    last_parameter = (
        (payload.get("galleryUrl") or "Inicia sesión en Mi cuenta para ver tu galería")
        if delivery.event_type in {"gallery_ready", "gallery_expiring"}
        else f"{payload['date']} a las {payload['time']} · {payload['location']}"
    )
    if delivery.event_type == "studio_booking_received" and payload.get("adminReviewUrl"):
        last_parameter += f" · Revisar: {payload['adminReviewUrl']}"

    portal = client_portal_url() if delivery.event_type != "studio_booking_received" else ""
    if portal and portal not in last_parameter:
        last_parameter = f"Mi cuenta: {portal} · {last_parameter}"
    service_parameter = payload["service"]
    if delivery.event_type == "studio_booking_received":
        service_parameter += f" · {payload.get('hours', 1)} h"
        if payload.get("addons"):
            service_parameter += f" · {', '.join(payload['addons'])}"
    parameters = [
        recipient_name,
        title,
        service_parameter,
        last_parameter,
    ]
    if confirmation:
        parameters = [
            recipient_name,
            delivery.appointment.date.strftime("%d/%m/%Y"),
            datetime.strptime(payload["time"], "%H:%M").strftime("%I:%M %p"),
        ]
    components = [{
        "type": "body",
        "parameters": [{"type": "text", "text": str(value)[:1024]} for value in parameters],
    }]
    button_index = "" if confirmation else getattr(settings, "WHATSAPP_TEMPLATE_URL_BUTTON_INDEX", "")
    button_target = payload.get("adminReviewUrl") if delivery.event_type == "studio_booking_received" else portal
    if button_target and button_index:
        if not re.fullmatch(r"[0-9]", str(button_index)):
            _store_whatsapp_fallback_url(delivery)
            raise PermanentDeliveryError("Índice de botón WhatsApp inválido.")
        target_parts = urlsplit(button_target)
        button_path = target_parts.path.lstrip("/")
        if target_parts.query:
            button_path += f"?{target_parts.query}"
        components.append({
            "type": "button", "sub_type": "url", "index": str(button_index),
            "parameters": [{"type": "text", "text": button_path}],
        })
    message = {
        "messaging_product": "whatsapp",
        "to": recipient,
        "type": "template",
        "template": {
            "name": template_name,
            "language": {"code": settings.WHATSAPP_CONFIRMATION_TEMPLATE_LANGUAGE if confirmation else settings.WHATSAPP_TEMPLATE_LANGUAGE},
            "components": components,
        },
    }
    url = f"https://graph.facebook.com/{settings.WHATSAPP_API_VERSION}/{phone_number_id}/messages"
    request = Request(
        url,
        data=json.dumps(message).encode(),
        headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urlopen(request, timeout=settings.EMAIL_TIMEOUT) as response:
            if response.status >= 300:
                _store_whatsapp_fallback_url(delivery)
                raise RuntimeError(f"WhatsApp Cloud API respondió HTTP {response.status}.")
    except HTTPError as error:
        _store_whatsapp_fallback_url(delivery)
        friendly = _format_whatsapp_http_error(error)
        if 400 <= error.code < 500 and error.code != 429:
            raise PermanentDeliveryError(f"WhatsApp Cloud API rechazó el mensaje (HTTP {error.code}): {friendly}") from error
        raise RuntimeError(f"WhatsApp Cloud API respondió HTTP {error.code}: {friendly}") from error
    except URLError as error:
        _store_whatsapp_fallback_url(delivery)
        raise RuntimeError("No se pudo conectar con WhatsApp Cloud API.") from error


def _deliver(delivery):
    if delivery.channel == NotificationDelivery.Channel.EMAIL:
        _send_email(delivery)
    elif delivery.channel == NotificationDelivery.Channel.WHATSAPP:
        _send_whatsapp(delivery)
    else:
        raise PermanentDeliveryError("Canal de notificación desconocido.")


def _claim_due_delivery(delivery_ids=None):
    now = timezone.now()
    with transaction.atomic():
        deliveries = NotificationDelivery.objects.select_for_update(skip_locked=True).filter(
            status__in=[NotificationDelivery.Status.QUEUED, NotificationDelivery.Status.SENDING],
            next_attempt_at__lte=now,
        )
        if delivery_ids is not None:
            deliveries = deliveries.filter(pk__in=delivery_ids)
        delivery = deliveries.order_by("created_at").first()
        if not delivery:
            return None
        delivery.status = NotificationDelivery.Status.SENDING
        delivery.attempt_count += 1
        delivery.next_attempt_at = now + timedelta(seconds=settings.NOTIFICATION_LEASE_SECONDS)
        delivery.save(update_fields=["status", "attempt_count", "next_attempt_at"])
        return delivery


def process_due_notifications(limit=100, delivery_ids=None, reconcile=True):
    if reconcile:
        reconcile_scheduled_notifications()
    processed = 0
    max_attempts = settings.NOTIFICATION_MAX_ATTEMPTS
    while processed < limit:
        delivery = _claim_due_delivery(delivery_ids)
        if not delivery:
            break
        if not _delivery_is_current(delivery):
            NotificationDelivery.objects.filter(pk=delivery.pk).update(
                status=NotificationDelivery.Status.CANCELLED,
                last_error="El evento cambió o ya no existe consentimiento vigente.",
            )
            processed += 1
            continue
        try:
            _deliver(delivery)
        except Exception as error:
            permanent = isinstance(error, PermanentDeliveryError)
            failed = permanent or delivery.attempt_count >= max_attempts
            retry_delay = min(2 ** max(delivery.attempt_count - 1, 0), 60)
            NotificationDelivery.objects.filter(pk=delivery.pk).update(
                status=NotificationDelivery.Status.FAILED if failed else NotificationDelivery.Status.QUEUED,
                next_attempt_at=timezone.now() + timedelta(minutes=retry_delay),
                last_error=str(error)[:1000],
            )
            logger.warning("Notificación %s falló: %s", delivery.pk, error)
        else:
            NotificationDelivery.objects.filter(pk=delivery.pk).update(
                status=NotificationDelivery.Status.SENT,
                sent_at=timezone.now(),
                last_error="",
            )
        processed += 1
    return processed


def retry_failed_notifications():
    return NotificationDelivery.objects.filter(status=NotificationDelivery.Status.FAILED).update(
        status=NotificationDelivery.Status.QUEUED,
        attempt_count=0,
        next_attempt_at=timezone.now(),
        last_error="",
    )


def retry_single_notification(delivery_id):
    delivery = NotificationDelivery.objects.filter(pk=delivery_id).first()
    if not delivery:
        return None
    NotificationDelivery.objects.filter(pk=delivery.pk).update(
        status=NotificationDelivery.Status.QUEUED,
        attempt_count=0,
        next_attempt_at=timezone.now(),
        last_error="",
    )
    process_due_notifications(limit=1, delivery_ids=(delivery.pk,), reconcile=False)
    delivery.refresh_from_db()
    return delivery


def send_studio_test_notification(channel="both", email_override="", whatsapp_override="", preferred_user=None):
    from apps.accounts.services.whatsapp_service import (
        WhatsAppMessageBuilder,
        normalize_whatsapp_digits,
        normalize_whatsapp_phone,
        send_free_whatsapp_notification,
    )

    destinations = get_studio_alert_destinations(preferred_user=preferred_user)
    target_email = (email_override or "").strip() or destinations["resolved_email"] or destinations["suggested_email"]
    raw_whatsapp = (whatsapp_override or "").strip() or destinations["resolved_whatsapp"] or destinations["suggested_whatsapp"]
    target_whatsapp = normalize_whatsapp_phone(raw_whatsapp)
    now_label = timezone.localtime().strftime("%d/%m/%Y %I:%M %p")
    results = {}

    if channel in {"both", "email"}:
        if not target_email:
            results["email"] = {"ok": False, "recipient": "", "detail": "No hay un correo de destino configurado."}
        else:
            subject = "Prueba de alerta de nueva reserva"
            body = "\n".join([
                "Esta es una prueba de notificaciones del panel administrativo de Eusnolia Fotografía.",
                "",
                f"Fecha de prueba: {now_label}",
                f"Correo registrado: {target_email}",
                f"WhatsApp registrado: {target_whatsapp or 'No configurado'}",
                "",
                "Cuando un cliente registre una nueva reserva o envíe su comprobante, recibirás la alerta completa por este canal.",
            ])
            html = render_to_string("booking_email.html", {
                "subject": subject,
                "body": body,
                "contact": "",
                "studio": True,
                "admin_review_url": "",
            })
            full_subject = f"{subject} · Eusnolia Fotografía"
            try:
                try:
                    sent = send_mail(
                        full_subject,
                        body,
                        settings.DEFAULT_FROM_EMAIL,
                        [target_email],
                        html_message=html,
                        fail_silently=False,
                    )
                except (smtplib.SMTPServerDisconnected, TimeoutError, OSError):
                    sent = _retry_email_via_ssl_465(full_subject, body, target_email, html)
                    if not sent:
                        raise
                if not sent:
                    raise RuntimeError("El servidor de correo no aceptó el mensaje.")
                results["email"] = {
                    "ok": True,
                    "recipient": target_email,
                    "detail": f"Correo de prueba enviado a {target_email}.",
                }
            except Exception as error:
                logger.warning("Fallo en correo de prueba al estudio: %s", error)
                results["email"] = {
                    "ok": False,
                    "recipient": target_email,
                    "detail": _format_smtp_error(error),
                }

    if channel in {"both", "whatsapp"}:
        if not target_whatsapp:
            results["whatsapp"] = {
                "ok": False,
                "recipient": "",
                "mode": effective_whatsapp_delivery_mode(),
                "detail": "No hay un número de WhatsApp válido configurado.",
                "whatsappUrl": "",
            }
        else:
            test_text = (
                "*Prueba de alerta de nueva reserva · Eusnolia Fotografía*\n"
                f"Fecha: {now_label}\n"
                f"Destino: {target_whatsapp}\n"
                "Las notificaciones de nuevas reservas llegarán a este número de WhatsApp."
            )
            whatsapp_url = ""
            try:
                whatsapp_url = WhatsAppMessageBuilder.link(target_whatsapp, test_text)
            except ValueError:
                whatsapp_url = ""
            mode = effective_whatsapp_delivery_mode()
            if mode == "cloud":
                token = settings.WHATSAPP_ACCESS_TOKEN
                phone_number_id = settings.WHATSAPP_PHONE_NUMBER_ID
                template_name = settings.WHATSAPP_TEMPLATE_NAME
                digits = normalize_whatsapp_digits(target_whatsapp)
                if not token or not phone_number_id or not template_name or not digits:
                    results["whatsapp"] = {
                        "ok": False,
                        "recipient": target_whatsapp,
                        "mode": "cloud",
                        "detail": "Faltan credenciales o plantilla de WhatsApp Cloud API. Puedes verificar con el enlace directo.",
                        "whatsappUrl": whatsapp_url,
                    }
                else:
                    message = {
                        "messaging_product": "whatsapp",
                        "to": digits,
                        "type": "template",
                        "template": {
                            "name": template_name,
                            "language": {"code": settings.WHATSAPP_TEMPLATE_LANGUAGE},
                            "components": [{
                                "type": "body",
                                "parameters": [
                                    {"type": "text", "text": "Equipo Eusnolia"},
                                    {"type": "text", "text": "Prueba de alerta de nueva reserva"},
                                    {"type": "text", "text": "Sesión de prueba · 1 h"},
                                    {"type": "text", "text": f"Verificación del panel · {now_label}"},
                                ],
                            }],
                        },
                    }
                    api_url = f"https://graph.facebook.com/{settings.WHATSAPP_API_VERSION}/{phone_number_id}/messages"
                    req = Request(
                        api_url,
                        data=json.dumps(message).encode(),
                        headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"},
                        method="POST",
                    )
                    try:
                        with urlopen(req, timeout=settings.EMAIL_TIMEOUT) as resp:
                            if resp.status >= 300:
                                raise RuntimeError(f"WhatsApp Cloud API respondió HTTP {resp.status}.")
                        results["whatsapp"] = {
                            "ok": True,
                            "recipient": target_whatsapp,
                            "mode": "cloud",
                            "detail": f"Mensaje de prueba enviado por WhatsApp Cloud API a {target_whatsapp}.",
                            "whatsappUrl": whatsapp_url,
                        }
                    except HTTPError as error:
                        logger.warning("Fallo HTTP en WhatsApp Cloud API de prueba: %s", error)
                        results["whatsapp"] = {
                            "ok": False,
                            "recipient": target_whatsapp,
                            "mode": "cloud",
                            "detail": _format_whatsapp_http_error(error),
                            "whatsappUrl": whatsapp_url,
                        }
                    except Exception as error:
                        logger.warning("Fallo en WhatsApp Cloud API de prueba: %s", error)
                        results["whatsapp"] = {
                            "ok": False,
                            "recipient": target_whatsapp,
                            "mode": "cloud",
                            "detail": f"{str(error)[:240]} (enlace directo disponible).",
                            "whatsappUrl": whatsapp_url,
                        }
            else:
                try:
                    free_result = send_free_whatsapp_notification(
                        target_whatsapp,
                        test_text,
                        idempotency_key=f"studio-test:{timezone.now().timestamp()}",
                    )
                    if free_result.get("sent"):
                        results["whatsapp"] = {
                            "ok": True,
                            "recipient": target_whatsapp,
                            "mode": "service",
                            "detail": f"Mensaje enviado automáticamente por el microservicio a {target_whatsapp}.",
                            "whatsappUrl": free_result.get("url", whatsapp_url),
                        }
                    else:
                        results["whatsapp"] = {
                            "ok": True,
                            "manual": True,
                            "recipient": target_whatsapp,
                            "mode": "link",
                            "detail": "Enlace directo de WhatsApp preparado para verificar el número registrado.",
                            "whatsappUrl": free_result.get("url", whatsapp_url),
                        }
                except Exception as error:
                    results["whatsapp"] = {
                        "ok": False,
                        "recipient": target_whatsapp,
                        "mode": mode,
                        "detail": str(error)[:240],
                        "whatsappUrl": whatsapp_url,
                    }

    return results


def _session_start(appointment):
    local_start = datetime.combine(appointment.date, time.fromisoformat(appointment.time_slot))
    return timezone.make_aware(local_start, timezone.get_current_timezone())


def _cancel_pending_reminders(appointment, event_types, reason):
    return NotificationDelivery.objects.filter(
        appointment=appointment,
        event_type__in=event_types,
        status=NotificationDelivery.Status.QUEUED,
    ).update(status=NotificationDelivery.Status.CANCELLED, last_error=reason)


def schedule_appointment_reminders(appointment):
    now = timezone.now()
    session_start = _session_start(appointment)
    current_date = appointment.date.isoformat()
    current_time = appointment.time_slot
    queued = NotificationDelivery.objects.filter(
        appointment=appointment,
        event_type__in=APPOINTMENT_REMINDER_TYPES,
        status=NotificationDelivery.Status.QUEUED,
    )
    if appointment.status != Appointment.Status.CONFIRMED or session_start <= now:
        queued.update(status=NotificationDelivery.Status.CANCELLED, last_error="La sesión ya no admite recordatorios.")
        return

    for delivery in queued:
        if delivery.payload.get("date") != current_date or delivery.payload.get("time") != current_time:
            delivery.status = NotificationDelivery.Status.CANCELLED
            delivery.last_error = "La fecha u hora de la sesión cambió."
            delivery.save(update_fields=["status", "last_error"])

    for event_type, offset in [
        ("reminder_7d", timedelta(days=7)),
        ("reminder_48h", timedelta(hours=48)),
        ("reminder_24h", timedelta(hours=24)),
    ]:
        scheduled_for = session_start - offset
        if scheduled_for > now:
            enqueue_notification(
                appointment,
                event_type,
                f"appointment-reminder:{appointment.pk}:{current_date}:{current_time}:{event_type}",
                scheduled_for=scheduled_for,
            )

    same_day = timezone.make_aware(
        datetime.combine(appointment.date, time(8, 0)),
        timezone.get_current_timezone(),
    )
    early_notice = max(same_day.replace(hour=0), session_start - timedelta(hours=1))
    scheduled_for = max(min(same_day, early_notice), now)
    if scheduled_for < session_start:
        enqueue_notification(
            appointment,
            "reminder_same_day",
            f"appointment-reminder:{appointment.pk}:{current_date}:{current_time}:reminder_same_day",
            scheduled_for=scheduled_for,
        )


def schedule_deposit_reminder(appointment):
    now = timezone.now()
    queued = NotificationDelivery.objects.filter(
        appointment=appointment,
        event_type="deposit_due",
        status=NotificationDelivery.Status.QUEUED,
    )
    if (
        appointment.status != Appointment.Status.PENDING
        or not appointment.expires_at
        or appointment.expires_at <= now
        or appointment.payments.filter(status__in=["review", "succeeded"]).exists()
    ):
        queued.update(status=NotificationDelivery.Status.CANCELLED, last_error="El abono ya se registró o la reserva cerró.")
        return

    expiry_key = appointment.expires_at.isoformat()
    for delivery in queued:
        if delivery.payload.get("expiresAt") != expiry_key:
            delivery.status = NotificationDelivery.Status.CANCELLED
            delivery.last_error = "Cambió el vencimiento de la reserva."
            delivery.save(update_fields=["status", "last_error"])

    enqueue_notification(
        appointment,
        "deposit_due",
        f"deposit-due:{appointment.pk}:{expiry_key}",
        extra={"expiresAt": expiry_key},
        scheduled_for=max(appointment.expires_at - timedelta(minutes=10), now),
    )


def schedule_gallery_expiration(gallery):
    from apps.galleries.models import Gallery

    if not gallery.appointment_id:
        return
    now = timezone.now()
    deliveries = NotificationDelivery.objects.filter(
        appointment=gallery.appointment,
        event_type="gallery_expiring",
        status=NotificationDelivery.Status.QUEUED,
    )
    gallery_id = str(gallery.pk)
    for delivery in deliveries:
        if (
            delivery.payload.get("galleryId") == gallery_id
            and gallery.expires_at
            and delivery.payload.get("galleryExpiresAt") == gallery.expires_at.isoformat()
        ):
            continue
        if delivery.payload.get("galleryId") == gallery_id:
            delivery.status = NotificationDelivery.Status.CANCELLED
            delivery.last_error = "Cambió el vencimiento de la galería."
            delivery.save(update_fields=["status", "last_error"])

    if gallery.status != Gallery.Status.ACTIVE or not gallery.expires_at or gallery.expires_at <= now:
        return
    expires_key = gallery.expires_at.isoformat()
    gallery_url = f"{settings.PUBLIC_SITE_URL}/mi-cuenta/" if settings.PUBLIC_SITE_URL else ""
    enqueue_notification(
        gallery.appointment,
        "gallery_expiring",
        f"gallery-expiring:{gallery_id}:{expires_key}",
        extra={"galleryId": gallery_id, "galleryExpiresAt": expires_key, "galleryUrl": gallery_url},
        scheduled_for=max(gallery.expires_at - timedelta(hours=24), now),
    )


def cancel_pending_reminders(appointment, reason="La sesión cambió."):
    return _cancel_pending_reminders(
        appointment,
        [*APPOINTMENT_REMINDER_TYPES, "deposit_due"],
        reason,
    )


def reconcile_scheduled_notifications(client_id=None):
    now = timezone.now()
    today = timezone.localdate()
    appointment_filter = Q(status=Appointment.Status.CONFIRMED, date__gte=today) | Q(
        notification_deliveries__event_type__in=APPOINTMENT_REMINDER_TYPES,
        notification_deliveries__status=NotificationDelivery.Status.QUEUED,
    )
    deposit_filter = Q(status=Appointment.Status.PENDING, expires_at__gt=now) | Q(
        notification_deliveries__event_type="deposit_due",
        notification_deliveries__status=NotificationDelivery.Status.QUEUED,
    )
    appointments = Appointment.objects.select_related("client", "service")
    if client_id:
        appointments = appointments.filter(client_id=client_id)
    for appointment in appointments.filter(appointment_filter).distinct():
        schedule_appointment_reminders(appointment)
    for appointment in appointments.filter(deposit_filter).distinct():
        schedule_deposit_reminder(appointment)

    from apps.galleries.models import Gallery

    galleries = Gallery.objects.select_related("client", "appointment__client", "appointment__service").filter(
        Q(status=Gallery.Status.ACTIVE, expires_at__gt=now)
        | Q(
            appointment__notification_deliveries__event_type="gallery_expiring",
            appointment__notification_deliveries__status=NotificationDelivery.Status.QUEUED,
        )
    )
    if client_id:
        galleries = galleries.filter(Q(client_id=client_id) | Q(appointment__client_id=client_id))
    for gallery in galleries.distinct():
        schedule_gallery_expiration(gallery)


def _delivery_is_current(delivery):
    appointment = Appointment.objects.select_related("client").filter(pk=delivery.appointment_id).first()
    if not appointment:
        return False
    if delivery.event_type == "studio_booking_received":
        if not delivery.payload.get("paymentId"):
            return appointment.status not in {
                Appointment.Status.CANCELLED,
                Appointment.Status.RELEASED,
                Appointment.Status.REJECTED,
                Appointment.Status.EXPIRED,
            }
        return appointment.payments.filter(pk=delivery.payload.get("paymentId")).exists()
    consent_at = (
        appointment.client.email_notifications_consented_at
        if delivery.channel == NotificationDelivery.Channel.EMAIL
        else appointment.client.whatsapp_notifications_consented_at
    )
    if not consent_at:
        return False

    if delivery.event_type in APPOINTMENT_REMINDER_TYPES:
        return (
            appointment.status == Appointment.Status.CONFIRMED
            and appointment.date.isoformat() == delivery.payload.get("date")
            and appointment.time_slot == delivery.payload.get("time")
            and _session_start(appointment) > timezone.now()
        )
    if delivery.event_type == "deposit_due":
        return (
            appointment.status == Appointment.Status.PENDING
            and appointment.expires_at is not None
            and appointment.expires_at > timezone.now()
            and appointment.expires_at.isoformat() == delivery.payload.get("expiresAt")
            and not appointment.payments.filter(status__in=["review", "succeeded"]).exists()
        )
    if delivery.event_type in {"gallery_ready", "gallery_expiring"} and delivery.payload.get("galleryId"):
        from apps.galleries.models import Gallery

        gallery = Gallery.objects.filter(
            pk=delivery.payload["galleryId"],
            appointment=appointment,
            status=Gallery.Status.ACTIVE,
        ).first()
        if not gallery:
            return False
        if delivery.event_type == "gallery_expiring":
            return bool(gallery.expires_at and gallery.expires_at.isoformat() == delivery.payload.get("galleryExpiresAt"))
        return gallery.expires_at is None or gallery.expires_at.isoformat() == delivery.payload.get("galleryExpiresAt")
    if delivery.event_type == "booking_received":
        if delivery.payload.get("cashDueAtSession"):
            return appointment.status == Appointment.Status.PENDING_APPROVAL
        return (
            appointment.status == Appointment.Status.PENDING
            and appointment.payments.filter(status="review").exists()
        )
    if delivery.event_type == "booking_confirmed":
        return appointment.status not in {Appointment.Status.CANCELLED, Appointment.Status.RELEASED}
    return True


def update_notification_preferences(client):
    preferences = (
        (NotificationDelivery.Channel.EMAIL, client.email_notifications_consented_at),
        (NotificationDelivery.Channel.WHATSAPP, client.whatsapp_notifications_consented_at),
    )
    for channel, consented_at in preferences:
        if not consented_at:
            NotificationDelivery.objects.filter(
                appointment__client=client,
                channel=channel,
                status=NotificationDelivery.Status.QUEUED,
            ).update(status=NotificationDelivery.Status.CANCELLED, last_error="El cliente retiró su consentimiento.")
    reconcile_scheduled_notifications(client_id=client.pk)