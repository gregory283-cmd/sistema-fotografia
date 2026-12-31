import uuid
from enum import nonmember

from django.conf import settings
from django.db import models
from django.db.models import Q
from django.utils import timezone


ACTIVE_STATUSES = [
    "PENDING_DEPOSIT",
    "PENDIENTE_APROBACION",
    "CONFIRMED",
    "CONFIRMADA",
    "EN_SESION",
    "EN_EDICION",
    "ENTREGADO",
]


class Appointment(models.Model):
    class Status(models.TextChoices):
        PENDING_DEPOSIT = "PENDING_DEPOSIT", "Pendiente abono 30%"
        PENDING = nonmember("PENDING_DEPOSIT")
        PENDING_APPROVAL = "PENDIENTE_APROBACION", "Pendiente de aprobación"
        CONFIRMED = "CONFIRMED", "Abono verificado"
        CONFIRMED_FEMININE = "CONFIRMADA", "Confirmada"
        IN_SESSION = "EN_SESION", "En sesión"
        EDITING = "EN_EDICION", "En edición"
        DELIVERED = "ENTREGADO", "Entregado"
        CANCELLED = "CANCELLED", "Cancelado"
        RELEASED = "LIBERADO", "Liberado"
        REJECTED = "RECHAZADA", "Rechazada"
        EXPIRED = "EXPIRADA", "Expirada"
        NO_SHOW = "NO_SHOW", "No asistió"
        COMPLETED = "COMPLETED", "70% pagado y sesion realizada"

    Status.PENDING = Status.PENDING_DEPOSIT

    class Location(models.TextChoices):
        STUDIO = "studio", "Estudio"
        EXTERIOR = "exterior", "Exterior"

    class BookingSource(models.TextChoices):
        PUBLIC = "public", "Reserva pública"
        ADMIN = "admin", "Agendada por el estudio"

    PENDING_DEPOSIT = Status.PENDING

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    client = models.ForeignKey("accounts.Client", on_delete=models.PROTECT, related_name="appointments")
    service = models.ForeignKey("catalog.Service", on_delete=models.PROTECT, related_name="appointments")
    date = models.DateField(db_index=True)
    time_slot = models.CharField(max_length=5)
    selected_hours = models.PositiveSmallIntegerField()
    location = models.CharField(max_length=12, choices=Location.choices, default=Location.STUDIO)
    location_detail = models.CharField(max_length=240, blank=True, default="")
    people_count = models.PositiveSmallIntegerField(null=True, blank=True)
    wardrobe_changes = models.PositiveSmallIntegerField(null=True, blank=True)
    creative_note = models.TextField(blank=True, default="")
    policy_accepted = models.BooleanField(default=False)
    addon_ids = models.JSONField(default=list)
    status = models.CharField(max_length=24, choices=Status.choices, default=Status.PENDING, db_index=True)
    total_amount = models.PositiveIntegerField()
    deposit_amount = models.PositiveIntegerField()
    balance_due = models.PositiveIntegerField()
    total_usd = models.DecimalField(max_digits=12, decimal_places=2, null=True, blank=True)
    deposit_usd = models.DecimalField(max_digits=12, decimal_places=2, null=True, blank=True)
    balance_due_usd = models.DecimalField(max_digits=12, decimal_places=2, null=True, blank=True)
    bcv_rate = models.DecimalField(max_digits=12, decimal_places=4, null=True, blank=True)
    bcv_rate_applied = models.DecimalField(max_digits=10, decimal_places=4, null=True, blank=True)
    deposit_ves = models.DecimalField(max_digits=14, decimal_places=2, null=True, blank=True)
    balance_due_ves = models.DecimalField(max_digits=14, decimal_places=2, null=True, blank=True)
    payment_method_deposit = models.CharField(max_length=30, blank=True, choices=[
        ("pago_movil", "Pago Movil"), ("transferencia", "Transferencia"), ("cash", "Efectivo"),
    ])
    payment_reference_deposit = models.CharField(max_length=180, blank=True)
    receipt_image = models.ImageField(upload_to="payment-proofs/%Y/%m/", blank=True)
    deposit_paid_at = models.DateTimeField(null=True, blank=True)
    expires_at = models.DateTimeField(null=True, blank=True, db_index=True)
    concurrency_lock_expires = models.DateTimeField(null=True, blank=True)
    assigned_staff = models.JSONField(default=dict)
    booking_source = models.CharField(max_length=12, choices=BookingSource.choices, default=BookingSource.PUBLIC)
    cash_due_at_session = models.BooleanField(default=False, db_index=True)
    is_demo = models.BooleanField(default=False, db_index=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        related_name="created_appointments",
        null=True,
        blank=True,
    )
    internal_notes = models.TextField(blank=True, default="")
    created_at = models.DateTimeField(default=timezone.now, editable=False)

    class Meta:
        ordering = ["date", "time_slot"]
        indexes = [models.Index(fields=["date", "status"], name="book_date_status_idx")]
        constraints = [models.UniqueConstraint(
            fields=["date", "time_slot"],
            condition=Q(status__in=ACTIVE_STATUSES, is_demo=False),
            name="book_unique_active_slot",
        )]

    def __str__(self):
        return f"{self.date} {self.time_slot} · {self.client}"


