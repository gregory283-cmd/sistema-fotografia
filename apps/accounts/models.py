import uuid

from django.conf import settings
from django.core.validators import RegexValidator
from django.db import models
from django.utils import timezone


class Client(models.Model):
    class Role(models.TextChoices):
        CLIENT = "client", "Cliente"
        ADMIN = "admin", "Administrador"
        PHOTOGRAPHER = "photographer", "Fotógrafo"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    name = models.CharField(max_length=120)
    email = models.EmailField(unique=True, max_length=254)
    google_sub = models.CharField(max_length=255, unique=True, null=True, blank=True)
    google_picture_url = models.URLField(max_length=500, blank=True, default="")
    phone = models.CharField(max_length=30, blank=True, default="")
    cedula = models.CharField(
        max_length=11,
        unique=True,
        null=True,
        blank=True,
        validators=[RegexValidator(r"^[VE][0-9]{6,10}$", "Usa una cédula venezolana con formato V/E y entre 6 y 10 dígitos.")],
    )
    telefono_whatsapp = models.CharField(
        max_length=16,
        unique=True,
        null=True,
        blank=True,
        validators=[RegexValidator(r"^\+[1-9][0-9]{6,14}$", "Usa un número internacional E.164, por ejemplo +584141234567.")],
    )
    whatsapp_verificado = models.BooleanField(default=False)
    strikes_inasistencia = models.PositiveSmallIntegerField(default=0)
    bloqueado_reservas = models.BooleanField(default=False)
    role = models.CharField(max_length=20, choices=Role.choices, default=Role.CLIENT)
    user = models.OneToOneField(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        related_name="photography_client",
        null=True,
        blank=True,
    )
    email_notifications_consented_at = models.DateTimeField(null=True, blank=True)
    whatsapp_notifications_consented_at = models.DateTimeField(null=True, blank=True)
    notification_preferences_updated_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(default=timezone.now, editable=False)

    class Meta:
        ordering = ["name", "email"]

    def __str__(self):
        return f"{self.name} <{self.email}>"


class StaffAccount(models.Model):
    class Role(models.TextChoices):
        ADMIN = "admin", "Administrador"
        PHOTOGRAPHER = "photographer", "Fotógrafo"
        ASSISTANT = "assistant", "Asistente"

    user = models.OneToOneField(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="staff_account")
    role = models.CharField(max_length=20, choices=Role.choices)
    created_at = models.DateTimeField(default=timezone.now, editable=False)

    def __str__(self):
        return f"{self.user.get_username()} · {self.get_role_display()}"


class EmailVerification(models.Model):
    class Purpose(models.TextChoices):
        BOOKING = "booking", "Reserva"
        CLIENT_LOGIN = "client_login", "Acceso de cliente"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    email = models.EmailField(max_length=254, db_index=True)
    purpose = models.CharField(max_length=20, choices=Purpose.choices, default=Purpose.BOOKING, db_index=True)
    code_hash = models.CharField(max_length=128)
    verification_token_hash = models.CharField(max_length=64, blank=True, default="")
    attempt_count = models.PositiveSmallIntegerField(default=0)
    expires_at = models.DateTimeField(db_index=True)
    verified_at = models.DateTimeField(null=True, blank=True)
    consumed_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(default=timezone.now, editable=False, db_index=True)

    class Meta:
        ordering = ["-created_at"]
        indexes = [models.Index(fields=["email", "created_at"], name="accounts_email_created_idx")]


class CodigoVerificacionWhatsApp(models.Model):
    telefono = models.CharField(max_length=16, db_index=True)
    cedula = models.CharField(max_length=11)
    codigo_hash = models.CharField(max_length=128)
    token_verificacion_hash = models.CharField(max_length=64, blank=True, default="")
    creado_en = models.DateTimeField(default=timezone.now, db_index=True)
    expira_en = models.DateTimeField(db_index=True)
    intentos_fallidos = models.PositiveSmallIntegerField(default=0)
    verificado_en = models.DateTimeField(null=True, blank=True)
    usado = models.BooleanField(default=False, db_index=True)

    class Meta:
        ordering = ["-creado_en"]
        indexes = [models.Index(fields=["telefono", "creado_en"], name="accounts_wa_otp_created_idx")]


class RateLimitBucket(models.Model):
    key_hash = models.CharField(max_length=64, unique=True)
    window_started_at = models.DateTimeField(db_index=True)
    request_count = models.PositiveIntegerField(default=0)
    expires_at = models.DateTimeField(db_index=True)

    class Meta:
        indexes = [models.Index(fields=["expires_at"], name="accounts_rate_expiry_idx")]


class AdminPasskey(models.Model):
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="admin_passkeys")
    credential_id = models.CharField(max_length=512, unique=True)
    public_key = models.TextField()
    sign_count = models.PositiveBigIntegerField(default=0)
    transports = models.JSONField(default=list)
    device_name = models.CharField(max_length=120, default="Dispositivo móvil")
    created_at = models.DateTimeField(default=timezone.now, editable=False)
    last_used_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-created_at"]
