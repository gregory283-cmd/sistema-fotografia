import base64
import calendar
import hashlib
import re
import uuid
from datetime import date, datetime, timedelta
from decimal import Decimal, InvalidOperation, ROUND_HALF_EVEN
from io import BytesIO

import qrcode
from django.conf import settings
from django.db import IntegrityError, connection, transaction
from django.db.models import Q
from django.utils import timezone

from apps.accounts.models import Client, CodigoVerificacionWhatsApp, EmailVerification
from apps.catalog.models import BCVRate, PortfolioSettings, Service
from apps.catalog.services import get_booking_amounts

from .constants import BOOKING_TIME_SLOTS, PUBLIC_TIME_SLOTS
from .models import (
    ACTIVE_STATUSES,
    Appointment,
    AppointmentAuditLog,
    AvailabilityBlock,
    BookingSlotHold,
    BCVExchangeRate,
    NotificationDelivery,
    Payment,
    SlotLock,
    StaffAssignment,
)
from .notifications import (
    cancel_pending_reminders,
    enqueue_notification,
    enqueue_studio_booking_alert,
    schedule_appointment_reminders,
    schedule_deposit_reminder,
)


def generar_qr_pago_movil(banco, telefono, cedula, monto_ves, titular):
    bank_match = re.match(r"^\s*(\d{4})(?:\D|$)", str(banco))
    phone = re.sub(r"\D", "", str(telefono))
    identity = re.sub(r"[^A-Za-z0-9]", "", str(cedula)).upper()
    holder = str(titular).strip()
    try:
        amount = Decimal(str(monto_ves))
        if not amount.is_finite() or amount <= 0:
            raise ValueError("El monto debe ser positivo.")
        amount = amount.quantize(Decimal("0.01"))
        if amount <= 0:
            raise ValueError("El monto debe ser positivo.")
    except (InvalidOperation, TypeError) as error:
        raise ValueError("Monto de Pago Móvil inválido.") from error
    if (not bank_match or not re.fullmatch(r"\d{7,15}", phone)
            or not re.fullmatch(r"[VEJG]?\d{6,10}", identity)
            or not holder or len(holder) > 120 or ";" in holder or "\n" in holder or "\r" in holder):
        raise ValueError("Datos de Pago Móvil incompletos o inválidos.")
    payload = f"PAGOMOVIL;{bank_match.group(1)};{phone};{identity};{amount:.2f};{holder}"
    image = qrcode.make(payload)
    output = BytesIO()
    image.save(output, format="PNG")
    return "data:image/png;base64," + base64.b64encode(output.getvalue()).decode("ascii")


def _record_appointment_event(appointment, action, summary, actor=None, details=None):
    return AppointmentAuditLog.objects.create(
        appointment=appointment,
        actor=actor,
        action=action,
        summary=summary[:240],
        details=details or {},
    )


def pago_movil_ves_rate():
    catalog_rate = BCVRate.get_current_rate()
    if catalog_rate:
        return catalog_rate
    current_rate = BCVExchangeRate.objects.first()
    if current_rate:
        if current_rate.value_date < timezone.localdate() - timedelta(days=10):
            return None
        return current_rate.rate
    try:
        rate = Decimal(str(settings.PAGO_MOVIL_VES_PER_USD))
    except (AttributeError, InvalidOperation, TypeError, ValueError):
        return None
    return rate if rate.is_finite() and rate > 0 else None


def _block_conflicts(day, start, end):
    buffer_minutes = get_booking_buffer_minutes()
    for block in AvailabilityBlock.objects.filter(date=day):
        block_start = 0 if block.all_day else _minutes_from_time(block.time_slot)
        block_end = 24 * 60 if block.all_day else block_start + block.duration_hours * 60
        if start < block_end + buffer_minutes and block_start - buffer_minutes < end:
            return True
    return False


def _minutes_from_time(value):
    hour, minute = map(int, value.split(":"))
    return hour * 60 + minute


def _time_from_minutes(value):
    return f"{(value // 60) % 24:02d}:{value % 60:02d}"


def _slot_start_datetime(day, time_slot):
    slot_time = datetime.strptime(time_slot, "%H:%M").time()
    return timezone.make_aware(datetime.combine(day, slot_time))


def get_booking_buffer_minutes():
    record = PortfolioSettings.objects.filter(pk=1).only("booking_buffer_minutes").first()
    return record.booking_buffer_minutes if record else 0


def _public_day(day, appointments, requested_hours, availability_blocks=(), buffer_minutes=0, time_slots=None):
    buffer_minutes = max(0, int(buffer_minutes))
    ranges = []
    for appointment in appointments:
        start = _minutes_from_time(appointment["time_slot"])
        end = start + appointment["selected_hours"] * 60
        ranges.append({
            "start": start,
            "end": end,
            "from": appointment["time_slot"],
            "to": _time_from_minutes(end),
            "status": "Bloqueado" if appointment["status"] in {
                Appointment.Status.PENDING,
                Appointment.Status.PENDING_APPROVAL,
            } else "Reservado",
        })
    for block in availability_blocks:
        all_day = block.get("all_day", False)
        start = 0 if all_day else _minutes_from_time(block["time_slot"])
        end = 24 * 60 if all_day else start + block["duration_hours"] * 60
        ranges.append({
            "start": start,
            "end": end,
            "from": "Todo el día" if all_day else block["time_slot"],
            "to": "Todo el día" if all_day else _time_from_minutes(end),
            "status": "Cerrado",
        })

    slots = []
    for time_slot in time_slots if time_slots is not None else PUBLIC_TIME_SLOTS:
        start = _minutes_from_time(time_slot)
        end = start + requested_hours * 60
        conflicts = [
            item for item in ranges
            if start < item["end"] + buffer_minutes
            and item["start"] - buffer_minutes < end
        ]
        status = "Disponible"
        if conflicts:
            status = "Bloqueado" if any(item["status"] == "Bloqueado" for item in conflicts) else (
                "Cerrado" if any(item["status"] == "Cerrado" for item in conflicts) else "Ocupado"
            )
        slots.append({"timeSlot": time_slot, "status": status, "available": not conflicts})

    available_count = sum(item["available"] for item in slots)
    fully_closed = all(slot["status"] == "Cerrado" for slot in slots)
    status = "Disponible" if available_count == len(slots) else (
        "Cerrado" if fully_closed else "Limitado" if available_count else "Completo"
    )
    return {
        "date": day.isoformat(),
        "status": status,
        "availableCount": available_count,
        "slots": slots,
        "occupiedRanges": [{"from": item["from"], "to": item["to"], "status": item["status"]} for item in ranges],
    }


