from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("bookings", "0005_availabilityblock"),
    ]

    operations = [
        migrations.AddField(
            model_name="availabilityblock",
            name="all_day",
            field=models.BooleanField(default=False),
        ),
    ]