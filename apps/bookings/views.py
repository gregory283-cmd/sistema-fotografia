import json
import mimetypes
import re
from decimal import Decimal, InvalidOperation
from datetime import datetime, timedelta
from urllib.parse import urlencode

from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.validators import validate_email
from django.db import OperationalError, transaction
from django.db.models import Q
from django.http import FileResponse, JsonResponse
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.csrf import csrf_exempt, csrf_protect
from django.views.decorators.http import require_GET, require_POST

from apps.accounts.auth import admin_required
from apps.accounts.models import Client
from apps.accounts.security import consume_hourly_cache_limit, is_disposable_email
from .models import Appointment, AppointmentAuditLog, BCVExchangeRate, NotificationDelivery, Payment, StudioNotificationSettings
from apps.catalog.services import calculate_pricing
from apps.catalog.services import get_booking_amounts
from apps.catalog.models import BCVRate
from apps.accounts.services.whatsapp_service import WhatsAppMessageBuilder, normalize_whatsapp_phone
from apps.core.http import api_error, json_payload

from .constants import BOOKING_TIME_SLOTS, PUBLIC_TIME_SLOTS
from .services import (
    create_cash_booking,
    create_appointment_with_payment_proof,
    generar_qr_pago_movil,
    pago_movil_ves_rate,
    public_calendar,
    public_slots,
    review_payment,
    reserve_booking_slot,
    submit_payment_proof,
)
from .notifications import (
    EVENT_LABELS,
    get_notification_channels_health,
    get_studio_alert_destinations,
    process_due_notifications,
    retry_failed_notifications,
    retry_single_notification,
    send_studio_test_notification,
)


def _requested_hours(value):
    try:
        requested_hours = int(value)
    except (TypeError, ValueError):
        raise ValueError("La duración debe estar entre 1 y 8 horas.") from None
    if not 1 <= requested_hours <= 8:
        raise ValueError("La duración debe estar entre 1 y 8 horas.")
    return requested_hours


def _booking_summary_data(amounts):
    from apps.catalog.services import convert_cop_to_usd, convert_ves_to_cop
    current = BCVRate.get_latest_record()
    value_date = current.value_date if current else None
    balance_cop = convert_ves_to_cop(amounts["balance_ves"])
    return {
        "total_usd": str(amounts["total_usd"]), "total_ves": str(amounts["total_ves"]),
        "deposit_30_usd": str(amounts["deposit_usd"]), "deposit_30_ves": str(amounts["deposit_ves"]),
        "balance_70_usd": str(amounts["balance_usd"]), "balance_70_ves": str(amounts["balance_ves"]),
        "balance_70_cop": str(balance_cop).split(".")[0],
        "balance_70_cash_usd": str(convert_cop_to_usd(balance_cop)),
        "bcv_rate": str(amounts["tasa_aplicada"]),
        "rate_date": value_date.isoformat() if value_date else None,
        "rate_source": current.source if current else "configured",
        "rate_is_manual": bool(current and getattr(current, "is_manual", False)),
        "rate_is_today": value_date == timezone.localdate(),
    }


def _notification_settings_payload(user=None):
    destinations = get_studio_alert_destinations(preferred_user=user)
    record = StudioNotificationSettings.objects.filter(pk=1).first()
    return {
        "emailEnabled": destinations["email_enabled"],
        "whatsappEnabled": destinations["whatsapp_enabled"],
        "configuredEmail": destinations["configured_email"],
        "configuredWhatsapp": destinations["configured_whatsapp"],
        "email": destinations["email"],
        "whatsapp": destinations["whatsapp"],
        "resolvedEmail": destinations["resolved_email"],
        "resolvedWhatsapp": destinations["resolved_whatsapp"],
        "suggestedEmail": destinations["suggested_email"],
        "suggestedWhatsapp": destinations["suggested_whatsapp"],
        "whatsappDeliveryMode": record.whatsapp_delivery_mode if record else "",
        "notifyOnPublicBooking": destinations["notify_on_public_booking"],
        "notifyOnAdminBooking": destinations["notify_on_admin_booking"],
    }


