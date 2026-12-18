from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("catalog", "0006_portfoliosettings_hero_media_and_seed_categories"),
    ]

    operations = [
        migrations.AddField(
            model_name="instagrammedia",
            name="media_items",
            field=models.JSONField(blank=True, default=list),
        ),
    ]