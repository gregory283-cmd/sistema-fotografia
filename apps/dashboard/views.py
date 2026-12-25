import re
from calendar import monthrange
from datetime import datetime, timedelta

from django.core.exceptions import ValidationError
from django.core.validators import validate_email
from django.db import connection, transaction
from django.db.models import Count, DecimalField, Q, Sum
from django.db.models.functions import Coalesce, ExtractMonth, ExtractYear, TruncMonth
from django.http import JsonResponse
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.csrf import csrf_protect
from django.views.decorators.http import require_GET, require_http_methods, require_POST

from apps.accounts.auth import admin_required, client_required
from apps.core.http import api_error, json_payload
from apps.bookings.models import Appointment, AppointmentAuditLog, AvailabilityBlock, BCVExchangeRate, NotificationDelivery, Payment
from apps.catalog.models import AddOn, BCVRate
from apps.bookings.constants import PUBLIC_TIME_SLOTS
from apps.bookings.services import (
    assign_staff,
    cleanup_expired_locks,
    create_staff_appointment,
    update_internal_notes,
    update_status,
)
from apps.catalog.services import calculate_pricing
from apps.catalog.services import get_cop_per_usd
from apps.galleries.models import Gallery
from apps.galleries.services import delete_gallery_files

def get_operational_counts():
    return {
        "payments_to_review": Payment.objects.filter(status=Payment.Status.REVIEW, appointment__is_demo=False).count(),
        "sessions_editing": Appointment.objects.filter(status=Appointment.Status.EDITING, is_demo=False).count(),
        "notifications_sent": NotificationDelivery.objects.filter(status=NotificationDelivery.Status.SENT, appointment__is_demo=False).count(),
        "notifications_failed": NotificationDelivery.objects.filter(status=NotificationDelivery.Status.FAILED).count(),
        "notifications_overdue": NotificationDelivery.objects.filter(status=NotificationDelivery.Status.QUEUED,
            next_attempt_at__lte=timezone.now() - timedelta(minutes=10)).count(),
    }


