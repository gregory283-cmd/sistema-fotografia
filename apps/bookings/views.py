import json
import mimetypes
import re
from decimal import Decimal, InvalidOperation
from datetime import datetime, timedelta

from django.conf import settings
from django.db import transaction
from django.http import FileResponse, JsonResponse
from django.utils import timezone
from django.views.decorators.csrf import csrf_exempt, csrf_protect
from django.views.decorators.http import require_GET, require_POST

from apps.accounts.auth import admin_required
from apps.accounts.models import Client
from apps.accounts.security import consume_hourly_cache_limit, is_disposable_email
from .models import Appointment, AppointmentAuditLog, Payment
from apps.catalog.services import calculate_pricing
from apps.catalog.services import get_cop_per_usd
from apps.core.http import api_error, json_payload

from .constants import PUBLIC_TIME_SLOTS
from .services import (
    create_cash_booking,
    create_appointment_with_payment_proof,
    pago_movil_ves_rate,
    public_calendar,
    public_slots,
    review_payment,
    submit_payment_proof,
)


def _requested_hours(value):
    try:
        requested_hours = int(value)
    except (TypeError, ValueError):
        raise ValueError("La duración debe estar entre 1 y 8 horas.") from None
    if not 1 <= requested_hours <= 8:
        raise ValueError("La duración debe estar entre 1 y 8 horas.")
    return requested_hours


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
    return JsonResponse({"date": date_value, "slots": public_slots(requested_date, requested_hours)})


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
    return JsonResponse({"month": month, "days": public_calendar(month, requested_hours)})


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
            "notificationConsent": {
                "email": bool(trusted_client.email_notifications_consented_at),
                "whatsapp": bool(trusted_client.whatsapp_notifications_consented_at),
            },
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

    cop_per_usd = get_cop_per_usd()
    return JsonResponse({
        "success": True,
        "appointment": appointment,
        "totalCop": appointment["totalAmount"] * cop_per_usd,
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
        "vesPerUsd": str(ves_rate) if ves_rate else None,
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


@csrf_exempt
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
        if trusted_client and not trusted_client.phone.strip():
            return api_error("Completa tu número de WhatsApp en Mi cuenta antes de reservar.", 403)
    if trusted_client:
        notification_consent = {
            "email": bool(trusted_client.email_notifications_consented_at),
            "whatsapp": bool(trusted_client.whatsapp_notifications_consented_at),
        }
        client_data = {
            "name": trusted_client.name,
            "email": trusted_client.email,
            "phone": trusted_client.phone,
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
    if time_slot not in PUBLIC_TIME_SLOTS:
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
        )
    except PermissionError as error:
        return api_error(str(error), 403)
    except ValueError as error:
        return api_error(str(error), 409)
    if not result:
        return api_error("Ese horario ya no está disponible. Elige otro antes de enviar el pago.", 409)
    payment = result["payment"]
    return JsonResponse({
        "success": True,
        "demo": settings.PAGO_MOVIL_DEMO,
        "appointment": result["appointment"],
        "paymentId": str(payment.id),
        "status": payment.status,
        "payment": {
            "id": str(payment.id),
            "transactionRef": payment.transaction_ref,
            "amount": payment.amount,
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
    return JsonResponse({"success": True, "paymentId": str(payment.id), "status": payment.status})


@csrf_protect
@require_POST
@admin_required
def receive_cash_payment(request, payment_id):
    payload = json_payload(request) or {}
    currency = payload.get("currency")
    if currency not in {"USD", "COP"}:
        return api_error("Selecciona USD o COP.", 400)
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

        cop_rate = get_cop_per_usd()
        cop_amount = appointment.total_amount * cop_rate
        received_amount = Decimal(appointment.total_amount if currency == "USD" else cop_amount)
        payment.received_currency = currency
        payment.received_amount = received_amount
        payment.cop_rate_applied = cop_rate
        payment.amount_cop = cop_amount
        payment.status = Payment.Status.CASH_PAID
        payment.reviewed_at = timezone.now()
        payment.save(update_fields=[
            "received_currency", "received_amount", "cop_rate_applied", "amount_cop", "status", "reviewed_at",
        ])
        AppointmentAuditLog.objects.create(
            appointment=appointment,
            actor=request.user,
            action="payment",
            summary=f"Pago en efectivo recibido en {currency}.",
            details={"currency": currency, "receivedAmount": str(received_amount), "copRate": cop_rate},
        )
    return JsonResponse({
        "success": True,
        "paymentId": str(payment.id),
        "status": payment.status,
        "receivedCurrency": currency,
        "receivedAmount": str(received_amount),
        "amountCop": cop_amount,
        "copRateApplied": cop_rate,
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