def cleanup_expired_locks():
    now = timezone.now()
    with transaction.atomic():
        expired_appointments = Appointment.objects.select_for_update().select_related("client", "service").filter(
            status__in=[Appointment.Status.PENDING, Appointment.Status.PENDING_APPROVAL],
            expires_at__lte=now,
        )
        for appointment in expired_appointments:
            previous_expiry = appointment.expires_at.isoformat() if appointment.expires_at else ""
            previous_status = appointment.status
            appointment.status = (
                Appointment.Status.EXPIRED
                if previous_status == Appointment.Status.PENDING_APPROVAL
                else Appointment.Status.CANCELLED
            )
            appointment.expires_at = None
            appointment.save(update_fields=["status", "expires_at"])
            NotificationDelivery.objects.filter(
                appointment=appointment,
                status=NotificationDelivery.Status.QUEUED,
            ).update(status=NotificationDelivery.Status.CANCELLED, last_error="La reserva venció.")
            _record_appointment_event(appointment, "status", "La solicitud venció y se liberó el horario.")
            enqueue_notification(
                appointment,
                "booking_cancelled",
                f"appointment-expired:{appointment.pk}:{previous_expiry}",
            )
        SlotLock.objects.filter(expires_at__lte=now).delete()


def _active_hold_rows(start, end):
    return [{"date": hold.date, "time_slot": hold.time_slot, "selected_hours": hold.selected_hours,
             "status": Appointment.Status.PENDING}
            for hold in BookingSlotHold.objects.filter(date__gte=start, date__lt=end, expires_at__gt=timezone.now())]


def _lock_booking_day(day):
    if connection.vendor == "postgresql":
        with connection.cursor() as cursor:
            cursor.execute("SELECT pg_try_advisory_xact_lock(hashtext(%s)::bigint)", [day.isoformat()])
            if not cursor.fetchone()[0]:
                raise ValueError("La agenda esta siendo actualizada. Intenta de nuevo.")


@transaction.atomic
def reserve_booking_slot(day, time_slot, pricing, owner_key, rate):
    _lock_booking_day(day)
    BookingSlotHold.objects.filter(expires_at__lte=timezone.now()).delete()
    start = _minutes_from_time(time_slot)
    end = start + pricing["selectedHours"] * 60
    buffer_minutes = get_booking_buffer_minutes()
    active = list(Appointment.objects.filter(date=day, status__in=ACTIVE_STATUSES, is_demo=False).select_for_update(nowait=True))
    holds = list(BookingSlotHold.objects.filter(date=day, expires_at__gt=timezone.now()).select_for_update(nowait=True))
    occupied = active + [hold for hold in holds if hold.owner_key != owner_key]
    if _block_conflicts(day, start, end) or any(
        start < _minutes_from_time(item.time_slot) + item.selected_hours * 60 + buffer_minutes
        and _minutes_from_time(item.time_slot) - buffer_minutes < end for item in occupied
    ):
        raise ValueError("Ese horario ya no esta disponible. Elige otro antes de realizar el pago.")
    existing = next((hold for hold in holds if hold.owner_key == owner_key and hold.time_slot == time_slot
                     and hold.selected_hours == pricing["selectedHours"] and hold.pricing == pricing), None)
    if existing:
        return existing
    BookingSlotHold.objects.filter(owner_key=owner_key).delete()
    return BookingSlotHold.objects.create(owner_key=owner_key, date=day, time_slot=time_slot,
                                         selected_hours=pricing["selectedHours"], pricing=pricing, bcv_rate=rate,
                                         expires_at=timezone.now() + timedelta(minutes=15))


def public_slots(day, requested_hours=2, booking_schedule=False):
    cleanup_expired_locks()
    rows = list(Appointment.objects.filter(
        date=day,
        status__in=ACTIVE_STATUSES,
        is_demo=False,
    ).values("time_slot", "selected_hours", "status"))
    rows.extend(_active_hold_rows(day, day + timedelta(days=1)))
    blocks = list(AvailabilityBlock.objects.filter(date=day).values("time_slot", "duration_hours", "all_day"))
    slots = _public_day(day, rows, requested_hours, blocks, get_booking_buffer_minutes(),
                        BOOKING_TIME_SLOTS if booking_schedule else None)["slots"]
    minimum_start = timezone.now() + timedelta(hours=24)
    for slot in slots:
        if _slot_start_datetime(day, slot["timeSlot"]) < minimum_start:
            slot.update(status="Cerrado", available=False)
    return slots


