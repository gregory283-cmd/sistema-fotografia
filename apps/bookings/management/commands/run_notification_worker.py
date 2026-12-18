import logging
import time

from django.core.management.base import BaseCommand, CommandError

from apps.bookings.notifications import process_due_notifications, retry_failed_notifications

logger = logging.getLogger(__name__)


class Command(BaseCommand):
    help = "Entrega notificaciones pendientes por correo y WhatsApp."

    def add_arguments(self, parser):
        parser.add_argument("--once", action="store_true", help="Procesa la cola una vez y termina.")
        parser.add_argument("--poll-seconds", type=int, default=10)
        parser.add_argument("--retry-failed", action="store_true", help="Reencola entregas fallidas.")

    def handle(self, *args, **options):
        poll_seconds = options["poll_seconds"]
        if poll_seconds < 1:
            raise CommandError("--poll-seconds debe ser al menos 1.")
        if options["retry_failed"]:
            count = retry_failed_notifications()
            self.stdout.write(f"Reencoladas {count} notificaciones fallidas.")
        if options["once"]:
            count = process_due_notifications()
            self.stdout.write(f"Procesadas {count} notificaciones.")
            return
        self.stdout.write("Worker de notificaciones activo.")
        while True:
            try:
                process_due_notifications()
            except Exception:
                logger.exception("Error al procesar la cola de notificaciones")
            time.sleep(poll_seconds)