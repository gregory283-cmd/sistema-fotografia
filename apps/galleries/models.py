import uuid
from io import BytesIO

from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.files.base import ContentFile
from django.db import models
from django.utils import timezone
from PIL import Image, ImageOps, UnidentifiedImageError

from .storage import PrivateGalleryStorage

private_gallery_storage = PrivateGalleryStorage()


class Gallery(models.Model):
    class Status(models.TextChoices):
        ACTIVE = "ACTIVA", "Activa"
        EXPIRED = "EXPIRADA", "Expirada"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    client = models.ForeignKey(
        "accounts.Client",
        on_delete=models.CASCADE,
        related_name="galleries",
        null=True,
        blank=True,
    )
    appointment = models.ForeignKey(
        "bookings.Appointment",
        on_delete=models.CASCADE,
        related_name="galleries",
        null=True,
        blank=True,
    )
    access_pin = models.CharField(max_length=128)
    client_name = models.CharField(max_length=120)
    title = models.CharField(max_length=120, blank=True, default="")
    status = models.CharField(max_length=20, choices=Status.choices, default=Status.ACTIVE)
    expires_at = models.DateTimeField(null=True, blank=True, db_index=True)
    created_at = models.DateTimeField(default=timezone.now, editable=False)

    class Meta:
        ordering = ["-created_at"]


class GalleryImage(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    gallery = models.ForeignKey(Gallery, on_delete=models.CASCADE, related_name="images")
    storage_key = models.FileField(storage=private_gallery_storage, upload_to="galleries/%Y/%m/", max_length=500)
    thumbnail_key = models.FileField(
        storage=private_gallery_storage,
        upload_to="gallery-thumbnails/%Y/%m/",
        max_length=500,
        blank=True,
        editable=False,
    )
    sort_order = models.PositiveIntegerField(default=0)

    class Meta:
        ordering = ["sort_order", "id"]
        constraints = [models.UniqueConstraint(fields=["gallery", "storage_key"], name="gallery_unique_image_key")]

    def clean(self):
        super().clean()
        if not self.storage_key or getattr(self.storage_key, "_committed", True):
            return
        extension = self.storage_key.name.rsplit(".", 1)[-1].lower() if "." in self.storage_key.name else ""
        if extension not in {"jpg", "jpeg", "png", "webp"} or self.storage_key.size > settings.GALLERY_MAX_UPLOAD_BYTES:
            raise ValidationError({"storage_key": "Sube una imagen JPG, PNG o WEBP que no supere el límite configurado."})
        try:
            with Image.open(self.storage_key) as source:
                if source.format not in {"JPEG", "PNG", "WEBP"}:
                    raise ValueError
                if source.width * source.height > settings.GALLERY_MAX_IMAGE_PIXELS:
                    raise ValueError
                source.verify()
        except (OSError, ValueError, UnidentifiedImageError, Image.DecompressionBombError):
            raise ValidationError({"storage_key": "El archivo no es una imagen válida o supera la resolución permitida."}) from None
        finally:
            self.storage_key.seek(0)

    def save(self, *args, **kwargs):
        make_thumbnail = bool(self.storage_key and not self.thumbnail_key)
        super().save(*args, **kwargs)
        if make_thumbnail:
            self._create_thumbnail()

    def _create_thumbnail(self):
        try:
            with self.storage_key.open("rb") as original:
                with Image.open(original) as source:
                    thumbnail = ImageOps.exif_transpose(source)
                    thumbnail.thumbnail((640, 640), Image.Resampling.LANCZOS)
                    if thumbnail.mode not in {"RGB", "L"}:
                        thumbnail = thumbnail.convert("RGB")
                    output = BytesIO()
                    thumbnail.save(output, format="JPEG", quality=82, optimize=True)
        except (OSError, ValueError, UnidentifiedImageError):
            return

        self.thumbnail_key.save(f"{self.pk}.jpg", ContentFile(output.getvalue()), save=False)
        super().save(update_fields=["thumbnail_key"])