class BookingSlotHold(models.Model):
    token = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    owner_key = models.CharField(max_length=64, db_index=True)
    date = models.DateField(db_index=True)
    time_slot = models.CharField(max_length=5)
    selected_hours = models.PositiveSmallIntegerField()
    pricing = models.JSONField(default=dict)
    bcv_rate = models.DecimalField(max_digits=10, decimal_places=4)
    expires_at = models.DateTimeField(db_index=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["date", "time_slot"], name="book_unique_prepayment_hold")]


class SlotLock(models.Model):
    date = models.DateField()
    time_slot = models.CharField(max_length=5)
    appointment = models.OneToOneField(Appointment, on_delete=models.CASCADE, related_name="slot_lock")
    expires_at = models.DateTimeField(db_index=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["date", "time_slot"], name="book_unique_slot_lock")]


class AvailabilityBlock(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    date = models.DateField(db_index=True)
    all_day = models.BooleanField(default=False)
    time_slot = models.CharField(max_length=5)
    duration_hours = models.PositiveSmallIntegerField()
    reason = models.CharField(max_length=240, blank=True, default="")
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        related_name="availability_blocks",
        null=True,
        blank=True,
    )
    created_at = models.DateTimeField(default=timezone.now, editable=False)

    class Meta:
        ordering = ["date", "time_slot"]
        indexes = [models.Index(fields=["date", "time_slot"], name="book_block_date_time_idx")]


class Payment(models.Model):
    class Type(models.TextChoices):
        DEPOSIT = "deposit_30", "Abono 30%"
        BALANCE = "balance_70", "Saldo 70%"

    class Status(models.TextChoices):
        PENDING = "pending", "Pendiente"
        CASH_PENDING = "PENDIENTE_EFECTIVO", "Pendiente de efectivo"
        CASH_PAID = "PAGADO_EFECTIVO", "Pagado en efectivo"
        REVIEW = "review", "En revisión"
        SUCCEEDED = "succeeded", "Aprobado"
        FAILED = "failed", "Fallido"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    appointment = models.ForeignKey(Appointment, on_delete=models.CASCADE, related_name="payments")
    transaction_ref = models.CharField(max_length=180, null=True, blank=True)
    reference = models.CharField(max_length=180, unique=True, null=True, blank=True)
    amount = models.PositiveIntegerField()
    payment_type = models.CharField(max_length=12, choices=Type.choices, default=Type.DEPOSIT)
    amount_usd = models.DecimalField(max_digits=12, decimal_places=2, null=True, blank=True)
    amount_ves = models.DecimalField(max_digits=14, decimal_places=2, null=True, blank=True)
    verified = models.BooleanField(default=False)
    payment_method = models.CharField(max_length=30, default="manual")
    reported_amount = models.DecimalField(max_digits=12, decimal_places=2, null=True, blank=True)
    currency = models.CharField(max_length=3, default="USD")
    expected_amount_ves = models.DecimalField(max_digits=14, decimal_places=2, null=True, blank=True)
    ves_rate_applied = models.DecimalField(max_digits=14, decimal_places=4, null=True, blank=True)
    sender_phone = models.CharField(max_length=30, blank=True, default="")
    sender_bank = models.CharField(max_length=80, blank=True, default="")
    evidence = models.FileField(upload_to="payment-proofs/%Y/%m/", blank=True)
    status = models.CharField(max_length=20, choices=Status.choices, default=Status.PENDING)
    received_amount = models.DecimalField(max_digits=14, decimal_places=2, null=True, blank=True)
    received_currency = models.CharField(max_length=3, blank=True, default="")
    review_note = models.CharField(max_length=240, blank=True, default="")
    reviewed_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(default=timezone.now, editable=False, db_index=True)

    def save(self, *args, **kwargs):
        if self.reference and self.transaction_ref and self.reference != self.transaction_ref:
            raise ValueError("Las referencias de pago no coinciden.")
        self.reference = self.transaction_ref or self.reference or None
        self.transaction_ref = self.reference
        if kwargs.get("update_fields") and {"reference", "transaction_ref"}.intersection(kwargs["update_fields"]):
            kwargs["update_fields"] = set(kwargs["update_fields"]) | {"reference", "transaction_ref"}
        super().save(*args, **kwargs)

    class Meta:
        ordering = ["-created_at"]
        constraints = [models.UniqueConstraint(
            fields=["transaction_ref"],
            condition=Q(transaction_ref__isnull=False) & ~Q(transaction_ref=""),
            name="book_unique_payment_reference",
        )]