@require_GET
@admin_required
def admin_notifications(request):
    deliveries = NotificationDelivery.objects.select_related("appointment__client", "appointment__service")
    query = request.GET.get("search", "").strip()[:120]
    audience = request.GET.get("audience", "")
    channel = request.GET.get("channel", "")
    status_filter = request.GET.get("status", "")

    if audience not in {"", "studio", "client"}:
        return JsonResponse({"error": "Filtro de destinatario no válido."}, status=400)
    if channel not in {"", *NotificationDelivery.Channel.values}:
        return JsonResponse({"error": "Filtro de canal no válido."}, status=400)
    if status_filter not in {"", "attention", "queued", "sent", "failed", "cancelled"}:
        return JsonResponse({"error": "Filtro de estado no válido."}, status=400)

    if audience == "studio":
        deliveries = deliveries.filter(event_type="studio_booking_received")
    elif audience == "client":
        deliveries = deliveries.exclude(event_type="studio_booking_received")
    if channel:
        deliveries = deliveries.filter(channel=channel)
    if status_filter in {"attention", "failed"}:
        deliveries = deliveries.filter(status=NotificationDelivery.Status.FAILED)
    elif status_filter == "queued":
        deliveries = deliveries.filter(status__in=[NotificationDelivery.Status.QUEUED, NotificationDelivery.Status.SENDING])
    elif status_filter:
        deliveries = deliveries.filter(status=status_filter)
    if query:
        deliveries = deliveries.filter(
            Q(recipient__icontains=query)
            | Q(event_type__icontains=query)
            | Q(payload__clientName__icontains=query)
            | Q(payload__clientEmail__icontains=query)
            | Q(appointment__service__title__icontains=query)
        )

    now = timezone.now()
    all_deliveries = NotificationDelivery.objects.all()
    counts = {
        "sent": all_deliveries.filter(status=NotificationDelivery.Status.SENT).count(),
        "queued": all_deliveries.filter(status__in=[NotificationDelivery.Status.QUEUED, NotificationDelivery.Status.SENDING]).count(),
        "attention": all_deliveries.filter(status=NotificationDelivery.Status.FAILED).count(),
        "overdue": all_deliveries.filter(
            status=NotificationDelivery.Status.QUEUED,
            next_attempt_at__lte=now - timedelta(minutes=10),
        ).count(),
    }
    items = []
    for delivery in deliveries.order_by("-created_at")[:100]:
        appointment = delivery.appointment
        payload = delivery.payload if isinstance(delivery.payload, dict) else {}
        items.append({
            "id": delivery.pk,
            "audience": "studio" if delivery.event_type == "studio_booking_received" else "client",
            "audienceLabel": "Estudio" if delivery.event_type == "studio_booking_received" else "Cliente",
            "channel": delivery.channel,
            "channelLabel": delivery.get_channel_display(),
            "status": delivery.status,
            "statusLabel": delivery.get_status_display(),
            "eventLabel": EVENT_LABELS.get(delivery.event_type, "Actualización de sesión"),
            "clientName": payload.get("clientName") or appointment.client.name,
            "recipient": delivery.recipient,
            "serviceName": appointment.service.title,
            "appointmentDate": appointment.date.isoformat(),
            "appointmentTime": appointment.time_slot,
            "createdAt": delivery.created_at.isoformat(),
            "nextAttemptAt": delivery.next_attempt_at.isoformat() if delivery.status == NotificationDelivery.Status.QUEUED else None,
            "sentAt": delivery.sent_at.isoformat() if delivery.sent_at else None,
            "lastError": delivery.last_error,
            "manualActionRequired": delivery.status == NotificationDelivery.Status.FAILED and bool(payload.get("whatsappUrl")),
            "whatsappUrl": payload.get("whatsappUrl", ""),
            "agendaUrl": f"{reverse('admin-agenda')}?{urlencode({'appointment': str(appointment.pk)})}",
        })

    return JsonResponse({
        "settings": _notification_settings_payload(request.user),
        "health": get_notification_channels_health(),
        "counts": counts,
        "items": items,
    })


@csrf_protect
@require_POST
@admin_required
def save_admin_notification_settings(request):
    from apps.core.http import json_payload

    payload = json_payload(request)
    if payload is None:
        return JsonResponse({"error": "Datos de configuración no válidos."}, status=400)
    email = str(payload.get("bookingAlertEmail", "")).strip()
    raw_whatsapp = str(payload.get("bookingAlertWhatsapp", "")).strip()
    whatsapp = normalize_whatsapp_phone(raw_whatsapp)
    mode = str(payload.get("whatsappDeliveryMode", "")).strip()
    valid_modes = {value for value, _label in StudioNotificationSettings._meta.get_field("whatsapp_delivery_mode").choices}
    if email:
        try:
            validate_email(email)
        except ValidationError:
            return JsonResponse({"error": "Ingresa un correo electrónico válido."}, status=400)
    if raw_whatsapp and not whatsapp:
        return JsonResponse({"error": "Ingresa un número de WhatsApp válido con código de país."}, status=400)
    if mode not in valid_modes:
        return JsonResponse({"error": "El modo de WhatsApp seleccionado no es válido."}, status=400)

    boolean_fields = {
        "email_alerts_enabled": "emailAlertsEnabled",
        "whatsapp_alerts_enabled": "whatsappAlertsEnabled",
        "notify_on_public_booking": "notifyOnPublicBooking",
        "notify_on_admin_booking": "notifyOnAdminBooking",
    }
    if any(not isinstance(payload.get(key), bool) for key in boolean_fields.values()):
        return JsonResponse({"error": "Revisa las opciones de notificación seleccionadas."}, status=400)

    record, _created = StudioNotificationSettings.objects.get_or_create(pk=1)
    record.booking_alert_email = email
    record.booking_alert_whatsapp = whatsapp
    record.whatsapp_delivery_mode = mode
    record.updated_by = request.user
    for field, key in boolean_fields.items():
        setattr(record, field, payload[key])
    record.save()
    return JsonResponse({
        "settings": _notification_settings_payload(request.user),
        "health": get_notification_channels_health(),
    })