def public_calendar(month, requested_hours=2, booking_schedule=False):
    cleanup_expired_locks()
    start = datetime.strptime(f"{month}-01", "%Y-%m-%d").date()
    day_count = calendar.monthrange(start.year, start.month)[1]
    end = start + timedelta(days=day_count)
    appointments = Appointment.objects.filter(
        date__gte=start,
        date__lt=end,
        status__in=ACTIVE_STATUSES,
        is_demo=False,
    ).values("date", "time_slot", "selected_hours", "status")
    availability_blocks = AvailabilityBlock.objects.filter(date__gte=start, date__lt=end).values(
        "date", "time_slot", "duration_hours", "all_day"
    )
    by_date = {}
    for appointment in appointments:
        by_date.setdefault(appointment["date"], []).append(appointment)
    for hold in _active_hold_rows(start, end):
        by_date.setdefault(hold["date"], []).append(hold)

    blocks_by_date = {}
    for block in availability_blocks:
        blocks_by_date.setdefault(block["date"], []).append(block)

    today = timezone.localdate()
    minimum_start = timezone.now() + timedelta(hours=24)
    buffer_minutes = get_booking_buffer_minutes()
    days = []
    for offset in range(day_count):
        current = start + timedelta(days=offset)
        day = _public_day(
            current,
            by_date.get(current, []),
            requested_hours,
            blocks_by_date.get(current, []),
            buffer_minutes,
            BOOKING_TIME_SLOTS if booking_schedule else None,
        )
        if current < today:
            day["status"] = "Cerrado"
            day["availableCount"] = 0
            for slot in day["slots"]:
                slot.update(status="Cerrado", available=False)
        else:
            original_status = day["status"]
            for slot in day["slots"]:
                if _slot_start_datetime(current, slot["timeSlot"]) < minimum_start:
                    slot.update(status="Cerrado", available=False)
            day["availableCount"] = sum(slot["available"] for slot in day["slots"])
            day["status"] = "Disponible" if day["availableCount"] == len(day["slots"]) else (
                "Limitado" if day["availableCount"] else "Cerrado" if original_status == "Cerrado" else "Completo"
            )
        days.append(day)
    return days


def serialize_appointment(appointment):
    from apps.accounts.services.whatsapp_service import WhatsAppMessageBuilder

    links = {}
    if not appointment.is_demo:
        try:
            phone = appointment.client.telefono_whatsapp or appointment.client.phone
            links["reminder"] = WhatsAppMessageBuilder.link(phone, WhatsAppMessageBuilder.reminder(appointment))
            if appointment.deposit_paid_at:
                links["confirmation"] = WhatsAppMessageBuilder.link(phone, WhatsAppMessageBuilder.confirmation(appointment))
        except ValueError:
            pass
    return {
        "whatsappLinks": links,
        "totalUsd": str(appointment.total_usd) if appointment.total_usd is not None else None,
        "depositUsd": str(appointment.deposit_usd) if appointment.deposit_usd is not None else None,
        "balanceDueUsd": str(appointment.balance_due_usd) if appointment.balance_due_usd is not None else None,
        "depositVes": str(appointment.deposit_ves) if appointment.deposit_ves is not None else None,
        "balanceDueVes": str(appointment.balance_due_ves) if appointment.balance_due_ves is not None else None,
        "bcvRate": str(appointment.bcv_rate) if appointment.bcv_rate is not None else None,
        "id": str(appointment.id),
        "clientId": str(appointment.client_id),
        "client": {
            "name": appointment.client.name,
            "email": appointment.client.email,
            "phone": appointment.client.phone,
            "cedula": appointment.client.cedula or "",
            "whatsappPhone": appointment.client.telefono_whatsapp or "",
            "whatsappVerified": appointment.client.whatsapp_verificado,
            "strikes": appointment.client.strikes_inasistencia,
            "bookingBlocked": appointment.client.bloqueado_reservas,
        },
        "serviceId": appointment.service_id,
        "serviceName": appointment.service.title,
        "date": appointment.date.isoformat(),
        "timeSlot": appointment.time_slot,
        "selectedHours": appointment.selected_hours,
        "location": appointment.location,
        "locationDetail": appointment.location_detail,
        "peopleCount": appointment.people_count,
        "wardrobeChanges": appointment.wardrobe_changes,
        "creativeNote": appointment.creative_note,
        "policyAccepted": appointment.policy_accepted,
        "addonIds": appointment.addon_ids,
        "status": appointment.status,
        "totalAmount": appointment.total_amount,
        "depositAmount": float(appointment.deposit_usd) if appointment.deposit_usd is not None else appointment.deposit_amount,
        "balanceDue": float(appointment.balance_due_usd) if appointment.balance_due_usd is not None else appointment.balance_due,
        "isDemo": appointment.is_demo,
        "expiresAt": appointment.expires_at.timestamp() if appointment.expires_at else None,
        "assignedStaff": appointment.assigned_staff,
        "bookingSource": appointment.booking_source,
        "cashDueAtSession": appointment.cash_due_at_session,
        "createdBy": appointment.created_by.get_username() if appointment.created_by_id else None,
        "internalNotes": appointment.internal_notes,
    }


