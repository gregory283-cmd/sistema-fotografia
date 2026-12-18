from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("catalog", "0010_portfoliosettings_season_mode_and_season_categories"),
    ]

    operations = [
        migrations.AlterField(
            model_name="instagrammedia",
            name="image_url",
            field=models.URLField(blank=True, default="", max_length=2048),
        ),
        migrations.AddField(
            model_name="instagrammedia",
            name="local_file",
            field=models.FileField(blank=True, upload_to="portfolio/%Y/%m/"),
        ),
    ]