@require_GET
@admin_required
def kpis(request):
    confirmed_statuses = [
        Appointment.Status.CONFIRMED,
        Appointment.Status.CONFIRMED_FEMININE,
        Appointment.Status.IN_SESSION,
        Appointment.Status.EDITING,
        Appointment.Status.DELIVERED,
        Appointment.Status.COMPLETED,
    ]
    terminal_statuses = [
        Appointment.Status.CANCELLED,
        Appointment.Status.RELEASED,
        Appointment.Status.REJECTED,
        Appointment.Status.EXPIRED,
        Appointment.Status.NO_SHOW,
        Appointment.Status.COMPLETED,
    ]
    appointments = Appointment.objects.filter(is_demo=False).aggregate(
        count=Count("id"),
        confirmed=Count("id", filter=Q(status__in=confirmed_statuses)),
        pending=Count("id", filter=Q(status__in=[Appointment.Status.PENDING, Appointment.Status.PENDING_APPROVAL])),
        projected=Sum("total_amount", filter=Q(status__in=confirmed_statuses)),
        active=Count("id", filter=~Q(status__in=terminal_statuses)),
    )
    current_month = timezone.localdate().replace(day=1)
    current_index = current_month.year * 12 + current_month.month - 1
    first_index = current_index - 5
    first_year, first_zero_month = divmod(first_index, 12)
    next_year, next_zero_month = divmod(current_index + 1, 12)
    period_start = datetime(first_year, first_zero_month + 1, 1).date()
    period_end = datetime(next_year, next_zero_month + 1, 1).date()
    aware_start = timezone.make_aware(datetime.combine(period_start, datetime.min.time()))
    aware_end = timezone.make_aware(datetime.combine(period_end, datetime.min.time()))

    payment_totals = {
        (item["month"].year, item["month"].month): float(item["total"] or 0)
        for item in Payment.objects.filter(
            status__in=[Payment.Status.SUCCEEDED, Payment.Status.CASH_PAID],
            appointment__is_demo=False,
        ).filter(
            Q(reviewed_at__gte=aware_start, reviewed_at__lt=aware_end)
            | Q(reviewed_at__isnull=True, created_at__gte=aware_start, created_at__lt=aware_end)
        ).annotate(month=TruncMonth(Coalesce("reviewed_at", "created_at")))
        .values("month")
        .annotate(total=Sum(Coalesce("amount_usd", "amount", output_field=DecimalField(max_digits=14, decimal_places=2))))
    }
    appointment_totals = {
        (item["year"], item["month"]): item["total"]
        for item in Appointment.objects.filter(
            is_demo=False, date__gte=period_start, date__lt=period_end
        ).annotate(year=ExtractYear("date"), month=ExtractMonth("date"))
        .values("year", "month")
        .annotate(total=Count("id"))
    }
    monthly_income = payment_totals.get((current_month.year, current_month.month), 0)
    month_names = ["Ene", "Feb", "Mar", "Abr", "May", "Jun", "Jul", "Ago", "Sep", "Oct", "Nov", "Dic"]
    monthly_series = []
    for offset in range(5, -1, -1):
        month_index = current_index - offset
        year, zero_month = divmod(month_index, 12)
        month = zero_month + 1
        monthly_series.append({
            "month": month_names[month - 1],
            "income": payment_totals.get((year, month), 0),
            "appointments": appointment_totals.get((year, month), 0),
        })

    count = appointments["count"] or 0
    confirmed = appointments["confirmed"] or 0
    rate = BCVRate.objects.first() or BCVExchangeRate.objects.first()
    if not rate:
        try:
            from apps.catalog.services import fetch_bcv_rate

            fetch_bcv_rate()
            rate = BCVRate.get_latest_record()
        except Exception:
            rate = None
    return JsonResponse({
        "bcv": {"rate": str(rate.rate), "valueDate": rate.value_date.isoformat(), "source": rate.source} if rate else None,
        "operations": get_operational_counts(),
        "monthlyIncome": monthly_income,
        "projectedIncome": appointments["projected"] or 0,
        "activeAppointments": appointments["active"] or 0,
        "pendingAppointments": appointments["pending"] or 0,
        "conversion": round(confirmed / count * 100) if count else 0,
        "storageUsedTB": 0,
        "monthlySeries": monthly_series,
    })


@require_GET
@admin_required
def appointments(request):
    cleanup_expired_locks()
    queryset = Appointment.objects.all()
    if request.GET.get("include_demo") != "1":
        queryset = queryset.filter(is_demo=False)
    queryset = queryset.select_related("client", "service", "created_by").prefetch_related(
        "payments", "audit_events__actor", "galleries__images"
    )
    status = request.GET.get("status")
    search = request.GET.get("search", "").strip()
    if status:
        if status == "PENDIENTE":
            status = Appointment.Status.PENDING
        queryset = queryset.filter(status=status)
    if search:
        queryset = queryset.filter(
            Q(client__name__icontains=search)
            | Q(client__email__icontains=search)
            | Q(client__cedula__icontains=search)
            | Q(client__telefono_whatsapp__icontains=search)
            | Q(service__title__icontains=search)
        )
    cop_per_usd = get_cop_per_usd()
    addon_names = dict(AddOn.objects.values_list("pk", "name"))
    return JsonResponse({"items": [_appointment_payload(item, cop_per_usd, addon_names) for item in queryset]})


