from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("galleries", "0001_initial"),
    ]

    operations = [
        migrations.AlterField(
            model_name="galleryimage",
            name="storage_key",
            field=models.FileField(max_length=500, upload_to="galleries/%Y/%m/"),
        ),
    ]