@transaction.atomic
def create_appointment(
    payload, pricing, created_by=None, booking_source=Appointment.BookingSource.PUBLIC, is_demo=False,
    confirm_immediately=False, pending_approval=False, hold=None,
):
    cleanup_expired_locks()
    requested_date = date.fromisoformat(payload["date"])
    _lock_booking_day(requested_date)

    active = Appointment.objects.filter(
        date=requested_date,
        status__in=ACTIVE_STATUSES,
        is_demo=False,
    ).select_for_update(nowait=True)
    holds = BookingSlotHold.objects.filter(date=requested_date, expires_at__gt=timezone.now()).select_for_update(nowait=True)
    if hold:
        holds = holds.exclude(pk=hold.pk)
    active = list(active) + list(holds)
    candidate_start = _minutes_from_time(payload["timeSlot"])
    candidate_end = candidate_start + pricing["selectedHours"] * 60
    buffer_minutes = get_booking_buffer_minutes()
    if _block_conflicts(requested_date, candidate_start, candidate_end):
        return None
    if any(
        candidate_start < _minutes_from_time(item.time_slot) + item.selected_hours * 60 + buffer_minutes
        and _minutes_from_time(item.time_slot) - buffer_minutes < candidate_end
        for item in active
    ):
        return None

    client_data = payload["client"]
    email = client_data["email"].strip().lower()
    cedula = str(client_data.get("cedula", "")).strip().upper() or None
    whatsapp_phone = str(client_data.get("whatsappPhone", "")).strip() or None
    notification_consent = client_data.get("notificationConsent", {})
    consented_at = timezone.now()
    email_consent = notification_consent.get("email") is True if isinstance(notification_consent, dict) else False
    whatsapp_consent = notification_consent.get("whatsapp") is True if isinstance(notification_consent, dict) else False
    client = Client.objects.filter(email=email).first()
    identity_filter = Q()
    if cedula:
        identity_filter |= Q(cedula=cedula)
    if whatsapp_phone:
        identity_filter |= Q(telefono_whatsapp=whatsapp_phone)
    identity_matches = Client.objects.filter(identity_filter) if cedula or whatsapp_phone else Client.objects.none()
    if client and identity_matches.exclude(pk=client.pk).exists():
        raise ValueError("La cédula o el WhatsApp ya está asociado a otra cuenta.")
    if not client and identity_matches.exists():
        raise ValueError("La cédula o el WhatsApp ya está asociado a otra cuenta.")
    if client and (
        (client.cedula and cedula and client.cedula != cedula)
        or (client.telefono_whatsapp and whatsapp_phone and client.telefono_whatsapp != whatsapp_phone)
    ):
        raise ValueError("La cédula o el WhatsApp no coincide con los datos de esta cuenta.")
    if client:
        client.name = client_data["name"].strip()
        client.phone = client_data.get("phone", "").strip()
        if cedula:
            client.cedula = cedula
        if whatsapp_phone:
            client.telefono_whatsapp = whatsapp_phone
        if client_data.get("whatsappVerified") is True:
            client.whatsapp_verificado = True
        client.email_notifications_consented_at = consented_at if email_consent else None
        client.whatsapp_notifications_consented_at = consented_at if whatsapp_consent else None
        client.notification_preferences_updated_at = consented_at
        client.save(update_fields=[
            "name", "phone", "email_notifications_consented_at", "whatsapp_notifications_consented_at",
            "notification_preferences_updated_at",
        ])
        identity_fields = []
        if cedula:
            identity_fields.append("cedula")
        if whatsapp_phone:
            identity_fields.append("telefono_whatsapp")
        if client_data.get("whatsappVerified") is True:
            identity_fields.append("whatsapp_verificado")
        if identity_fields:
            client.save(update_fields=identity_fields)
    else:
        client = Client.objects.create(
            name=client_data["name"].strip(),
            email=email,
            phone=client_data.get("phone", "").strip(),
            cedula=cedula,
            telefono_whatsapp=whatsapp_phone,
            whatsapp_verificado=client_data.get("whatsappVerified") is True,
            email_notifications_consented_at=consented_at if email_consent else None,
            whatsapp_notifications_consented_at=consented_at if whatsapp_consent else None,
            notification_preferences_updated_at=consented_at,
        )
    if not email_consent:
        NotificationDelivery.objects.filter(
            appointment__client=client,
            channel=NotificationDelivery.Channel.EMAIL,
            status=NotificationDelivery.Status.QUEUED,
        ).update(status=NotificationDelivery.Status.CANCELLED, last_error="Consentimiento retirado.")
    if not whatsapp_consent:
        NotificationDelivery.objects.filter(
            appointment__client=client,
            channel=NotificationDelivery.Channel.WHATSAPP,
            status=NotificationDelivery.Status.QUEUED,
        ).update(status=NotificationDelivery.Status.CANCELLED, last_error="Consentimiento retirado.")

    service = Service.objects.get(pk=pricing["service"]["id"])
    expires_at = None if confirm_immediately else timezone.now() + timedelta(
        hours=24 if pending_approval else 0,
        minutes=0 if pending_approval else 15,
    )
    try:
        with transaction.atomic():
            appointment = Appointment.objects.create(
                client=client,
                service=service,
                date=requested_date,
                time_slot=payload["timeSlot"],
                selected_hours=pricing["selectedHours"],
                location=payload.get("location", Appointment.Location.STUDIO),
                location_detail=str(payload.get("locationDetail", "")).strip()[:240],
                people_count=payload.get("peopleCount"),
                wardrobe_changes=payload.get("wardrobeChanges"),
                creative_note=str(payload.get("creativeNote", "")).strip()[:2000],
                policy_accepted=payload.get("policyAccepted") is True,
                addon_ids=[item["id"] for item in pricing["addons"]],
                status=(
                    Appointment.Status.CONFIRMED
                    if confirm_immediately
                    else Appointment.Status.PENDING_APPROVAL
                    if pending_approval
                    else Appointment.Status.PENDING
                ),
                total_amount=pricing["total"],
                deposit_amount=0 if confirm_immediately or pending_approval else pricing["deposit"],
                balance_due=pricing["total"] if confirm_immediately or pending_approval else pricing["remainingBalance"],
                expires_at=expires_at,
                concurrency_lock_expires=hold.expires_at if hold else expires_at,
                booking_source=booking_source,
                cash_due_at_session=confirm_immediately or pending_approval,
                is_demo=is_demo,
                internal_notes="DEMO: reserva de prueba; no afecta la disponibilidad ni genera notificaciones." if is_demo else "",
                created_by=created_by,
            )
            if hold:
                hold.delete()
            if not is_demo and not confirm_immediately:
                SlotLock.objects.create(
                    date=requested_date,
                    time_slot=payload["timeSlot"],
                    appointment=appointment,
                    expires_at=expires_at,
                )
    except IntegrityError:
        return None
    summary = (
        "Solicitud pendiente de aprobación; pago total en efectivo el día de la sesión"
        if pending_approval
        else "Reserva confirmada; pago total en efectivo el día de la sesión"
        if confirm_immediately
        else "Reserva de prueba DEMO creada"
        if is_demo
        else "Cita agendada por el estudio"
        if booking_source == Appointment.BookingSource.ADMIN
        else "Reserva pública creada"
    )
    _record_appointment_event(appointment, "created", summary, actor=created_by)
    if booking_source == Appointment.BookingSource.PUBLIC and not is_demo:
        if confirm_immediately:
            enqueue_notification(appointment, "booking_confirmed", f"cash-booking:{appointment.pk}")
            schedule_appointment_reminders(appointment)
        elif pending_approval:
            enqueue_notification(appointment, "booking_received", f"booking-request:{appointment.pk}")
            enqueue_studio_booking_alert(appointment, None)
        else:
            schedule_deposit_reminder(appointment)
    return serialize_appointment(Appointment.objects.select_related("client", "service", "created_by").get(pk=appointment.pk))