@require_GET
@admin_required
def availability_blocks(request):
    month = request.GET.get("month", "")
    if not re.fullmatch(r"\d{4}-\d{2}", month):
        return api_error("Indica el mes con formato YYYY-MM.", 400)
    try:
        start = datetime.strptime(f"{month}-01", "%Y-%m-%d").date()
    except ValueError:
        return api_error("El mes no es válido.", 400)
    end = start + timedelta(days=monthrange(start.year, start.month)[1])
    blocks = AvailabilityBlock.objects.filter(date__gte=start, date__lt=end).select_related("created_by")
    return JsonResponse({"items": [{
        "id": str(block.id),
        "date": block.date.isoformat(),
        "timeSlot": block.time_slot,
        "durationHours": block.duration_hours,
        "allDay": block.all_day,
        "reason": block.reason,
        "createdBy": block.created_by.get_username() if block.created_by_id else "",
    } for block in blocks]})


def _slot_minutes(value):
    parsed = datetime.strptime(value, "%H:%M")
    return parsed.hour * 60 + parsed.minute


@csrf_protect
@require_POST
@admin_required
def availability_block_create(request):
    payload = json_payload(request)
    if payload is None:
        return api_error("El cuerpo JSON no es válido.", 400)
    try:
        blocked_date = datetime.strptime(str(payload.get("date", "")), "%Y-%m-%d").date()
    except (TypeError, ValueError):
        return api_error("La fecha no es válida.", 400)
    all_day = payload.get("allDay", False)
    if not isinstance(all_day, bool):
        return api_error("El indicador de día completo no es válido.", 400)
    if all_day:
        time_slot = "00:00"
        duration_hours = 24
    else:
        try:
            time_slot = str(payload.get("timeSlot", ""))
            duration_hours = int(payload.get("durationHours", 1))
        except (TypeError, ValueError):
            return api_error("El horario o la duración no son válidos.", 400)
    if blocked_date < timezone.localdate():
        return api_error("No se pueden bloquear fechas pasadas.", 400)
    if not all_day and time_slot not in PUBLIC_TIME_SLOTS:
        return api_error("Selecciona un horario de inicio válido.", 400)
    if not all_day and not 1 <= duration_hours <= 8:
        return api_error("La duración debe estar entre 1 y 8 horas.", 400)
    reason = str(payload.get("reason", "")).strip()
    if len(reason) > 240:
        return api_error("El motivo no puede superar 240 caracteres.", 400)

    start = 0 if all_day else _slot_minutes(time_slot)
    end = 24 * 60 if all_day else start + duration_hours * 60
    with transaction.atomic():
        if connection.vendor == "postgresql":
            with connection.cursor() as cursor:
                cursor.execute("SELECT pg_advisory_xact_lock(hashtext(%s)::bigint)", [blocked_date.isoformat()])
        appointments = Appointment.objects.select_for_update().filter(
            date=blocked_date,
            status__in=[
                Appointment.Status.PENDING,
                Appointment.Status.CONFIRMED,
                Appointment.Status.IN_SESSION,
                Appointment.Status.EDITING,
                Appointment.Status.DELIVERED,
            ],
        )
        if all_day and appointments.exists():
            return api_error("No se puede cerrar el día completo porque ya tiene citas agendadas.", 409)
        if any(
            start < _slot_minutes(item.time_slot) + item.selected_hours * 60
            and _slot_minutes(item.time_slot) < end
            for item in appointments
        ):
            return api_error("Ese intervalo se cruza con una cita existente.", 409)
        blocks = AvailabilityBlock.objects.select_for_update().filter(date=blocked_date)
        if all_day and blocks.exists():
            return api_error("El día ya tiene uno o más bloqueos parciales.", 409)
        if any(
            start < (24 * 60 if item.all_day else _slot_minutes(item.time_slot) + item.duration_hours * 60)
            and (0 if item.all_day else _slot_minutes(item.time_slot)) < end
            for item in blocks
        ):
            return api_error("Ese intervalo ya está bloqueado.", 409)
        block = AvailabilityBlock.objects.create(
            date=blocked_date,
            time_slot=time_slot,
            duration_hours=duration_hours,
            all_day=all_day,
            reason=reason,
            created_by=request.user,
        )
    return JsonResponse({"block": {
        "id": str(block.id),
        "date": block.date.isoformat(),
        "timeSlot": block.time_slot,
        "durationHours": block.duration_hours,
        "allDay": block.all_day,
        "reason": block.reason,
    }}, status=201)


