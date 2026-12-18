from datetime import timedelta

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from django.utils import timezone

from apps.accounts.models import Client
from apps.bookings.constants import PUBLIC_TIME_SLOTS
from apps.bookings.models import Appointment, Payment
from apps.catalog.models import Service


DEMO_REFERENCE = "DEMO-EUSNOLIA-BOOKING"


class Command(BaseCommand):
    help = "Crea una cita y un abono sintéticos para probar la agenda administrativa."

    def handle(self, *args, **options):
        if not settings.DEBUG:
            raise CommandError("La reserva demo solo se puede crear con DEBUG activo.")
        if Appointment.objects.filter(payments__transaction_ref=DEMO_REFERENCE).exists():
            self.stdout.write(self.style.WARNING("La reserva de prueba ya existe; no se duplicó."))
            return

        service = Service.objects.filter(active=True).order_by("title").first()
        if not service:
            service = Service.objects.create(
                id="demo-portrait",
                title="Retrato de prueba",
                base_price=180,
                base_hours=1,
                hourly_rate=40,
            )

        with transaction.atomic():
            client, _created = Client.objects.get_or_create(
                email="reserva-demo@eusnolia.invalid",
                defaults={"name": "Cliente de prueba", "phone": "+584120000000"},
            )
            total = service.base_price
            deposit = max(1, total // 3)
            appointment = Appointment.objects.create(
                client=client,
                service=service,
                date=timezone.localdate() + timedelta(days=14),
                time_slot=PUBLIC_TIME_SLOTS[0],
                selected_hours=service.base_hours,
                location=Appointment.Location.STUDIO,
                status=Appointment.Status.CONFIRMED,
                total_amount=total,
                deposit_amount=deposit,
                balance_due=max(0, total - deposit),
                internal_notes="DEMO: cita y pago sintéticos; no representan una transacción real.",
                is_demo=True,
            )
            Payment.objects.create(
                appointment=appointment,
                amount=deposit,
                reported_amount=deposit * 10,
                currency="VES",
                payment_method="pago_movil_demo",
                transaction_ref=DEMO_REFERENCE,
                status=Payment.Status.SUCCEEDED,
                reviewed_at=timezone.now(),
            )

        self.stdout.write(self.style.SUCCESS(
            f"Reserva DEMO creada para {appointment.date} a las {appointment.time_slot}. No se enviaron notificaciones."
        ))