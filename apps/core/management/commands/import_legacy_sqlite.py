import json
import sqlite3
from datetime import datetime
from pathlib import Path

from django.contrib.auth.hashers import make_password
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from django.utils import timezone

from apps.accounts.models import Client
from apps.bookings.models import Appointment, Payment, SlotLock, StaffAssignment
from apps.catalog.models import AddOn, Service
from apps.galleries.models import Gallery, GalleryImage


def _json_value(value, fallback):
    try:
        return json.loads(value) if value else fallback
    except (TypeError, json.JSONDecodeError):
        return fallback


def _datetime_value(value):
    if value is None:
        return None
    if isinstance(value, (int, float)):
        return datetime.fromtimestamp(value, tz=timezone.get_current_timezone())
    parsed = datetime.fromisoformat(str(value))
    return timezone.make_aware(parsed) if timezone.is_naive(parsed) else parsed


class Command(BaseCommand):
    help = "Importa clientes, catálogo, reservas y galerías desde la base SQLite anterior."

    def add_arguments(self, parser):
        parser.add_argument(
            "--sqlite-path",
            default=str(Path("data") / "eusnolia.db"),
            help="Ruta del archivo SQLite de origen.",
        )

    def handle(self, *args, **options):
        sqlite_path = Path(options["sqlite_path"]).expanduser().resolve()
        if not sqlite_path.is_file():
            raise CommandError(f"No existe la base SQLite: {sqlite_path}")
        source = sqlite3.connect(sqlite_path)
        source.row_factory = sqlite3.Row
        counts = {"clients": 0, "services": 0, "addons": 0, "appointments": 0,
                  "locks": 0, "payments": 0, "galleries": 0, "images": 0, "staff": 0}

        def rows(table):
            try:
                return source.execute(f'SELECT * FROM "{table}"').fetchall()
            except sqlite3.OperationalError:
                return []

        try:
            with transaction.atomic():
                for row in rows("Users"):
                    Client.objects.update_or_create(
                        id=row["id"],
                        defaults={"name": row["name"], "email": row["email"].strip().lower(),
                                  "phone": row["phone"] or "", "role": row["role"],
                                  "created_at": _datetime_value(row["created_at"])},
                    )
                    counts["clients"] += 1
                for row in rows("Services"):
                    Service.objects.update_or_create(
                        id=row["id"],
                        defaults={"title": row["title"], "base_price": row["base_price"],
                                  "base_hours": row["base_hours"], "hourly_rate": row["hourly_rate"],
                                  "active": True},
                    )
                    counts["services"] += 1
                for row in rows("Addons"):
                    AddOn.objects.update_or_create(
                        id=row["id"],
                        defaults={"name": row["name"], "price": row["price"], "active": True},
                    )
                    counts["addons"] += 1
                for row in rows("Appointments"):
                    Appointment.objects.update_or_create(
                        id=row["id"],
                        defaults={
                            "client_id": row["client_id"], "service_id": row["service_id"],
                            "date": row["date"], "time_slot": row["time_slot"],
                            "selected_hours": row["selected_hours"], "location": row["location"],
                            "addon_ids": _json_value(row["addon_ids"], []), "status": row["status"],
                            "total_amount": row["total_amount"], "deposit_amount": row["deposit_amount"],
                            "balance_due": row["balance_due"], "expires_at": _datetime_value(row["expires_at"]),
                            "assigned_staff": _json_value(row["assigned_staff"], {}),
                            "created_at": _datetime_value(row["created_at"]),
                        },
                    )
                    counts["appointments"] += 1
                for row in rows("SlotLocks"):
                    appointment = Appointment.objects.get(pk=row["appointment_id"])
                    SlotLock.objects.update_or_create(
                        appointment=appointment,
                        defaults={"date": row["date"], "time_slot": row["time_slot"],
                                  "expires_at": _datetime_value(row["expires_at"])},
                    )
                    counts["locks"] += 1
                for row in rows("Payments"):
                    Payment.objects.update_or_create(
                        id=row["id"],
                        defaults={"appointment_id": row["appointment_id"],
                                  "transaction_ref": row["transaction_ref"], "amount": row["amount"],
                                  "payment_method": row["payment_method"], "status": row["status"],
                                  "created_at": _datetime_value(row["created_at"])},
                    )
                    counts["payments"] += 1
                for row in rows("Galleries"):
                    Gallery.objects.update_or_create(
                        id=row["id"],
                        defaults={"appointment_id": row["appointment_id"],
                                  "access_pin": make_password(row["access_pin"]),
                                  "client_name": row["client_name"], "status": row["status"],
                                  "expires_at": _datetime_value(row["expires_at"]),
                                  "created_at": _datetime_value(row["created_at"])},
                    )
                    counts["galleries"] += 1
                for row in rows("GalleryImages"):
                    GalleryImage.objects.update_or_create(
                        id=row["id"],
                        defaults={"gallery_id": row["gallery_id"], "storage_key": row["storage_key"]},
                    )
                    counts["images"] += 1
                for row in rows("StaffAssignments"):
                    StaffAssignment.objects.update_or_create(
                        appointment_id=row["appointment_id"],
                        defaults={"photographer": row["photographer"], "assistant": row["assistant"],
                                  "editor": row["editor"]},
                    )
                    counts["staff"] += 1
        except Exception as error:
            raise CommandError(f"Importación cancelada; no se aplicaron cambios: {error}") from error
        finally:
            source.close()

        summary = ", ".join(f"{name}={count}" for name, count in counts.items())
        self.stdout.write(self.style.SUCCESS(f"Importación completada: {summary}"))