@csrf_protect
@require_http_methods(["DELETE"])
@admin_required
def availability_block_delete(request, block_id):
    deleted, _details = AvailabilityBlock.objects.filter(pk=block_id).delete()
    if not deleted:
        return api_error("El bloqueo no existe o ya fue eliminado.", 404)
    return JsonResponse({"success": True})


@csrf_protect
@require_POST
@admin_required
def assisted_appointment_create(request):
    payload = json_payload(request)
    if payload is None:
        return api_error("El cuerpo JSON no es válido.", 400)
    client_data = payload.get("client")
    pricing_data = payload.get("pricing")
    if not isinstance(client_data, dict) or not isinstance(pricing_data, dict):
        return api_error("Completa los datos del cliente y de la sesión.", 400)

    name = str(client_data.get("name", "")).strip()
    email = str(client_data.get("email", "")).strip().lower()
    phone = str(client_data.get("phone", "")).strip()
    notification_consent = client_data.get("notificationConsent", {})
    if not isinstance(notification_consent, dict) or any(
        type(notification_consent.get(channel, False)) is not bool
        for channel in ("email", "whatsapp")
    ):
        return api_error("Las preferencias de notificación no son válidas.", 400)
    if not 2 <= len(name) <= 120:
        return api_error("El nombre debe tener entre 2 y 120 caracteres.", 400)
    if not phone or len(phone) > 30:
        return api_error("Ingresa un teléfono de WhatsApp válido, de hasta 30 caracteres.", 400)
    try:
        validate_email(email)
    except ValidationError:
        return api_error("Ingresa un correo válido.", 400)

    try:
        requested_date = datetime.strptime(str(payload.get("date", "")), "%Y-%m-%d").date()
    except ValueError:
        return api_error("La fecha no es válida.", 400)
    if requested_date < timezone.localdate():
        return api_error("No se pueden agendar sesiones en una fecha pasada.", 400)

    time_slot = str(payload.get("timeSlot", ""))
    if time_slot not in PUBLIC_TIME_SLOTS:
        return api_error("Selecciona un horario disponible de la agenda.", 400)
    location = payload.get("location", Appointment.Location.STUDIO)
    if location not in Appointment.Location.values:
        return api_error("La ubicación seleccionada no es válida.", 400)
    try:
        pricing = calculate_pricing(pricing_data)
    except (ValueError, TypeError) as error:
        return api_error(str(error), 400)

    appointment = create_staff_appointment({
        "date": requested_date.isoformat(),
        "timeSlot": time_slot,
        "location": location,
        "client": {
            "name": name,
            "email": email,
            "phone": phone,
            "notificationConsent": {
                "email": notification_consent.get("email", False),
                "whatsapp": notification_consent.get("whatsapp", False),
            },
        },
        "internalNotes": str(payload.get("internalNotes", "")),
    }, pricing, request.user)
    if not appointment:
        return api_error("Ese horario se acaba de ocupar. Actualiza la agenda y elige otro.", 409)
    return JsonResponse({"appointment": appointment}, status=201)