@csrf_protect
@require_POST
@admin_required
def test_admin_notifications(request):
    from apps.core.http import json_payload

    payload = json_payload(request)
    if payload is None or payload.get("channel") not in {"both", "email", "whatsapp"}:
        return JsonResponse({"error": "Selecciona un canal de prueba válido."}, status=400)
    results = send_studio_test_notification(
        channel=payload["channel"],
        email_override=str(payload.get("email", "")),
        whatsapp_override=str(payload.get("whatsapp", "")),
        preferred_user=request.user,
    )
    return JsonResponse({"results": results})


@csrf_protect
@require_POST
@admin_required
def process_admin_notifications(request):
    return JsonResponse({"processed": process_due_notifications()})


@csrf_protect
@require_POST
@admin_required
def retry_admin_notifications(request):
    requeued = retry_failed_notifications()
    processed = process_due_notifications() if requeued else 0
    return JsonResponse({"requeued": requeued, "processed": processed})


@csrf_protect
@require_POST
@admin_required
def retry_admin_notification(request, delivery_id):
    delivery = retry_single_notification(delivery_id)
    if delivery is None:
        return JsonResponse({"error": "Notificación no encontrada."}, status=404)
    return JsonResponse({"success": delivery.status == NotificationDelivery.Status.SENT})


@require_GET
def get_booking_summary_json(request):
    try:
        pricing = calculate_pricing({
            "serviceId": request.GET.get("serviceId", "portrait"),
            "selectedHours": request.GET.get("selectedHours", "2"),
            "addonIds": request.GET.getlist("addonIds"),
        })
        amounts = get_booking_amounts(pricing["total"], pago_movil_ves_rate())
    except (ValueError, TypeError) as error:
        return api_error(str(error), 400)
    response = JsonResponse(_booking_summary_data(amounts))
    response["Cache-Control"] = "no-store"
    return response


def _booking_owner_key(request):
    import hashlib

    if not request.session.session_key:
        request.session.create()
    return hashlib.sha256(request.session.session_key.encode()).hexdigest()


def _booking_payment_qr(amount):
    details = {
        "bank": settings.PAGO_MOVIL_BANK,
        "phone": settings.PAGO_MOVIL_PHONE,
        "identity": settings.PAGO_MOVIL_ID,
        "holder": settings.PAGO_MOVIL_HOLDER,
    }
    if not settings.PAGO_MOVIL_ENABLED or not all(details.values()):
        return None, None
    try:
        image = generar_qr_pago_movil(details["bank"], details["phone"], details["identity"], amount, details["holder"])
    except ValueError:
        return None, None
    return image, details


@csrf_protect
@require_POST
def hold_booking_slot(request):
    payload = json_payload(request)
    if not isinstance(payload, dict):
        return api_error("Datos de reserva no validos.", 400)
    if not consume_hourly_cache_limit("booking-hold", request.META.get("REMOTE_ADDR", "unknown"), 20):
        return api_error("Demasiadas solicitudes. Intenta mas tarde.", 429)
    try:
        day = datetime.strptime(str(payload.get("date", "")), "%Y-%m-%d").date()
        time_slot = payload.get("timeSlot")
        if time_slot not in set(PUBLIC_TIME_SLOTS + BOOKING_TIME_SLOTS):
            raise ValueError("Selecciona un horario valido.")
        start = timezone.make_aware(datetime.combine(day, datetime.strptime(time_slot, "%H:%M").time()))
        if start < timezone.now() + timedelta(hours=24):
            raise ValueError("Reserva con al menos 24 horas de anticipacion.")
        pricing = calculate_pricing(payload.get("pricing", {}))
        rate = pago_movil_ves_rate()
        amounts = get_booking_amounts(pricing["total"], rate)
        if settings.PAGO_MOVIL_DEMO:
            qr_image, qr_details = _booking_payment_qr(amounts["deposit_ves"])
            return JsonResponse({"demo": True, "holdToken": "", "expiresAt": None,
                                 "depositVes": str(amounts["deposit_ves"]), "summary": _booking_summary_data(amounts),
                                 "qr_pago_movil_base64": qr_image, "qr_pago_movil_datos": qr_details})
        hold = reserve_booking_slot(day, time_slot, pricing, _booking_owner_key(request), amounts["tasa_aplicada"])
    except OperationalError:
        return api_error("La agenda esta siendo actualizada. Intenta de nuevo.", 409)
    except (ValueError, TypeError) as error:
        return api_error(str(error), 409)
    amounts = get_booking_amounts(hold.pricing["total"], hold.bcv_rate)
    qr_image, qr_details = _booking_payment_qr(amounts["deposit_ves"])
    return JsonResponse({"holdToken": str(hold.pk), "expiresAt": hold.expires_at.isoformat(),
                         "depositVes": str(amounts["deposit_ves"]), "summary": _booking_summary_data(amounts),
                         "qr_pago_movil_base64": qr_image, "qr_pago_movil_datos": qr_details})


def _studio_whatsapp_link(appointment, payment):
    from .notifications import get_studio_alert_destinations

    if appointment.is_demo:
        return ""
    studio_phone = get_studio_alert_destinations()["resolved_whatsapp"] or getattr(settings, "WA_PHONE", "")
    try:
        return WhatsAppMessageBuilder.link(
            studio_phone,
            WhatsAppMessageBuilder.pre_reservation(appointment, payment),
        )
    except ValueError:
        return ""