@transaction.atomic
def create_staff_appointment(payload, pricing, created_by):
    appointment_payload = create_appointment(
        payload,
        pricing,
        created_by=created_by,
        booking_source=Appointment.BookingSource.ADMIN,
        confirm_immediately=True,
    )
    if not appointment_payload:
        return None

    appointment = Appointment.objects.select_for_update().get(pk=appointment_payload["id"])
    appointment.status = Appointment.Status.CONFIRMED
    appointment.expires_at = None
    appointment.internal_notes = str(payload.get("internalNotes", "")).strip()[:2000]
    appointment.save(update_fields=[
        "status", "expires_at", "internal_notes"
    ])
    SlotLock.objects.filter(appointment=appointment).delete()
    Payment.objects.get_or_create(
        appointment=appointment,
        status=Payment.Status.CASH_PENDING,
        defaults={
            "amount": appointment.total_amount,
            "payment_method": "cash",
            "currency": "USD",
        },
    )
    if appointment.internal_notes:
        _record_appointment_event(
            appointment,
            "note",
            "Nota interna agregada al agendar",
            actor=created_by,
            details={"note": appointment.internal_notes},
        )
    enqueue_notification(appointment, "booking_confirmed", f"staff-booking:{appointment.pk}")
    schedule_appointment_reminders(appointment)
    return serialize_appointment(Appointment.objects.select_related("client", "service", "created_by").get(pk=appointment.pk))