@require_GET
@client_required
def client_dashboard(request):
    client = request.client_account
    now = timezone.now()
    appointments = Appointment.objects.filter(client=client).select_related("service").prefetch_related(
        "payments", "galleries__images"
    )
    items = []
    for appointment in appointments:
        galleries = []
        for gallery in appointment.galleries.all():
            gallery_active = gallery.status == Gallery.Status.ACTIVE and (
                not gallery.expires_at or gallery.expires_at > now
            )
            galleries.append({
                "id": str(gallery.id),
                "title": gallery.title or appointment.service.title,
                "appointmentId": str(appointment.id),
                "status": gallery.status,
                "statusLabel": "Disponible" if gallery_active else "Expirada",
                "expiresAt": gallery.expires_at.isoformat() if gallery.expires_at else None,
                "createdAt": gallery.created_at.isoformat(),
                "date": appointment.date.isoformat(),
                "service": appointment.service.title,
                "isDemo": appointment.is_demo,
                "photos": [{
                    "id": str(image.id),
                    "url": reverse("gallery-photo", kwargs={"gallery_id": gallery.id, "image_id": image.id}),
                    "thumbnailUrl": f"{reverse('gallery-photo', kwargs={'gallery_id': gallery.id, 'image_id': image.id})}?variant=thumbnail",
                    "downloadUrl": f"{reverse('gallery-photo', kwargs={'gallery_id': gallery.id, 'image_id': image.id})}?download=1",
                } for image in gallery.images.all()] if gallery_active else [],
            })
        items.append({
            "id": str(appointment.id),
            "isDemo": appointment.is_demo,
            "date": appointment.date.isoformat(),
            "timeSlot": appointment.time_slot,
            "service": appointment.service.title,
            "durationHours": appointment.selected_hours,
            "location": appointment.get_location_display(),
            "status": appointment.status,
            "statusLabel": appointment.get_status_display(),
            "totalAmount": appointment.total_amount,
            "depositAmount": float(appointment.deposit_usd) if appointment.deposit_usd is not None else appointment.deposit_amount,
            "balanceDue": float(appointment.balance_due_usd) if appointment.balance_due_usd is not None else appointment.balance_due,
            "payments": [{
                "id": str(payment.id),
                "status": payment.status,
                "statusLabel": payment.get_status_display(),
                "reportedAmount": str(payment.reported_amount) if payment.reported_amount is not None else None,
                "currency": payment.currency,
                "expectedAmountVes": str(payment.expected_amount_ves) if payment.expected_amount_ves is not None else None,
                "vesRateApplied": str(payment.ves_rate_applied) if payment.ves_rate_applied is not None else None,
                "transactionRef": payment.transaction_ref,
                "reviewNote": payment.review_note,
                "createdAt": payment.created_at.isoformat(),
            } for payment in appointment.payments.all()],
            "galleries": galleries,
        })
    manual_galleries = []
    for gallery in client.galleries.filter(appointment__isnull=True).prefetch_related("images"):
        gallery_active = gallery.status == Gallery.Status.ACTIVE and (
            not gallery.expires_at or gallery.expires_at > now
        )
        manual_galleries.append({
            "id": str(gallery.id),
            "title": gallery.title or "Álbum privado",
            "appointmentId": None,
            "status": gallery.status,
            "statusLabel": "Disponible" if gallery_active else "Expirada",
            "expiresAt": gallery.expires_at.isoformat() if gallery.expires_at else None,
            "createdAt": gallery.created_at.isoformat(),
            "date": gallery.created_at.date().isoformat(),
            "service": gallery.title or "Álbum privado",
            "isDemo": False,
            "photos": [{
                "id": str(image.id),
                "url": reverse("gallery-photo", kwargs={"gallery_id": gallery.id, "image_id": image.id}),
                "thumbnailUrl": f"{reverse('gallery-photo', kwargs={'gallery_id': gallery.id, 'image_id': image.id})}?variant=thumbnail",
                "downloadUrl": f"{reverse('gallery-photo', kwargs={'gallery_id': gallery.id, 'image_id': image.id})}?download=1",
            } for image in gallery.images.all()] if gallery_active else [],
        })

    return JsonResponse({
        "client": {"name": client.name, "email": client.email, "phone": client.phone},
        "notificationPreferences": {
            "email": bool(client.email_notifications_consented_at) or not client.notification_preferences_updated_at,
            "whatsapp": bool(client.whatsapp_notifications_consented_at) or not client.notification_preferences_updated_at,
        },
        "appointments": items,
        "manualGalleries": manual_galleries,
    })


