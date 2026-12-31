import logging
from decimal import Decimal

from django.core.cache import cache
from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import models
from django.utils import timezone
from datetime import timedelta

logger = logging.getLogger(__name__)


class BCVRate(models.Model):
    rate = models.DecimalField(max_digits=10, decimal_places=4, validators=[MinValueValidator(Decimal("0.0001"))])
    date = models.DateField(unique=True, auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    is_manual = models.BooleanField(default=False)
    source = models.CharField(max_length=100, default="Banco Central de Venezuela (bcv.org.ve)")
    value_date = models.DateField(default=timezone.localdate)

    class Meta:
        ordering = ["-value_date", "-updated_at"]
        constraints = [models.CheckConstraint(condition=models.Q(rate__gt=0), name="catalog_bcv_positive")]

    @classmethod
    def get_latest_record(cls):
        from apps.bookings.models import BCVExchangeRate

        manual = cls.objects.filter(date=timezone.localdate(), is_manual=True).first()
        if manual:
            return manual
        catalog = cls.objects.order_by("-value_date", "-updated_at").first()
        legacy = BCVExchangeRate.objects.order_by("-value_date", "-fetched_at").first()
        candidates = [record for record in (catalog, legacy) if record]
        return max(candidates, key=lambda record: (
            record.value_date,
            "bcv.org.ve" in record.source.lower(),
            getattr(record, "updated_at", None) or record.fetched_at,
        ), default=None)

    @classmethod
    def clear_current_cache(cls):
        cache.delete(f"bcv:current:{timezone.localdate()}")
        cache.delete(f"bcv:current:{timezone.localdate()}:sync")

    @classmethod
    def get_current_rate(cls):
        from django.conf import settings
        from .services import fetch_bcv_rate

        key = f"bcv:current:{timezone.localdate()}"
        current = cache.get(key)
        if current is not None:
            latest = cls.get_latest_record()
            current_updated = getattr(current, "updated_at", None) or current.fetched_at
            latest_updated = (getattr(latest, "updated_at", None) or latest.fetched_at) if latest else None
            if latest != current or latest_updated != current_updated:
                current = None
        if current is None:
            cache.delete(key)
            from apps.bookings.models import BCVExchangeRate

            recently_checked = BCVExchangeRate.objects.filter(fetched_at__gte=timezone.now() - timedelta(minutes=5)).exists()
            if getattr(settings, "BCV_AUTO_SYNC", True) and not recently_checked:
                if cache.add(f"{key}:sync", True, 60):
                    try:
                        fetch_bcv_rate()
                    except ValueError:
                        logger.error("No hay tasa BCV del dia; se conserva el ultimo registro verificable.")
            current = cls.get_latest_record()
            if current:
                if isinstance(current, BCVExchangeRate) and current.value_date < timezone.localdate() - timedelta(days=10):
                    current = None
                else:
                    cache.set(key, current, 5 * 60)
        return current.rate if current else None

    def save(self, *args, **kwargs):
        super().save(*args, **kwargs)
        cache.delete(f"bcv:current:{timezone.localdate()}")


class Service(models.Model):
    id = models.SlugField(primary_key=True, max_length=40)
    title = models.CharField(max_length=120)
    base_price = models.PositiveIntegerField()
    base_hours = models.PositiveSmallIntegerField(default=1, validators=[MinValueValidator(1), MaxValueValidator(8)])
    hourly_rate = models.PositiveIntegerField()
    active = models.BooleanField(default=True)

    class Meta:
        ordering = ["title"]

    def __str__(self):
        return self.title


class AddOn(models.Model):
    id = models.SlugField(primary_key=True, max_length=40)
    name = models.CharField(max_length=120)
    price = models.PositiveIntegerField()
    active = models.BooleanField(default=True)

    class Meta:
        ordering = ["name"]

    def __str__(self):
        return self.name


class PortfolioCategory(models.Model):
    name = models.CharField(max_length=80, unique=True)
    slug = models.SlugField(max_length=40, unique=True)
    sort_order = models.PositiveSmallIntegerField(default=0)
    active = models.BooleanField(default=True)

    class Meta:
        ordering = ["sort_order", "name"]
        verbose_name = "categoría del portafolio"
        verbose_name_plural = "categorías del portafolio"

    def __str__(self):
        return self.name


class PortfolioSettings(models.Model):
    class SeasonMode(models.TextChoices):
        AUTOMATIC = "auto", "Automático según calendario"
        CLASSIC = "classic", "Temporada habitual"
        HALLOWEEN = "halloween", "Halloween"
        CHRISTMAS = "christmas", "Navidad"
        EASTER = "easter", "Semana Santa"
        VALENTINES = "amor-amistad", "Amor y Amistad"

    class BookingWizardLayout(models.TextChoices):
        THREE_STEPS = "three", "Flujo rápido de 3 pasos"
        FIVE_STEPS = "five", "Flujo detallado de 5 pasos"

    id = models.PositiveSmallIntegerField(primary_key=True, default=1, editable=False)
    season_mode = models.CharField(max_length=16, choices=SeasonMode.choices, default=SeasonMode.AUTOMATIC)
    cop_per_usd = models.PositiveIntegerField(
        default=3500,
        validators=[MinValueValidator(1), MaxValueValidator(10000000)],
    )
    cop_per_ves = models.DecimalField(
        max_digits=10,
        decimal_places=4,
        default=Decimal("3.0000"),
        validators=[MinValueValidator(Decimal("0.0001")), MaxValueValidator(Decimal("10000000"))],
    )
    booking_buffer_minutes = models.PositiveSmallIntegerField(default=0)
    booking_wizard_layout = models.CharField(
        max_length=5,
        choices=BookingWizardLayout.choices,
        default=BookingWizardLayout.THREE_STEPS,
    )
    hero_image = models.ImageField(upload_to="website/", blank=True)
    hero_video = models.FileField(upload_to="website/", blank=True)
    hero_media = models.ForeignKey(
        "InstagramMedia", blank=True, null=True, on_delete=models.SET_NULL, related_name="hero_settings"
    )
    hero_media_index = models.PositiveSmallIntegerField(default=0)
    hero_video_sequence = models.BooleanField(default=False)
    hero_alt = models.CharField(max_length=180, default="Retrato seleccionado del portafolio")

    class Meta:
        verbose_name = "ajustes del portafolio"
        verbose_name_plural = "ajustes del portafolio"

    def __str__(self):
        return "Ajustes del portafolio"


class ExperienceSlide(models.Model):
    sort_order = models.PositiveSmallIntegerField(unique=True)
    eyebrow = models.CharField(max_length=100)
    chapter_label = models.CharField(max_length=100)
    title = models.CharField(max_length=180)
    body = models.TextField()
    quote = models.CharField(max_length=360, blank=True, default="")
    citation = models.TextField(blank=True, default="")
    photo = models.ImageField(upload_to="website/experience/", blank=True)
    photo_alt = models.CharField(max_length=180, blank=True, default="")

    class Meta:
        ordering = ["sort_order"]
        verbose_name = "escena de experiencia"
        verbose_name_plural = "escenas de experiencia"

    def __str__(self):
        return f"{self.sort_order + 1}. {self.title}"


class ExperienceCredential(models.Model):
    sort_order = models.PositiveSmallIntegerField(default=0)
    title = models.CharField(max_length=140)
    institution = models.CharField(max_length=140, blank=True, default="")
    year = models.CharField(max_length=12, blank=True, default="")
    description = models.TextField(blank=True, default="")
    photo = models.ImageField(upload_to="website/experience/certificates/", blank=True)
    photo_alt = models.CharField(max_length=180, blank=True, default="")

    class Meta:
        ordering = ["sort_order", "pk"]
        verbose_name = "certificación de experiencia"
        verbose_name_plural = "certificaciones de experiencia"

    def __str__(self):
        return self.title


class InstagramMedia(models.Model):
    instagram_id = models.CharField(max_length=128, unique=True)
    media_type = models.CharField(max_length=24)
    media_items = models.JSONField(blank=True, default=list)
    caption = models.TextField(blank=True, default="")
    image_url = models.URLField(max_length=2048, blank=True, default="")
    local_file = models.FileField(upload_to="portfolio/%Y/%m/", blank=True)
    permalink = models.URLField(max_length=2048, blank=True, default="")
    published_at = models.DateTimeField(db_index=True)
    category = models.ForeignKey(
        PortfolioCategory, blank=True, null=True, on_delete=models.SET_NULL, related_name="media"
    )
    is_visible = models.BooleanField(default=True, db_index=True)
    synced_at = models.DateTimeField(default=timezone.now)

    class Meta:
        ordering = ["-published_at", "instagram_id"]
        verbose_name = "publicación de Instagram"
        verbose_name_plural = "publicaciones de Instagram"

    def __str__(self):
        return f"Instagram {self.instagram_id} · {self.published_at:%Y-%m-%d}"


class InstagramAccessToken(models.Model):
    id = models.PositiveSmallIntegerField(primary_key=True, default=1, editable=False)
    encrypted_access_token = models.TextField()
    instagram_account_id = models.CharField(max_length=128, blank=True, default="", db_index=True)
    client_business_id = models.CharField(max_length=128, blank=True, default="")
    expires_at = models.DateTimeField(null=True, blank=True)
    refreshed_at = models.DateTimeField(default=timezone.now)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "token de Instagram"
        verbose_name_plural = "token de Instagram"

    def __str__(self):
        return "Token de Instagram"