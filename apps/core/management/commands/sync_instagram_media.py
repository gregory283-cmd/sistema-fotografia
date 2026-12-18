import time

from django.conf import settings
from django.core.exceptions import ImproperlyConfigured
from django.core.management.base import BaseCommand, CommandError

from apps.catalog.instagram import InstagramSyncError, sync_instagram_media
from apps.catalog.models import InstagramAccessToken


class Command(BaseCommand):
    help = "Sincroniza publicaciones de Instagram con el portafolio local."

    def add_arguments(self, parser):
        parser.add_argument("--limit", type=int, default=settings.INSTAGRAM_SYNC_LIMIT)
        parser.add_argument("--reauthorize", action="store_true", help="Descarta el token guardado y crea uno desde .env.")
        parser.add_argument("--loop", action="store_true", help="Repite la sincronización en un proceso persistente.")
        parser.add_argument("--interval-seconds", type=int, default=settings.INSTAGRAM_SYNC_INTERVAL_SECONDS)

    def handle(self, *args, **options):
        limit = options["limit"]
        interval = options["interval_seconds"]
        if limit < 1:
            raise CommandError("--limit debe ser mayor que cero.")
        if options["loop"] and interval < 60:
            raise CommandError("--interval-seconds debe ser al menos 60.")
        if options["reauthorize"]:
            InstagramAccessToken.objects.filter(pk=1).delete()

        while True:
            try:
                count = sync_instagram_media(limit=limit)
                self.stdout.write(self.style.SUCCESS(f"Publicaciones sincronizadas: {count}."))
            except (ImproperlyConfigured, InstagramSyncError, ValueError) as error:
                if not options["loop"]:
                    raise CommandError(str(error)) from error
                self.stderr.write(self.style.ERROR(f"No se pudo sincronizar Instagram: {error}"))
            if not options["loop"]:
                return
            time.sleep(interval)