@csrf_protect
@require_http_methods(["DELETE"])
@client_required
def client_demo_data_delete(request):
    with transaction.atomic():
        appointments = list(
            Appointment.objects.select_for_update()
            .filter(client=request.client_account, is_demo=True)
            .prefetch_related("galleries__images")
        )
        gallery_count = sum(appointment.galleries.count() for appointment in appointments)
        image_count = sum(
            gallery.images.count()
            for appointment in appointments
            for gallery in appointment.galleries.all()
        )
        for appointment in appointments:
            for gallery in appointment.galleries.all():
                delete_gallery_files(gallery)
            appointment.delete()
    return JsonResponse({
        "success": True,
        "deletedAppointments": len(appointments),
        "deletedGalleries": gallery_count,
        "deletedImages": image_count,
    })


def _appointment_payload(item, cop_per_usd, addon_names):
    return {
        "id": str(item.id),
        "clientId": str(item.client_id),
        "client": {
            "name": item.client.name,
            "email": item.client.email,
            "phone": item.client.phone,
            "cedula": item.client.cedula or "",
            "whatsappPhone": item.client.telefono_whatsapp or "",
            "whatsappVerified": item.client.whatsapp_verificado,
            "strikes": item.client.strikes_inasistencia,
            "bookingBlocked": item.client.bloqueado_reservas,
            "pictureUrl": item.client.google_picture_url,
        },
        "serviceId": item.service_id,
        "serviceName": item.service.title,
        "date": item.date.isoformat(),
        "timeSlot": item.time_slot,
        "selectedHours": item.selected_hours,
        "location": item.location,
        "locationDetail": item.location_detail,
        "peopleCount": item.people_count,
        "wardrobeChanges": item.wardrobe_changes,
        "creativeNote": item.creative_note,
        "addonIds": item.addon_ids,
        "addonNames": [addon_names.get(addon_id, addon_id) for addon_id in item.addon_ids],
        "status": item.status,
        "totalAmount": item.total_amount,
        "totalAmountVes": str(item.deposit_ves + item.balance_due_ves) if item.deposit_ves is not None and item.balance_due_ves is not None else None,
        "depositAmount": float(item.deposit_usd) if item.deposit_usd is not None else item.deposit_amount,
        "balanceDue": float(item.balance_due_usd) if item.balance_due_usd is not None else item.balance_due,
        "expiresAt": item.expires_at.timestamp() if item.expires_at else None,
        "expiresAt": item.expires_at.timestamp() if item.expires_at else None,
        "assignedStaff": item.assigned_staff,
        "bookingSource": item.booking_source,
        "cashDueAtSession": item.cash_due_at_session,
        "createdBy": item.created_by.get_username() if item.created_by_id else None,
        "internalNotes": item.internal_notes,
        "isDemo": item.is_demo,
        "galleries": [{
            "id": str(gallery.id),
            "status": gallery.status,
            "title": gallery.title or item.service.title,
            "expiresAt": gallery.expires_at.isoformat() if gallery.expires_at else None,
            "images": [{
                "id": str(image.id),
                "sortOrder": image.sort_order,
                "thumbnailUrl": f"{reverse('gallery-photo', kwargs={'gallery_id': gallery.id, 'image_id': image.id})}?variant=thumbnail",
                "downloadUrl": f"{reverse('gallery-photo', kwargs={'gallery_id': gallery.id, 'image_id': image.id})}?download=1",
            } for image in gallery.images.all()],
        } for gallery in item.galleries.all()],
        "history": [{
            "action": event.action,
            "summary": event.summary,
            "actor": event.actor.get_full_name() or event.actor.get_username() if event.actor else "Sistema",
            "createdAt": event.created_at.isoformat(),
            "details": event.details,
        } for event in item.audit_events.all()],
        "payments": [{
            "id": str(payment.id),
            "transactionRef": payment.transaction_ref,
            "amount": float(payment.amount_usd) if payment.amount_usd is not None else payment.amount,
            "paymentMethod": payment.payment_method,
            "status": payment.status,
            "reportedAmount": str(payment.reported_amount) if payment.reported_amount is not None else None,
            "currency": payment.currency,
            "expectedAmountVes": str(payment.expected_amount_ves) if payment.expected_amount_ves is not None else None,
            "vesRateApplied": str(payment.ves_rate_applied) if payment.ves_rate_applied is not None else None,
            "senderPhone": payment.sender_phone,
            "senderBank": payment.sender_bank,
            "evidenceAvailable": bool(payment.evidence),
            "reviewNote": payment.review_note,
            "receivedAmount": str(payment.received_amount) if payment.received_amount is not None else None,
            "receivedCurrency": payment.received_currency,
            "amountUsd": str(payment.amount_usd) if payment.amount_usd is not None else str(payment.amount),
            "amountVes": str(payment.amount_ves) if payment.amount_ves is not None else None,
            "createdAt": payment.created_at.isoformat(),
            "reviewedAt": payment.reviewed_at.isoformat() if payment.reviewed_at else None,
        } for payment in item.payments.all()],
    }