@csrf_protect
@require_POST
@admin_required
def register_balance_payment(request, appointment_id):
    payload = json_payload(request) or {}
    method = payload.get("paymentMethod", "cash")
    if method not in {"cash", "transferencia"} or payload.get("currency", "USD") != "USD":
        return api_error("El saldo del 70% se registra exclusivamente en USD el dia de la sesion.", 400)
    reference = str(payload.get("reference", "")).strip()
    if method != "cash" and not re.fullmatch(r"[0-9]{4,30}", reference):
        return api_error("Indica una referencia bancaria valida.", 400)
    with transaction.atomic():
        appointment = Appointment.objects.select_for_update().filter(pk=appointment_id).first()
        if not appointment:
            return api_error("Reserva no encontrada.", 404)
        if appointment.is_demo or not appointment.deposit_paid_at or appointment.balance_due_usd is None:
            return api_error("Esta reserva no tiene un abono 30% verificado.", 409)
        if appointment.status not in {Appointment.Status.CONFIRMED, Appointment.Status.CONFIRMED_FEMININE, Appointment.Status.IN_SESSION}:
            return api_error("La sesion no esta disponible para registrar el saldo.", 409)
        session_start = timezone.make_aware(datetime.combine(appointment.date, datetime.strptime(appointment.time_slot, "%H:%M").time()))
        if session_start + timedelta(hours=appointment.selected_hours) > timezone.now():
            return api_error("La sesion aun no ha finalizado.", 409)
        if payload.get("sessionCompleted") is not True:
            return api_error("Confirma que la sesion se realizo.", 400)
        from django.db import IntegrityError
        try:
            with transaction.atomic():
                payment = Payment.objects.create(
                    appointment=appointment, payment_type=Payment.Type.BALANCE,
                    amount=appointment.balance_due, amount_usd=appointment.balance_due_usd,
                    amount_ves=None,
                    payment_method=method, transaction_ref=reference or None,
                    status=Payment.Status.SUCCEEDED, verified=True, reviewed_at=timezone.now(),
                    currency="USD",
                )
        except IntegrityError:
            return api_error("Esa referencia ya fue registrada.", 409)
        appointment.status = Appointment.Status.COMPLETED
        appointment.save(update_fields=["status"])
        AppointmentAuditLog.objects.create(
            appointment=appointment, actor=request.user, action="payment",
            summary="Saldo 70% verificado y sesion completada.", details={"paymentId": str(payment.pk)},
        )
    return JsonResponse({"success": True, "paymentId": str(payment.pk), "status": appointment.status})


@csrf_protect
@require_POST
def submit_deposit_payment(request):
    if not request.user.is_authenticated:
        return api_error("Inicia sesion para registrar un abono de una cita existente.", 401)
    if not settings.PAGO_MOVIL_ENABLED:
        return api_error("Pago Movil no esta disponible.", 410)
    import uuid
    try:
        appointment_id = uuid.UUID(request.POST.get("appointmentId", ""))
    except (ValueError, TypeError, AttributeError):
        return api_error("Reserva no encontrada.", 404)
    appointment = Appointment.objects.filter(pk=appointment_id, client__user=request.user).first()
    if not appointment:
        return api_error("Reserva no encontrada.", 404)
    reference = request.POST.get("reference", "").strip()
    bank = request.POST.get("senderBank", "").strip()
    phone = request.POST.get("senderPhone", "").strip()
    evidence = request.FILES.get("evidence")
    if not re.fullmatch(r"[0-9]{4,30}", reference) or not bank or len(bank) > 80:
        return api_error("Referencia o banco no validos.", 400)
    method = request.POST.get("paymentMethod", "pago_movil")
    if method not in {"pago_movil", "transferencia"}:
        return api_error("Selecciona Pago Movil o Transferencia para el abono.", 400)
    if not re.fullmatch(r"\+?[0-9][0-9 ()-]{5,18}", phone):
        return api_error("Telefono emisor no valido.", 400)
    if not evidence or not _supported_receipt(evidence):
        return api_error("Adjunta una imagen JPG, PNG o WEBP de hasta 5 MB.", 400)
    try:
        amount = _parse_ves_amount(request.POST.get("amount", ""))
        if not amount.is_finite() or not 0 < amount < Decimal("10000000000"):
            raise ValueError("Monto no valido.")
        payment = submit_payment_proof(appointment.pk, reference, amount, phone, bank, evidence,
                                      is_demo=appointment.is_demo, held_rate=appointment.bcv_rate, strict_amount=True,
                                      payment_method=method)
    except (ValueError, InvalidOperation, LookupError) as error:
        return api_error(str(error), 409)
    appointment.refresh_from_db()
    return JsonResponse({"success": True, "paymentId": str(payment.pk), "status": appointment.status,
                         "whatsappUrl": _studio_whatsapp_link(appointment, payment)}, status=201)


@require_GET
def slots(request):
    date_value = request.GET.get("date", "")
    if not date_value:
        return api_error("Debes indicar una fecha.", 400)
    try:
        requested_date = datetime.strptime(date_value, "%Y-%m-%d").date()
        requested_hours = _requested_hours(request.GET.get("hours", "2"))
    except ValueError as error:
        return api_error(str(error) if str(error) else "La fecha o la duración no son válidas.", 400)
    return JsonResponse({"date": date_value, "slots": public_slots(requested_date, requested_hours, request.GET.get("schedule") == "booking")})