class BCVExchangeRate(models.Model):
    value_date = models.DateField(unique=True)
    rate = models.DecimalField(max_digits=14, decimal_places=4)
    fetched_at = models.DateTimeField(auto_now=True)
    source = models.CharField(max_length=50, default="bcv.org.ve")

    class Meta:
        ordering = ["-value_date"]


class StaffAssignment(models.Model):
    appointment = models.OneToOneField(Appointment, primary_key=True, on_delete=models.CASCADE, related_name="staff_assignment")
    photographer = models.CharField(max_length=120, blank=True, default="")
    assistant = models.CharField(max_length=120, blank=True, default="")
    editor = models.CharField(max_length=120, blank=True, default="")


class AppointmentAuditLog(models.Model):
    appointment = models.ForeignKey(Appointment, on_delete=models.CASCADE, related_name="audit_events")
    actor = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        related_name="appointment_audit_events",
        null=True,
        blank=True,
    )
    action = models.CharField(max_length=32)
    summary = models.CharField(max_length=240)
    details = models.JSONField(default=dict)
    created_at = models.DateTimeField(default=timezone.now, editable=False, db_index=True)

    class Meta:
        ordering = ["-created_at"]
        indexes = [models.Index(fields=["appointment", "created_at"], name="book_audit_appt_created_idx")]


class NotificationDelivery(models.Model):
    class Channel(models.TextChoices):
        EMAIL = "email", "Correo"
        WHATSAPP = "whatsapp", "WhatsApp"

    class Status(models.TextChoices):
        QUEUED = "queued", "En cola"
        SENDING = "sending", "Enviando"
        SENT = "sent", "Enviado"
        FAILED = "failed", "Fallido"
        CANCELLED = "cancelled", "Cancelado"

    appointment = models.ForeignKey(Appointment, on_delete=models.CASCADE, related_name="notification_deliveries")
    channel = models.CharField(max_length=12, choices=Channel.choices)
    event_type = models.CharField(max_length=40)
    idempotency_key = models.CharField(max_length=180)
    recipient = models.CharField(max_length=254)
    payload = models.JSONField(default=dict)
    consent_recorded_at = models.DateTimeField(null=True, blank=True)
    status = models.CharField(max_length=12, choices=Status.choices, default=Status.QUEUED, db_index=True)
    attempt_count = models.PositiveSmallIntegerField(default=0)
    next_attempt_at = models.DateTimeField(default=timezone.now, db_index=True)
    last_error = models.TextField(blank=True, default="")
    sent_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(default=timezone.now, editable=False)

    class Meta:
        ordering = ["created_at"]
        constraints = [models.UniqueConstraint(
            fields=["idempotency_key", "channel"],
            name="book_notify_idempotency_channel_uniq",
        )]
        indexes = [models.Index(fields=["status", "next_attempt_at"], name="book_notify_state_sched_idx")]


class StudioNotificationSettings(models.Model):
    id = models.PositiveSmallIntegerField(primary_key=True, default=1, editable=False)
    booking_alert_email = models.EmailField(max_length=254, blank=True, default="")
    booking_alert_whatsapp = models.CharField(max_length=24, blank=True, default="")
    email_alerts_enabled = models.BooleanField(default=True)
    whatsapp_alerts_enabled = models.BooleanField(default=True)
    whatsapp_delivery_mode = models.CharField(
        max_length=24,
        choices=[
            ("", "Automático según credenciales del servidor"),
            ("cloud", "WhatsApp Cloud API (Meta)"),
            ("cloud_confirmations", "Cloud API solo confirmaciones + servicio/enlace"),
            ("link", "Microservicio local o enlace manual"),
        ],
        blank=True,
        default="",
    )
    notify_on_public_booking = models.BooleanField(default=True)
    notify_on_admin_booking = models.BooleanField(default=False)
    updated_at = models.DateTimeField(auto_now=True)
    updated_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        related_name="updated_notification_settings",
        null=True,
        blank=True,
    )

    class Meta:
        verbose_name = "configuración de notificaciones del estudio"
        verbose_name_plural = "configuración de notificaciones del estudio"