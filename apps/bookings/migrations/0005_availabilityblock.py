import django.db.models.deletion
import django.utils.timezone
import uuid
from django.conf import settings
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("bookings", "0004_appointmentauditlog"),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.CreateModel(
            name="AvailabilityBlock",
            fields=[
                ("id", models.UUIDField(default=uuid.uuid4, editable=False, primary_key=True, serialize=False)),
                ("date", models.DateField(db_index=True)),
                ("time_slot", models.CharField(max_length=5)),
                ("duration_hours", models.PositiveSmallIntegerField()),
                ("reason", models.CharField(blank=True, default="", max_length=240)),
                ("created_at", models.DateTimeField(default=django.utils.timezone.now, editable=False)),
                ("created_by", models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name="availability_blocks", to=settings.AUTH_USER_MODEL)),
            ],
            options={
                "ordering": ["date", "time_slot"],
                "indexes": [models.Index(fields=["date", "time_slot"], name="book_block_date_time_idx")],
            },
        ),
    ]