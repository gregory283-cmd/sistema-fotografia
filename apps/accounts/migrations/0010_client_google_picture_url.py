from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("accounts", "0009_adminpasskey"),
    ]

    operations = [
        migrations.AddField(
            model_name="client",
            name="google_picture_url",
            field=models.URLField(blank=True, default="", max_length=500),
        ),
    ]