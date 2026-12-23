from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("bookings", "0014_payment_expected_amount_ves_payment_ves_rate_applied"),
    ]

    operations = [
        migrations.AddField(
            model_name="appointment",
            name="creative_note",
            field=models.TextField(blank=True, default=""),
        ),
        migrations.AddField(
            model_name="appointment",
            name="location_detail",
            field=models.CharField(blank=True, default="", max_length=240),
        ),
        migrations.AddField(
            model_name="appointment",
            name="people_count",
            field=models.PositiveSmallIntegerField(blank=True, null=True),
        ),
        migrations.AddField(
            model_name="appointment",
            name="policy_accepted",
            field=models.BooleanField(default=False),
        ),
        migrations.AddField(
            model_name="appointment",
            name="wardrobe_changes",
            field=models.PositiveSmallIntegerField(blank=True, null=True),
        ),
    ]