@require_http_methods(["PATCH"])
@admin_required
def appointment_status(request, appointment_id):
    payload = json_payload(request) or {}
    status = payload.get("status")
    if status == "PENDIENTE":
        status = Appointment.Status.PENDING
    valid_statuses = {choice for choice, _label in Appointment.Status.choices}
    if status not in valid_statuses:
        return api_error("Estado no válido.", 400)
    appointment = Appointment.objects.filter(pk=appointment_id).first()
    if not appointment:
        return api_error("Reserva no encontrada.", 404)
    if status == Appointment.Status.PENDING_APPROVAL and appointment.status != Appointment.Status.PENDING_APPROVAL:
        return api_error("Solo una nueva solicitud puede estar pendiente de aprobación.", 409)
    if status == Appointment.Status.REJECTED and appointment.status != Appointment.Status.PENDING_APPROVAL:
        return api_error("Solo puedes rechazar una solicitud pendiente de aprobación.", 409)
    if appointment.status == Appointment.Status.PENDING_APPROVAL and status not in {
        Appointment.Status.CONFIRMED,
        Appointment.Status.REJECTED,
        Appointment.Status.CANCELLED,
    }:
        return api_error("Una solicitud pendiente debe aprobarse o rechazarse antes de continuar.", 409)
    try:
        appointment = update_status(appointment_id, status, actor=request.user)
    except ValueError as error:
        return api_error(str(error), 409)
    if not appointment:
        return api_error("La franja horaria seleccionada ya no está disponible.", 409)
    return JsonResponse({"appointment": appointment})


@require_POST
@admin_required
def appointment_assign(request, appointment_id):
    payload = json_payload(request) or {}
    if not Appointment.objects.filter(pk=appointment_id).exists():
        return api_error("Reserva no encontrada.", 404)
    appointment = assign_staff(appointment_id, payload, actor=request.user)
    return JsonResponse({"appointment": appointment})

@csrf_protect
@require_http_methods(["PATCH"])
@admin_required
def appointment_notes(request, appointment_id):
    payload = json_payload(request)
    if payload is None or not isinstance(payload.get("notes"), str):
        return api_error("La nota interna no es válida.", 400)
    if len(payload["notes"]) > 2000:
        return api_error("La nota interna no puede superar 2000 caracteres.", 400)
    appointment = update_internal_notes(appointment_id, payload["notes"], actor=request.user)
    if not appointment:
        return api_error("Reserva no encontrada.", 404)
    return JsonResponse({"appointment": appointment})
    return JsonResponse({"appointment": appointment})