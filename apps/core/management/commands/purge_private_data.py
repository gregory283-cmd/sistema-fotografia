from datetime import timedelta

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from django.utils import timezone

from apps.accounts.models import EmailVerification, RateLimitBucket
from apps.galleries.models import Gallery, GalleryImage
from apps.galleries.services import delete_gallery_files, record_gallery_event


class Command(BaseCommand):
    help = "Simula o elimina datos privados según las ventanas de retención configuradas."

    def add_arguments(self, parser):
        parser.add_argument("--apply", action="store_true", help="Ejecuta la purga; sin esta opción solo muestra el plan.")
        parser.add_argument("--gallery-days", type=int, default=settings.GALLERY_PURGE_AFTER_EXPIRED_DAYS)
        parser.add_argument(
            "--verification-days",
            type=int,
            default=settings.VERIFICATION_PURGE_AFTER_EXPIRED_DAYS,
        )

    def handle(self, *args, **options):
        gallery_days = options["gallery_days"]
        verification_days = options["verification_days"]
        if gallery_days < 1 or verification_days < 1:
            raise CommandError("Las ventanas de retención deben ser al menos un día.")

        now = timezone.now()
        gallery_cutoff = now - timedelta(days=gallery_days)
        verification_cutoff = now - timedelta(days=verification_days)
        galleries = list(Gallery.objects.filter(expires_at__lte=gallery_cutoff).prefetch_related("images"))
        verification_count = EmailVerification.objects.filter(expires_at__lte=verification_cutoff).count()
        expired_buckets = RateLimitBucket.objects.filter(expires_at__lte=now).count()
        image_count = sum(gallery.images.count() for gallery in galleries)

        action = "Se eliminarían" if not options["apply"] else "Se eliminarán"
        self.stdout.write(
            f"{action}: {image_count} archivos de {len(galleries)} galerías vencidas hace al menos "
            f"{gallery_days} días, {verification_count} verificaciones OTP y {expired_buckets} límites expirados."
        )
        if not options["apply"]:
            self.stdout.write("Simulación solamente. Repite con --apply para ejecutar la purga.")
            return

        purged_images = 0
        for gallery_id in [gallery.pk for gallery in galleries]:
            with transaction.atomic():
                gallery = Gallery.objects.select_for_update().filter(
                    pk=gallery_id,
                    expires_at__lte=gallery_cutoff,
                ).first()
                if not gallery:
                    continue
                images = list(gallery.images.all())
                delete_gallery_files(gallery)
                GalleryImage.objects.filter(gallery=gallery).delete()
                record_gallery_event(
                    gallery.appointment,
                    gallery,
                    "Archivos de galería eliminados por política de retención.",
                    details={"removedImageCount": len(images), "retentionDays": gallery_days},
                )
                gallery.status = Gallery.Status.EXPIRED
                gallery.access_pin = ""
                gallery.save(update_fields=["status", "access_pin"])
                purged_images += len(images)

        removed_verifications, _ = EmailVerification.objects.filter(
            expires_at__lte=verification_cutoff
        ).delete()
        removed_buckets, _ = RateLimitBucket.objects.filter(expires_at__lte=now).delete()
        self.stdout.write(
            f"Purga completada: {purged_images} imágenes, {removed_verifications} verificaciones OTP "
            f"y {removed_buckets} límites temporales eliminados."
        )