@require_GET
def calendar(request):
    month = request.GET.get("month", "")
    if not re.fullmatch(r"\d{4}-\d{2}", month):
        return api_error("Indica el mes con formato YYYY-MM.", 400)
    try:
        datetime.strptime(f"{month}-01", "%Y-%m-%d")
        requested_hours = _requested_hours(request.GET.get("hours", "2"))
    except ValueError as error:
        return api_error(str(error) if str(error) else "El mes o la duración no son válidos.", 400)
    return JsonResponse({"month": month, "days": public_calendar(month, requested_hours, request.GET.get("schedule") == "booking")})


@csrf_protect
@require_POST
def submit_cash_booking(request):
    payload = json_payload(request)
    if not isinstance(payload, dict):
        return api_error("Los datos de la reserva no son válidos.", 400)
    if str(payload.get("website", "")).strip():
        return api_error("No se pudo procesar la solicitud.", 400)
    reservation = payload.get("reservation")
    if not isinstance(reservation, dict):
        return api_error("Los datos de la reserva no son válidos.", 400)

    client_data = reservation.get("client")
    pricing_payload = reservation.get("pricing")
    if not isinstance(client_data, dict) or not isinstance(pricing_payload, dict):
        return api_error("Completa los datos de contacto y la cotización.", 400)

    trusted_client = None
    if request.user.is_authenticated:
        trusted_client = Client.objects.filter(user=request.user, role=Client.Role.CLIENT).first()

    if trusted_client:
        submitted_client = client_data
        client_data = {
            "name": trusted_client.name,
            "email": trusted_client.email,
            "phone": trusted_client.telefono_whatsapp or trusted_client.phone,
            "whatsappPhone": trusted_client.telefono_whatsapp or str(submitted_client.get("phone", "")).strip(),
            "cedula": trusted_client.cedula or str(submitted_client.get("cedula", "")).strip().upper(),
            "whatsappVerified": trusted_client.whatsapp_verificado,
            "notificationConsent": trusted_client.effective_notification_preferences(),
        }
        reservation = {**reservation, "client": client_data}
    else:
        consent = client_data.get("notificationConsent", {})
        if not isinstance(consent, dict) or any(type(consent.get(channel, False)) is not bool for channel in ("email", "whatsapp")):
            return api_error("Las preferencias de notificación no son válidas.", 400)
        client_data = {
            **client_data,
            "notificationConsent": {"email": consent.get("email", False), "whatsapp": consent.get("whatsapp", False)},
        }
        reservation = {**reservation, "client": client_data}

    name = str(client_data.get("name", "")).strip()
    email = str(client_data.get("email", "")).strip().lower()
    phone = str(client_data.get("phone", "")).strip()
    if len(name) < 2 or len(name) > 120:
        return api_error("Ingresa un nombre válido (2 a 120 caracteres).", 400)
    if not re.fullmatch(r"[^\s@]+@[^\s@]+\.[^\s@]+", email):
        return api_error("Ingresa un correo electrónico válido.", 400)
    if not re.fullmatch(r"\+[1-9][0-9]{6,14}", phone):
        return api_error("Ingresa un WhatsApp válido con prefijo internacional.", 400)
    cedula = str(client_data.get("cedula", "")).strip().upper()
    if not re.fullmatch(r"[VE][0-9]{6,10}", cedula):
        return api_error("Ingresa una cédula venezolana válida.", 400)
    if is_disposable_email(email):
        return api_error("Usa un correo permanente para gestionar tu sesión y galería.", 400)
    client_data.update(name=name, email=email, phone=phone, whatsappPhone=phone, cedula=cedula)
    reservation["client"] = client_data

    address = request.META.get("REMOTE_ADDR", "unknown")
    if not consume_hourly_cache_limit("booking-ip", address, settings.BOOKING_MAX_PER_HOUR):
        response = api_error("Alcanzaste el límite de solicitudes por hora. Inténtalo más tarde.", 429)
        response["Retry-After"] = "3600"
        return response
    if not consume_hourly_cache_limit("booking-phone", phone, settings.BOOKING_MAX_PER_HOUR):
        response = api_error("Alcanzaste el límite de solicitudes por hora. Inténtalo más tarde.", 429)
        response["Retry-After"] = "3600"
        return response

    try:
        requested_date = datetime.strptime(str(reservation.get("date", "")), "%Y-%m-%d").date()
    except ValueError:
        return api_error("La fecha debe usar el formato YYYY-MM-DD.", 400)
    if reservation.get("timeSlot") not in PUBLIC_TIME_SLOTS:
        return api_error("Selecciona una franja horaria disponible.", 400)
    requested_start = timezone.make_aware(datetime.combine(
        requested_date,
        datetime.strptime(reservation["timeSlot"], "%H:%M").time(),
    ))
    if requested_start < timezone.now() + timedelta(hours=24):
        return api_error("Reserva con al menos 24 horas de anticipación.", 400)
    if reservation.get("location", "studio") not in {"studio", "exterior"}:
        return api_error("Selecciona una ubicación válida.", 400)
    if reservation.get("policyAccepted") is not True:
        return api_error("Debes aceptar la política de reserva y reagendamiento.", 400)
    for count_key in ("peopleCount", "wardrobeChanges"):
        count_value = reservation.get(count_key)
        if count_value is not None:
            try:
                count_value = int(count_value)
            except (TypeError, ValueError):
                return api_error("Los detalles de personas y cambios deben ser números válidos.", 400)
            if not 0 <= count_value <= 99:
                return api_error("Los detalles de personas y cambios deben estar entre 0 y 99.", 400)
            reservation[count_key] = count_value
    try:
        pricing = calculate_pricing(pricing_payload)
        appointment = create_cash_booking(
            reservation,
            pricing,
            payload.get("verificationToken", ""),
            whatsapp_token=payload.get("whatsappVerificationToken", ""),
            trusted_client=trusted_client,
        )
    except (TypeError, ValueError) as error:
        return api_error(str(error), 400)
    except PermissionError as error:
        return api_error(str(error), 403)
    if not appointment:
        return api_error("Ese horario ya no está disponible. Elige otro antes de confirmar la reserva.", 409)

    return JsonResponse({
        "success": True,
        "appointment": appointment,
        "totalUsd": str(appointment["totalAmount"]),
        "status": Appointment.Status.PENDING_APPROVAL,
        "paymentMethod": "cash",
        "paymentDue": "session",
    }, status=201)


