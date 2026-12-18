import django.db.models.deletion
from django.conf import settings
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("accounts", "0003_client_user_staffaccount_and_emailverification_purpose"),
        ("bookings", "0002_payment_currency_payment_evidence_and_more"),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.AddField(
            model_name="appointment",
            name="booking_source",
            field=models.CharField(
                choices=[("public", "Reserva pública"), ("admin", "Agendada por el estudio")],
                default="public",
                max_length=12,
            ),
        ),
        migrations.AddField(
            model_name="appointment",
            name="created_by",
            field=models.ForeignKey(
                blank=True,
                null=True,
                on_delete=django.db.models.deletion.SET_NULL,
                related_name="created_appointments",
                to=settings.AUTH_USER_MODEL,
            ),
        ),
        migrations.AddField(
            model_name="appointment",
            name="internal_notes",
            field=models.TextField(blank=True, default=""),
        ),
    ]