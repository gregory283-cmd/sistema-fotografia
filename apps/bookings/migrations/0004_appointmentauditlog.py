import django.db.models.deletion
import django.utils.timezone
from django.conf import settings
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("bookings", "0003_assisted_booking_audit"),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.CreateModel(
            name="AppointmentAuditLog",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("action", models.CharField(max_length=32)),
                ("summary", models.CharField(max_length=240)),
                ("details", models.JSONField(default=dict)),
                ("created_at", models.DateTimeField(db_index=True, default=django.utils.timezone.now, editable=False)),
                ("actor", models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name="appointment_audit_events", to=settings.AUTH_USER_MODEL)),
                ("appointment", models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name="audit_events", to="bookings.appointment")),
            ],
            options={
                "ordering": ["-created_at"],
                "indexes": [models.Index(fields=["appointment", "created_at"], name="book_audit_appt_created_idx")],
            },
        ),
    ]