@transaction.atomic
def update_status(appointment_id, status, actor=None):
    appointment = Appointment.objects.select_for_update().filter(pk=appointment_id).first()
    if not appointment:
        return None
    previous_status = appointment.status
    previous_status_label = appointment.get_status_display()
    if status == Appointment.Status.COMPLETED:
        appointment_end = timezone.make_aware(datetime.combine(appointment.date, datetime.strptime(appointment.time_slot, "%H:%M").time()))
        if appointment_end + timedelta(hours=appointment.selected_hours) > timezone.now() or not Payment.objects.filter(
            appointment=appointment, payment_type=Payment.Type.BALANCE, verified=True, status=Payment.Status.SUCCEEDED,
        ).exists():
            raise ValueError("Registra primero el saldo del 70% y confirma que la sesion finalizo.")
    payable_workflow_statuses = {
        Appointment.Status.CONFIRMED,
        Appointment.Status.IN_SESSION,
        Appointment.Status.EDITING,
        Appointment.Status.DELIVERED,
    }
    if (
        status in payable_workflow_statuses
        and previous_status in {Appointment.Status.PENDING, Appointment.Status.PENDING_APPROVAL}
        and appointment.booking_source == Appointment.BookingSource.PUBLIC
        and not appointment.is_demo
        and not Payment.objects.filter(appointment=appointment, status=Payment.Status.SUCCEEDED).exists()
    ):
        raise ValueError("Aprueba primero el comprobante del abono.")
    if status == Appointment.Status.NO_SHOW:
        appointment_end = timezone.make_aware(datetime.combine(appointment.date, datetime.strptime(appointment.time_slot, "%H:%M").time()))
        appointment_end += timedelta(hours=appointment.selected_hours)
        if appointment_end > timezone.now():
            raise ValueError("Solo puedes marcar No-Show después de la hora de la cita.")
    if status == Appointment.Status.PENDING:
        if connection.vendor == "postgresql":
            with connection.cursor() as cursor:
                cursor.execute("SELECT pg_advisory_xact_lock(hashtext(%s)::bigint)", [appointment.date.isoformat()])
        start = _minutes_from_time(appointment.time_slot)
        end = start + appointment.selected_hours * 60
        if _block_conflicts(appointment.date, start, end):
            return None
        conflicts = Appointment.objects.filter(
            date=appointment.date,
            status__in=ACTIVE_STATUSES,
            is_demo=False,
        ).exclude(pk=appointment.pk)
        if any(start < _minutes_from_time(item.time_slot) + item.selected_hours * 60
               and _minutes_from_time(item.time_slot) < end for item in conflicts):
            return None
        appointment.expires_at = timezone.now() + timedelta(minutes=30)
        appointment.status = status
        appointment.save(update_fields=["status", "expires_at"])
        SlotLock.objects.update_or_create(
            appointment=appointment,
            defaults={"date": appointment.date, "time_slot": appointment.time_slot, "expires_at": appointment.expires_at},
        )
    else:
        appointment.status = status
        appointment.expires_at = None
        appointment.save(update_fields=["status", "expires_at"])
        SlotLock.objects.filter(appointment=appointment).delete()
    if status == Appointment.Status.NO_SHOW and previous_status != Appointment.Status.NO_SHOW:
        client = Client.objects.select_for_update().get(pk=appointment.client_id)
        client.strikes_inasistencia += 1
        client.bloqueado_reservas = client.strikes_inasistencia >= 2
        client.save(update_fields=["strikes_inasistencia", "bloqueado_reservas"])
    if previous_status != status:
        audit_event = _record_appointment_event(
            appointment,
            "status",
            f"Estado cambiado de {previous_status_label} a {appointment.get_status_display()}",
            actor=actor,
            details={"from": previous_status, "to": status},
        )
        if status == Appointment.Status.CANCELLED:
            NotificationDelivery.objects.filter(
                appointment=appointment,
                status=NotificationDelivery.Status.QUEUED,
            ).update(status=NotificationDelivery.Status.CANCELLED, last_error="La cita fue cancelada.")
        event_type = "booking_cancelled" if status == Appointment.Status.CANCELLED else "appointment_status_changed"
        enqueue_notification(
            appointment,
            event_type,
            f"appointment-status:{audit_event.pk}",
            extra={"status": appointment.get_status_display()},
        )
        if status == Appointment.Status.CONFIRMED:
            if appointment.cash_due_at_session and not Payment.objects.filter(
                appointment=appointment,
                status__in=[Payment.Status.CASH_PENDING, Payment.Status.CASH_PAID],
            ).exists():
                Payment.objects.create(
                    appointment=appointment,
                    amount=appointment.total_amount,
                    payment_method="cash",
                    currency="USD",
                    status=Payment.Status.CASH_PENDING,
                )
            schedule_appointment_reminders(appointment)
        elif status == Appointment.Status.PENDING:
            schedule_deposit_reminder(appointment)
        else:
            cancel_pending_reminders(appointment, "La sesión cambió o fue cancelada.")
    return serialize_appointment(Appointment.objects.select_related("client", "service").get(pk=appointment.pk))


@transaction.atomic
def assign_staff(appointment_id, staff, actor=None):
    appointment = Appointment.objects.select_for_update().filter(pk=appointment_id).first()
    if not appointment:
        return None
    cleaned = {key: str(staff.get(key, ""))[:120] for key in ("photographer", "assistant", "editor")}
    previous_staff = appointment.assigned_staff or {}
    StaffAssignment.objects.update_or_create(appointment=appointment, defaults=cleaned)
    appointment.assigned_staff = cleaned
    appointment.save(update_fields=["assigned_staff"])
    if cleaned != previous_staff:
        _record_appointment_event(
            appointment,
            "assignment",
            "Equipo asignado a la cita",
            actor=actor,
            details={"from": previous_staff, "to": cleaned},
        )
    return serialize_appointment(Appointment.objects.select_related("client", "service").get(pk=appointment.pk))


@transaction.atomic
def update_internal_notes(appointment_id, notes, actor=None):
    appointment = Appointment.objects.select_for_update().filter(pk=appointment_id).first()
    if not appointment:
        return None
    cleaned_notes = str(notes or "").strip()[:2000]
    previous_notes = appointment.internal_notes
    if cleaned_notes != previous_notes:
        appointment.internal_notes = cleaned_notes
        appointment.save(update_fields=["internal_notes"])
        _record_appointment_event(
            appointment,
            "note",
            "Nota interna actualizada",
            actor=actor,
            details={"from": previous_notes, "to": cleaned_notes},
        )
    return serialize_appointment(Appointment.objects.select_related("client", "service", "created_by").get(pk=appointment.pk))


