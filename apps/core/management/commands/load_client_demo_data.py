from datetime import timedelta
from io import BytesIO

from django.conf import settings
from django.contrib.auth.hashers import make_password
from django.core.files.base import ContentFile
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from django.utils import timezone
from PIL import Image, ImageDraw

from apps.accounts.models import Client
from apps.bookings.models import Appointment, Payment
from apps.catalog.models import Service
from apps.galleries.models import Gallery, GalleryImage


def _sample_image(variant):
    palettes = [
        ((36, 68, 61), (196, 142, 100), (235, 201, 164)),
        ((48, 65, 78), (188, 117, 79), (235, 195, 154)),
        ((82, 77, 61), (195, 147, 106), (241, 211, 176)),
        ((54, 72, 81), (174, 123, 87), (225, 190, 155)),
        ((74, 81, 69), (201, 150, 100), (240, 207, 165)),
        ((72, 61, 50), (188, 127, 91), (231, 193, 159)),
    ]
    background, skin, highlight = palettes[variant % len(palettes)]
    width, height = 1200, 900
    image = Image.new("RGB", (width, height))
    draw = ImageDraw.Draw(image)
    for y in range(height):
        ratio = y / (height - 1)
        color = tuple(round(start * (1 - ratio) + end * ratio) for start, end in zip(background, highlight))
        draw.line((0, y, width, y), fill=color)

    shift = (variant % 3 - 1) * 55
    draw.rounded_rectangle((210 + shift, 110, 990 + shift, 1040), radius=360, fill=highlight)
    draw.ellipse((420 + shift, 190, 790 + shift, 620), fill=skin)
    draw.rounded_rectangle((535 + shift, 530, 675 + shift, 720), radius=50, fill=skin)
    draw.polygon(
        [(180 + shift, 900), (290 + shift, 720), (500 + shift, 625),
         (710 + shift, 625), (920 + shift, 720), (1030 + shift, 900)],
        fill=background,
    )
    draw.pieslice((390 + shift, 155, 820 + shift, 600), 180, 360, fill=background)
    draw.rounded_rectangle((440 + shift, 380, 465 + shift, 400), radius=8, fill=(47, 46, 42))
    draw.rounded_rectangle((700 + shift, 380, 725 + shift, 400), radius=8, fill=(47, 46, 42))
    draw.arc((520 + shift, 435, 675 + shift, 545), 15, 165, fill=(126, 76, 63), width=5)
    draw.line((80, 80, 1120, 80), fill=(255, 255, 255), width=2)
    draw.line((80, 820, 1120, 820), fill=(255, 255, 255), width=2)
    output = BytesIO()
    image.save(output, format="JPEG", quality=88, optimize=True)
    return output.getvalue()


class Command(BaseCommand):
    help = "Carga citas y albumes de muestra en una cuenta cliente local."

    def add_arguments(self, parser):
        parser.add_argument("--client-email", required=True, help="Correo exacto de la cuenta cliente de destino.")

    def handle(self, *args, **options):
        if not settings.DEBUG:
            raise CommandError("Los datos demo solo se pueden cargar con DJANGO_DEBUG=true.")

        client = Client.objects.filter(email__iexact=options["client_email"].strip()).first()
        if not client or client.role != Client.Role.CLIENT:
            raise CommandError("No se encontro una cuenta cliente con ese correo.")
        if Appointment.objects.filter(client=client, is_demo=True).exists():
            self.stdout.write(self.style.WARNING("Esta cuenta ya tiene citas de muestra; no se duplicaron."))
            return

        services = list(Service.objects.filter(active=True).order_by("title")[:2])
        if not services:
            raise CommandError("Activa al menos un servicio antes de cargar las muestras.")
        if len(services) == 1:
            services.append(services[0])

        today = timezone.localdate()
        now = timezone.now()
        samples = [
            (services[0], today - timedelta(days=28), "11:00", Appointment.Status.DELIVERED),
            (services[1], today + timedelta(days=21), "15:00", Appointment.Status.CONFIRMED),
        ]
        with transaction.atomic():
            for sample_index, (service, session_date, time_slot, status) in enumerate(samples):
                hours = service.base_hours
                total = service.base_price + max(0, hours - service.base_hours) * service.hourly_rate
                deposit = max(1, total // 3)
                appointment = Appointment.objects.create(
                    client=client,
                    service=service,
                    date=session_date,
                    time_slot=time_slot,
                    selected_hours=hours,
                    location=Appointment.Location.STUDIO if sample_index == 0 else Appointment.Location.EXTERIOR,
                    status=status,
                    total_amount=total,
                    deposit_amount=deposit,
                    balance_due=max(0, total - deposit),
                    internal_notes="Datos de demostracion generados localmente; no es una reserva real.",
                    is_demo=True,
                )
                Payment.objects.create(
                    appointment=appointment,
                    amount=deposit,
                    reported_amount=str(deposit * 10),
                    currency="VES",
                    transaction_ref=f"DEMO-{appointment.pk.hex[:12].upper()}",
                    status=Payment.Status.SUCCEEDED if sample_index == 0 else Payment.Status.REVIEW,
                    reviewed_at=now if sample_index == 0 else None,
                )
                gallery = Gallery.objects.create(
                    client=client,
                    appointment=appointment,
                    access_pin=make_password("0000"),
                    client_name=client.name,
                    title=service.title,
                    expires_at=None,
                )
                for image_index in range(3):
                    image = GalleryImage(gallery=gallery, sort_order=image_index)
                    image.storage_key.save(
                        f"demo-{sample_index + 1}-{image_index + 1}.jpg",
                        ContentFile(_sample_image(sample_index * 3 + image_index)),
                        save=True,
                    )

        self.stdout.write(self.style.SUCCESS(
            "Creadas 2 citas, 2 albumes, 6 imagenes y 2 pagos de demostracion."
        ))