@require_GET
def payment_instructions(request):
    if not settings.PAGO_MOVIL_ENABLED:
        return api_error("Pago Móvil ya no está disponible. Las reservas se pagan en efectivo el día de la sesión.", 410)
    instructions = {
        "bank": settings.PAGO_MOVIL_BANK,
        "phone": settings.PAGO_MOVIL_PHONE,
        "identity": settings.PAGO_MOVIL_ID,
        "holder": settings.PAGO_MOVIL_HOLDER,
        "accountType": settings.PAGO_MOVIL_ACCOUNT_TYPE,
    }
    required_details = [
        ("Banco", instructions["bank"]),
        ("Teléfono", instructions["phone"]),
        ("Cédula / RIF", instructions["identity"]),
        ("Titular", instructions["holder"]),
    ]
    missing_fields = [label for label, value in required_details if not value]
    ves_rate = pago_movil_ves_rate()
    if not ves_rate:
        missing_fields.append("Tasa VES por USD")
    return JsonResponse({
        "configured": not missing_fields,
        "demo": settings.PAGO_MOVIL_DEMO,
        "missingFields": missing_fields,
        "vesPerUsd": format(ves_rate, "f") if ves_rate else None,
        **instructions,
    })


def _supported_receipt(upload):
    if upload.size > 5 * 1024 * 1024:
        return False
    extension = upload.name.rsplit(".", 1)[-1].lower() if "." in upload.name else ""
    header = upload.read(12)
    upload.seek(0)
    if extension in {"jpg", "jpeg"}:
        return header.startswith(b"\xff\xd8\xff")
    if extension == "png":
        return header.startswith(b"\x89PNG\r\n\x1a\n")
    if extension == "webp":
        return len(header) >= 12 and header[:4] == b"RIFF" and header[8:12] == b"WEBP"
    return False


def _parse_ves_amount(value):
    raw = str(value).strip().replace(" ", "")
    if raw.lower().endswith("bs"):
        raw = raw[:-2]
    if "." in raw and "," in raw:
        if not re.fullmatch(r"\d{1,3}(?:\.\d{3})+,\d{1,2}", raw):
            raise InvalidOperation
        normalized = raw.replace(".", "").replace(",", ".")
    elif "," in raw:
        if not re.fullmatch(r"\d+,\d{1,2}", raw):
            raise InvalidOperation
        normalized = raw.replace(",", ".")
    elif raw.count(".") > 1:
        if not re.fullmatch(r"\d{1,3}(?:\.\d{3})+", raw):
            raise InvalidOperation
        normalized = raw.replace(".", "")
    elif "." in raw:
        if re.fullmatch(r"\d{1,3}\.\d{3}", raw):
            normalized = raw.replace(".", "")
        elif re.fullmatch(r"\d+\.\d{1,2}", raw):
            normalized = raw
        else:
            raise InvalidOperation
    else:
        if not raw.isdigit():
            raise InvalidOperation
        normalized = raw
    return Decimal(normalized)