@transaction.atomic
def submit_payment_proof(appointment_id, reference, reported_amount, sender_phone, sender_bank, evidence, is_demo=False,
                         held_rate=None, strict_amount=False, payment_method="pago_movil"):
    cleanup_expired_locks()
    appointment = Appointment.objects.select_for_update().filter(pk=appointment_id).first()
    if not appointment:
        raise LookupError("No encontramos esa reserva.")
    if appointment.status != Appointment.Status.PENDING:
        raise ValueError("Esta reserva ya no está esperando el abono inicial.")
    if not appointment.expires_at or appointment.expires_at <= timezone.now():
        raise ValueError("El tiempo para enviar el comprobante venció. Contacta a Eusnolia para revisar la reserva.")
    if Payment.objects.filter(appointment=appointment, status=Payment.Status.REVIEW).exists():
        raise ValueError("Ya recibimos un comprobante para esta reserva y está pendiente de revisión.")
    if Payment.objects.filter(transaction_ref=reference).exists():
        raise ValueError("Ese número de referencia ya fue enviado.")
    ves_rate = held_rate if held_rate is not None else pago_movil_ves_rate()
    if not ves_rate:
        raise ValueError("El pago en bolívares no está configurado. Contacta al estudio.")

    amounts = get_booking_amounts(appointment.total_amount, ves_rate)
    if strict_amount and reported_amount != amounts["deposit_ves"]:
        raise ValueError(f"El abono debe ser exactamente {amounts['deposit_ves']} VES.")
    payment = Payment(
        appointment=appointment,
        transaction_ref=reference,
        amount=appointment.deposit_amount,
        amount_usd=amounts["deposit_usd"],
        amount_ves=reported_amount,
        payment_method="pago_movil_demo" if is_demo else payment_method,
        reported_amount=reported_amount,
        currency="VES",
        expected_amount_ves=amounts["deposit_ves"],
        ves_rate_applied=ves_rate,
        sender_phone=sender_phone,
        sender_bank=sender_bank,
        evidence=evidence,
        status=Payment.Status.REVIEW,
        review_note="DEMO: comprobante simulado; no representa una transacción real." if is_demo else "",
    )
    try:
        with transaction.atomic():
            payment.save()
    except IntegrityError as error:
        raise ValueError("Ese número de referencia ya fue enviado.") from error

    review_expires_at = timezone.now() + timedelta(hours=48)
    appointment.expires_at = review_expires_at
    appointment.total_usd = amounts["total_usd"]
    appointment.deposit_usd = amounts["deposit_usd"]
    appointment.balance_due_usd = amounts["balance_usd"]
    appointment.bcv_rate = ves_rate
    appointment.bcv_rate_applied = ves_rate
    appointment.deposit_ves = amounts["deposit_ves"]
    appointment.balance_due_ves = amounts["balance_ves"]
    appointment.payment_method_deposit = payment_method
    appointment.payment_reference_deposit = reference
    appointment.receipt_image = payment.evidence.name
    appointment.save(update_fields=[
        "expires_at", "total_usd", "deposit_usd", "balance_due_usd", "bcv_rate", "bcv_rate_applied",
        "deposit_ves", "balance_due_ves", "payment_method_deposit",
        "payment_reference_deposit", "receipt_image",
    ])
    if not is_demo:
        SlotLock.objects.update_or_create(
            appointment=appointment,
            defaults={"date": appointment.date, "time_slot": appointment.time_slot, "expires_at": review_expires_at},
        )
    NotificationDelivery.objects.filter(
        appointment=appointment,
        event_type="deposit_due",
        status=NotificationDelivery.Status.QUEUED,
    ).update(status=NotificationDelivery.Status.CANCELLED, last_error="El comprobante ya fue enviado.")
    if not is_demo:
        enqueue_notification(appointment, "booking_received", f"payment-received:{payment.pk}")
        enqueue_studio_booking_alert(appointment, payment)
    return payment


@transaction.atomic
def create_cash_booking(reservation, pricing, verification_token, whatsapp_token="", trusted_client=None):
    verification = None
    whatsapp_verification = None
    if trusted_client:
        submitted_client = reservation.get("client", {})
        reservation = {
            **reservation,
            "client": {
                "name": trusted_client.name,
                "email": trusted_client.email,
                "phone": trusted_client.telefono_whatsapp or trusted_client.phone or submitted_client.get("phone", ""),
                "notificationConsent": {
                    "email": bool(trusted_client.email_notifications_consented_at),
                    "whatsapp": bool(trusted_client.whatsapp_notifications_consented_at),
                },
            },
        }
        reservation["client"]["cedula"] = trusted_client.cedula or submitted_client.get("cedula", "")
        reservation["client"]["whatsappPhone"] = trusted_client.telefono_whatsapp or submitted_client.get(
            "whatsappPhone", submitted_client.get("phone", "")
        )
    else:
        token = str(verification_token or "")
        if not token:
            raise PermissionError("Verifica tu correo antes de confirmar la reserva.")
        verification_hash = hashlib.sha256(token.encode()).hexdigest()
        verification = EmailVerification.objects.select_for_update().filter(
            email=reservation["client"]["email"].strip().lower(),
            verification_token_hash=verification_hash,
            verified_at__isnull=False,
            consumed_at__isnull=True,
            expires_at__gt=timezone.now(),
        ).first()
        if not verification:
            raise PermissionError("Verifica tu correo antes de confirmar la reserva.")

    client_data = reservation["client"]
    phone = str(client_data.get("whatsappPhone", client_data.get("phone", ""))).strip()
    cedula = str(client_data.get("cedula", "")).strip().upper()
    if trusted_client and trusted_client.whatsapp_verificado:
        if not trusted_client.telefono_whatsapp or not trusted_client.cedula:
            raise PermissionError("Completa y verifica tu cédula y WhatsApp en Mi cuenta antes de reservar.")
        client_data["whatsappPhone"] = trusted_client.telefono_whatsapp
        client_data["cedula"] = trusted_client.cedula
        client_data["whatsappVerified"] = True
    else:
        token_hash = hashlib.sha256(str(whatsapp_token or "").encode()).hexdigest()
        whatsapp_verification = CodigoVerificacionWhatsApp.objects.select_for_update().filter(
            telefono=phone,
            cedula=cedula,
            token_verificacion_hash=token_hash,
            verificado_en__isnull=False,
            usado=False,
            expira_en__gt=timezone.now(),
        ).first()
        if not whatsapp_verification:
            raise PermissionError("Verifica tu WhatsApp antes de solicitar la reserva.")
        client_data["whatsappPhone"] = phone
        client_data["cedula"] = cedula
        client_data["whatsappVerified"] = True

    client_query = Client.objects.select_for_update().filter(
        Q(email=client_data["email"].strip().lower())
        | Q(cedula=cedula)
        | Q(telefono_whatsapp=phone)
    )
    existing_client = client_query.first()
    if existing_client and existing_client.bloqueado_reservas:
        raise PermissionError("Esta cuenta no puede generar nuevas solicitudes de reserva. Contacta al estudio.")
    if existing_client and Appointment.objects.filter(
        client=existing_client,
        date__gte=timezone.localdate(),
        status__in=[
            Appointment.Status.PENDING_APPROVAL,
            Appointment.Status.CONFIRMED,
            Appointment.Status.CONFIRMED_FEMININE,
        ],
        is_demo=False,
    ).exists():
        raise ValueError("Ya tienes una reserva pendiente o confirmada.")

    appointment = create_appointment(reservation, pricing, pending_approval=True)
    if not appointment:
        return None
    if verification:
        verification.consumed_at = timezone.now()
        verification.save(update_fields=["consumed_at"])
    if whatsapp_verification:
        whatsapp_verification.usado = True
        whatsapp_verification.save(update_fields=["usado"])
    return appointment


