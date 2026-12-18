from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("catalog", "0007_instagrammedia_media_items"),
    ]

    operations = [
        migrations.AddField(
            model_name="portfoliosettings",
            name="hero_video",
            field=models.FileField(blank=True, upload_to="website/"),
        ),
        migrations.AddField(
            model_name="portfoliosettings",
            name="hero_media_index",
            field=models.PositiveSmallIntegerField(default=0),
        ),
    ]