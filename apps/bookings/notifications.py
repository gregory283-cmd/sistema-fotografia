import json
import logging
import mimetypes
import os
import re
from datetime import datetime, time, timedelta
from urllib.parse import quote, urlencode, urlsplit
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from django.conf import settings
from django.core.mail import EmailMultiAlternatives, send_mail
from django.db import transaction
from django.db.models import Q
from django.template.loader import render_to_string
from django.urls import reverse
from django.utils import timezone


from .models import Appointment, NotificationDelivery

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


def _snapshot(appointment, event_type, extra):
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

    alert_id = payment.pk if payment else f"request:{appointment.pk}"
    recipients = (
        (NotificationDelivery.Channel.EMAIL, settings.BOOKING_ALERT_EMAIL),
        (NotificationDelivery.Channel.WHATSAPP, settings.BOOKING_ALERT_WHATSAPP),
    )
    addon_names = dict(AddOn.objects.filter(pk__in=appointment.addon_ids).values_list("pk", "name"))
    payload = _snapshot(appointment, "studio_booking_received", {
        "paymentId": str(payment.pk) if payment else None,
        "paymentReference": payment.transaction_ref if payment else "",
        "reportedAmount": str(payment.reported_amount) if payment else "",
        "clientEmail": appointment.client.email,
        "clientPhone": appointment.client.phone,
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
    studio = delivery.event_type == "studio_booking_received"
    payload = delivery.payload
    phone = payload.get("clientPhone") if studio else settings.BOOKING_ALERT_WHATSAPP
    digits = re.sub(r"\D", "", phone or "")
    if not 8 <= len(digits) <= 15:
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
    if event_type in {"gallery_ready", "gallery_expiring"} and payload.get("galleryUrl"):
        lines.extend(["", f"Accede a tu galería: {payload['galleryUrl']}"])
    return label, "\n".join(line for line in lines if line is not None)


def _send_email(delivery):
    subject, body = _message(delivery)
    contact = _contact_link(delivery)
    html = render_to_string("booking_email.html", {
        "subject": subject, "body": body, "contact": contact,
        "studio": delivery.event_type == "studio_booking_received",
        "admin_review_url": delivery.payload.get("adminReviewUrl", ""),
    })
    if contact:
        body += f"\n\nWhatsApp: {contact}"
    if delivery.event_type == "studio_booking_received" and delivery.payload.get("paymentId"):
        payment = delivery.appointment.payments.get(pk=delivery.payload["paymentId"])
        if not payment.evidence:
            raise RuntimeError("El comprobante no está disponible para la alerta del estudio.")
        message = EmailMultiAlternatives(f"{subject} · Eusnolia Fotografía", body, settings.DEFAULT_FROM_EMAIL, [delivery.recipient])
        message.attach_alternative(html, "text/html")
        with payment.evidence.open("rb") as evidence:
            content = evidence.read(5 * 1024 * 1024 + 1)
        if len(content) > 5 * 1024 * 1024:
            raise RuntimeError("El comprobante supera el tamaño permitido.")
        filename = os.path.basename(payment.evidence.name)
        message.attach(filename, content, mimetypes.guess_type(filename)[0] or "application/octet-stream")
        sent = message.send(fail_silently=False)
    else:
        sent = send_mail(
            f"{subject} · Eusnolia Fotografía", body, settings.DEFAULT_FROM_EMAIL,
            [delivery.recipient], html_message=html, fail_silently=False,
        )
    if not sent:
        raise RuntimeError("El servidor de correo no aceptó el mensaje.")


def _send_whatsapp(delivery):
    mode = getattr(settings, "WHATSAPP_DELIVERY_MODE", "link")
    cloud_enabled = mode == "cloud" or (mode == "cloud_confirmations" and delivery.event_type == "payment_approved")
    if not cloud_enabled:
        from apps.accounts.services.whatsapp_service import WhatsAppMessageBuilder, client_portal_url, send_free_whatsapp_notification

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
            text = f"{title}\n{body}"
        portal = client_portal_url()
        if delivery.event_type != "studio_booking_received" and portal and portal not in text:
            text += f"\n\nVer mi cuenta: {portal}"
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
        raise PermanentDeliveryError("WhatsApp Cloud API no está configurado.")

    recipient = re.sub(r"\D", "", delivery.recipient)
    if recipient.startswith("0"):
        recipient = f"58{recipient[1:]}"
    if not re.fullmatch(r"[1-9]\d{7,14}", recipient):
        raise PermanentDeliveryError("El número de WhatsApp no es válido.")

    payload = delivery.payload
    title, _body = _message(delivery)
    recipient_name = payload["clientName"]
    if delivery.event_type == "studio_booking_received":
        recipient_name = "Equipo Eusnolia"
        action = "Revisar comprobante" if payload.get("paymentId") else "Revisar solicitud en efectivo"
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
    from apps.accounts.services.whatsapp_service import client_portal_url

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
        from datetime import datetime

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
                raise RuntimeError(f"WhatsApp Cloud API respondió HTTP {response.status}.")
    except HTTPError as error:
        if 400 <= error.code < 500 and error.code != 429:
            raise PermanentDeliveryError(f"WhatsApp Cloud API rechazó el mensaje (HTTP {error.code}).") from error
        raise RuntimeError(f"WhatsApp Cloud API respondió HTTP {error.code}.") from error
    except URLError as error:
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
            return appointment.status == Appointment.Status.PENDING_APPROVAL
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