@transaction.atomic
def create_appointment_with_payment_proof(
    reservation, pricing, verification_token, reference, reported_amount, sender_phone, sender_bank, evidence,
    trusted_client=None, is_demo=False, hold_token=None, owner_key="", payment_method="pago_movil",
):
    hold = None
    if hold_token and not is_demo:
        try:
            hold_token = uuid.UUID(str(hold_token))
        except (ValueError, TypeError, AttributeError) as error:
            raise ValueError("La retencion del horario no es valida.") from error
        hold = BookingSlotHold.objects.select_for_update(nowait=True).filter(
            pk=hold_token, owner_key=owner_key, date=reservation["date"], time_slot=reservation["timeSlot"],
            expires_at__gt=timezone.now(), selected_hours=pricing["selectedHours"],
        ).first()
        if not hold or hold.pricing["service"]["id"] != pricing["service"]["id"] or hold.pricing["addons"] != pricing["addons"]:
            raise ValueError("La retencion del horario vencio o cambio la sesion. Selecciona de nuevo fecha y hora.")
        pricing = hold.pricing
    verification = None
    if trusted_client:
        reservation = {
            **reservation,
            "client": {
                "name": trusted_client.name,
                "email": trusted_client.email,
                "phone": trusted_client.phone,
                "notificationConsent": {
                    "email": bool(trusted_client.email_notifications_consented_at),
                    "whatsapp": bool(trusted_client.whatsapp_notifications_consented_at),
                },
            },
        }
    else:
        verification_hash = hashlib.sha256(verification_token.encode()).hexdigest()
        verification = EmailVerification.objects.select_for_update().filter(
            email=reservation["client"]["email"].strip().lower(),
            verification_token_hash=verification_hash,
            verified_at__isnull=False,
            consumed_at__isnull=True,
            expires_at__gt=timezone.now(),
        ).first()
        if not verification:
            raise PermissionError("Verifica tu correo antes de enviar el comprobante.")

    appointment = create_appointment(reservation, pricing, is_demo=is_demo, hold=hold)
    if not appointment:
        return None
    payment = submit_payment_proof(
        appointment["id"],
        reference,
        reported_amount,
        sender_phone,
        sender_bank,
        evidence,
        is_demo=is_demo,
        held_rate=hold.bcv_rate if hold else None,
        strict_amount=bool(hold),
        payment_method=payment_method,
    )
    if verification:
        verification.consumed_at = timezone.now()
        verification.save(update_fields=["consumed_at"])
    return {"appointment": serialize_appointment(payment.appointment), "payment": payment}


@transaction.atomic
def review_payment(payment_id, decision, note=""):
    payment = Payment.objects.select_for_update().filter(pk=payment_id).first()
    if not payment:
        return None
    if payment.status != Payment.Status.REVIEW:
        raise ValueError("Este comprobante ya fue revisado.")

    appointment = Appointment.objects.select_for_update().get(pk=payment.appointment_id)
    if appointment.status != Appointment.Status.PENDING:
        raise ValueError("La reserva ya no está pendiente del abono inicial.")
    if decision == "approve" and not payment.evidence:
        raise ValueError("No se puede aprobar un pago sin comprobante adjunto.")
    if decision == "reject" and not note.strip():
        raise ValueError("Indica el motivo del rechazo para dejarlo registrado.")

    now = timezone.now()
    payment.status = Payment.Status.SUCCEEDED if decision == "approve" else Payment.Status.FAILED
    payment.review_note = note[:240]
    payment.reviewed_at = now
    payment.verified = decision == "approve"
    payment.save(update_fields=["status", "review_note", "reviewed_at", "verified"])

    if decision == "approve":
        appointment.status = Appointment.Status.CONFIRMED
        appointment.expires_at = None
        appointment.deposit_paid_at = now
        appointment.save(update_fields=["status", "expires_at", "deposit_paid_at"])
        SlotLock.objects.filter(appointment=appointment).delete()
    else:
        retry_expires_at = now + timedelta(minutes=30)
        appointment.expires_at = retry_expires_at
        appointment.save(update_fields=["expires_at"])
        if not appointment.is_demo:
            SlotLock.objects.update_or_create(
                appointment=appointment,
                defaults={"date": appointment.date, "time_slot": appointment.time_slot, "expires_at": retry_expires_at},
            )
    if not appointment.is_demo:
        enqueue_notification(
            appointment,
            "payment_approved" if decision == "approve" else "payment_rejected",
            f"payment-review:{payment.pk}:{payment.status}",
            extra={"reviewNote": payment.review_note},
        )
        if decision == "approve":
            schedule_appointment_reminders(appointment)
        else:
            schedule_deposit_reminder(appointment)
    return payment