from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("catalog", "0014_experiencecredential_experienceslide"),
    ]

    operations = [
        migrations.AddField(
            model_name="portfoliosettings",
            name="booking_buffer_minutes",
            field=models.PositiveSmallIntegerField(default=0),
        ),
        migrations.AddField(
            model_name="portfoliosettings",
            name="booking_wizard_layout",
            field=models.CharField(
                choices=[("three", "Flujo rápido de 3 pasos"), ("five", "Flujo detallado de 5 pasos")],
                default="three",
                max_length=5,
            ),
        ),
    ]
