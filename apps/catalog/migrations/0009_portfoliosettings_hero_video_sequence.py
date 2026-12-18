from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("catalog", "0008_portfoliosettings_hero_video_and_media_index"),
    ]

    operations = [
        migrations.AddField(
            model_name="portfoliosettings",
            name="hero_video_sequence",
            field=models.BooleanField(default=False),
        ),
    ]