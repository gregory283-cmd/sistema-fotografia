from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("bookings", "0015_booking_professional_details")]

    operations = [
        migrations.CreateModel(
            name="BCVExchangeRate",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("value_date", models.DateField(unique=True)),
                ("rate", models.DecimalField(decimal_places=4, max_digits=14)),
                ("fetched_at", models.DateTimeField(auto_now=True)),
            ],
            options={"ordering": ["-value_date"]},
        ),
    ]