@csrf_protect
@require_POST
def submit_payment(request):
    if not settings.PAGO_MOVIL_ENABLED:
        return api_error("El envío de comprobantes de Pago Móvil ya no está disponible.", 410)
    try:
        reservation_data = json.loads(request.POST.get("reservation", ""))
    except (json.JSONDecodeError, TypeError):
        return api_error("Los datos de la reserva no son válidos.", 400)
    if not isinstance(reservation_data, dict):
        return api_error("Los datos de la reserva no son válidos.", 400)

    date_value = reservation_data.get("date", "")
    time_slot = reservation_data.get("timeSlot", "")
    location = reservation_data.get("location", "studio")
    client_data = reservation_data.get("client")
    pricing_payload = reservation_data.get("pricing")
    if not isinstance(pricing_payload, dict):
        return api_error("Completa la cotización de la sesión.", 400)
    trusted_client = None
    if request.user.is_authenticated:
        trusted_client = Client.objects.filter(user=request.user, role=Client.Role.CLIENT).first()
        if trusted_client and not (trusted_client.telefono_whatsapp or trusted_client.phone).strip():
            return api_error("Completa tu número de WhatsApp en Mi cuenta antes de reservar.", 403)
    if trusted_client:
        notification_consent = trusted_client.effective_notification_preferences()
        client_data = {
            "name": trusted_client.name,
            "email": trusted_client.email,
            "phone": (trusted_client.telefono_whatsapp or trusted_client.phone).strip(),
            "notificationConsent": notification_consent,
        }
    else:
        if not isinstance(client_data, dict):
            return api_error("Completa los datos de contacto y la cotización.", 400)
        notification_consent = client_data.get("notificationConsent", {})
        if not isinstance(notification_consent, dict) or any(
            type(notification_consent.get(channel, False)) is not bool
            for channel in ("email", "whatsapp")
        ):
            return api_error("Las preferencias de notificación no son válidas.", 400)
        client_data["notificationConsent"] = {
            "email": notification_consent.get("email", False),
            "whatsapp": notification_consent.get("whatsapp", False),
        }

    name = str(client_data.get("name", "")).strip()
    email = str(client_data.get("email", "")).strip()
    client_phone = str(client_data.get("phone", "")).strip()
    if len(name) < 2 or len(name) > 120:
        return api_error("Ingresa un nombre válido (2 a 120 caracteres).", 400)
    if not re.fullmatch(r"[^\s@]+@[^\s@]+\.[^\s@]+", email):
        return api_error("Ingresa un correo electrónico válido.", 400)
    if not re.fullmatch(r"\+?[0-9][0-9 ()-]{5,18}", client_phone):
        return api_error("Ingresa un teléfono válido con código de país.", 400)
    try:
        requested_date = datetime.strptime(str(date_value), "%Y-%m-%d").date()
    except ValueError:
        return api_error("La fecha debe usar el formato YYYY-MM-DD.", 400)
    if requested_date < timezone.localdate():
        return api_error("No se pueden reservar fechas pasadas.", 400)
    if time_slot not in set(PUBLIC_TIME_SLOTS + BOOKING_TIME_SLOTS):
        return api_error("Selecciona una franja horaria disponible.", 400)
    if location not in {"studio", "exterior"}:
        return api_error("Selecciona una ubicación válida.", 400)
    if reservation_data.get("policyAccepted") is not True:
        return api_error("Debes aceptar la política de reserva y reagendamiento.", 400)

    reference = request.POST.get("reference", "").strip()
    amount_value = request.POST.get("amount", "").strip()
    sender_phone = request.POST.get("senderPhone", "").strip()
    sender_bank = request.POST.get("senderBank", "").strip()
    verification_token = "" if trusted_client else request.POST.get("verificationToken", "").strip()
    evidence = request.FILES.get("evidence")

    if not re.fullmatch(r"[0-9]{4,30}", reference):
        return api_error("La referencia debe contener únicamente números (4 a 30 dígitos).", 400)
    try:
        reported_amount = _parse_ves_amount(amount_value)
    except InvalidOperation:
        return api_error("Ingresa el monto recibido en bolívares.", 400)
    if not reported_amount.is_finite() or reported_amount <= 0 or reported_amount >= Decimal("10000000000"):
        return api_error("El monto debe ser mayor que cero y tener como máximo 2 decimales.", 400)
    if reported_amount.as_tuple().exponent < -2:
        return api_error("El monto puede tener como máximo 2 decimales.", 400)
    if not re.fullmatch(r"\+?[0-9][0-9 ()-]{5,18}", sender_phone):
        return api_error("Ingresa el teléfono desde el que hiciste el Pago Móvil.", 400)
    if not sender_bank or len(sender_bank) > 80:
        return api_error("Indica el banco desde el que hiciste el Pago Móvil.", 400)
    if not evidence:
        return api_error("Adjunta el capture o comprobante del pago.", 400)
    if evidence.size > 5 * 1024 * 1024:
        return api_error("El comprobante no puede superar 5 MB.", 413)
    if not _supported_receipt(evidence):
        return api_error("El comprobante debe ser una imagen JPG, PNG o WEBP válida.", 400)

    try:
        pricing = calculate_pricing(pricing_payload)
    except (ValueError, TypeError) as error:
        return api_error(str(error), 400)
    payment_method = request.POST.get("paymentMethod", "pago_movil")
    if payment_method not in {"pago_movil", "transferencia"}:
        return api_error("Selecciona Pago Movil o Transferencia para el abono.", 400)
    try:
        result = create_appointment_with_payment_proof({
            "date": requested_date.isoformat(),
            "timeSlot": time_slot,
            "location": location,
            "locationDetail": str(reservation_data.get("locationDetail", "")).strip()[:240],
            "peopleCount": reservation_data.get("peopleCount"),
            "wardrobeChanges": reservation_data.get("wardrobeChanges"),
            "creativeNote": str(reservation_data.get("creativeNote", "")).strip()[:2000],
            "policyAccepted": True,
            "client": {
                "name": name,
                "email": email,
                "phone": client_phone,
                "notificationConsent": notification_consent,
            },
        }, pricing,
            verification_token,
            reference,
            reported_amount,
            sender_phone,
            sender_bank,
            evidence,
            trusted_client=trusted_client,
            is_demo=settings.PAGO_MOVIL_DEMO,
            hold_token=request.POST.get("holdToken") or None,
            owner_key=_booking_owner_key(request),
            payment_method=payment_method,
        )
    except OperationalError:
        return api_error("La agenda esta siendo actualizada. Intenta de nuevo.", 409)
    except PermissionError as error:
        return api_error(str(error), 403)
    except ValueError as error:
        return api_error(str(error), 409)
    if not result:
        return api_error("Ese horario ya no está disponible. Elige otro antes de enviar el pago.", 409)
    payment = result["payment"]
    appointment = Appointment.objects.select_related("service", "client").get(pk=payment.appointment_id)
    return JsonResponse({
        "success": True,
        "whatsappUrl": _studio_whatsapp_link(appointment, payment),
        "demo": settings.PAGO_MOVIL_DEMO,
        "appointment": result["appointment"],
        "paymentId": str(payment.id),
        "status": payment.status,
        "payment": {
            "id": str(payment.id),
            "transactionRef": payment.transaction_ref,
            "amount": float(payment.amount_usd) if payment.amount_usd is not None else payment.amount,
            "paymentMethod": payment.payment_method,
            "status": payment.status,
            "reportedAmount": str(payment.reported_amount),
            "currency": payment.currency,
            "expectedAmountVes": str(payment.expected_amount_ves),
            "vesRateApplied": str(payment.ves_rate_applied),
            "senderPhone": payment.sender_phone,
            "senderBank": payment.sender_bank,
            "evidenceAvailable": bool(payment.evidence),
            "reviewNote": payment.review_note,
            "createdAt": payment.created_at.isoformat(),
            "reviewedAt": payment.reviewed_at.isoformat() if payment.reviewed_at else None,
        },
    }, status=201)


@require_POST
@admin_required
def review_payment_submission(request, payment_id):
    payload = json_payload(request) or {}
    decision = payload.get("decision")
    if decision not in {"approve", "reject"}:
        return api_error("La decisión debe ser approve o reject.", 400)
    try:
        payment = review_payment(payment_id, decision, str(payload.get("note", "")))
    except ValueError as error:
        return api_error(str(error), 409)
    if not payment:
        return api_error("Comprobante no encontrado.", 404)
    appointment = payment.appointment
    link = ""
    if decision == "approve" and not appointment.is_demo:
        try:
            link = WhatsAppMessageBuilder.link(appointment.client.telefono_whatsapp or appointment.client.phone,
                                              WhatsAppMessageBuilder.confirmation(appointment))
        except ValueError:
            pass
    return JsonResponse({"success": True, "paymentId": str(payment.id), "status": payment.status, "whatsappUrl": link})


@csrf_protect
@require_POST
@admin_required
def receive_cash_payment(request, payment_id):
    payload = json_payload(request) or {}
    currency = payload.get("currency")
    if currency != "USD":
        return api_error("El efectivo se registra exclusivamente en USD.", 400)
    with transaction.atomic():
        payment = Payment.objects.select_for_update().select_related("appointment").filter(pk=payment_id).first()
        if not payment:
            return api_error("Pago no encontrado.", 404)
        appointment = payment.appointment
        if appointment.status not in {
            Appointment.Status.CONFIRMED,
            Appointment.Status.CONFIRMED_FEMININE,
            Appointment.Status.IN_SESSION,
        }:
            return api_error("Solo puedes registrar el pago de una sesión confirmada.", 409)
        if payment.status != Payment.Status.CASH_PENDING:
            return api_error("Este pago ya fue registrado o no corresponde a efectivo.", 409)

        received_amount = Decimal(payment.amount_usd if payment.amount_usd is not None else payment.amount)
        payment.received_currency = currency
        payment.received_amount = received_amount
        payment.amount_usd = received_amount
        payment.verified = True
        payment.status = Payment.Status.CASH_PAID
        payment.reviewed_at = timezone.now()
        payment.save(update_fields=[
            "received_currency", "received_amount", "amount_usd", "verified", "status", "reviewed_at",
        ])
        AppointmentAuditLog.objects.create(
            appointment=appointment,
            actor=request.user,
            action="payment",
            summary=f"Pago en efectivo recibido en {currency}.",
            details={"currency": currency, "receivedAmount": str(received_amount)},
        )
    return JsonResponse({
        "success": True,
        "paymentId": str(payment.id),
        "status": payment.status,
        "receivedCurrency": currency,
        "receivedAmount": str(received_amount),
        "amountUsd": str(received_amount),
    })


@require_GET
@admin_required
def payment_evidence(request, payment_id):
    payment = Payment.objects.filter(pk=payment_id).first()
    if not payment or not payment.evidence:
        return api_error("Comprobante no encontrado.", 404)
    content_type = mimetypes.guess_type(payment.evidence.name)[0] or "application/octet-stream"
    response = FileResponse(payment.evidence.open("rb"), content_type=content_type)
    response["Cache-Control"] = "private, no-store"
    response["Content-Disposition"] = "inline"
    return response


