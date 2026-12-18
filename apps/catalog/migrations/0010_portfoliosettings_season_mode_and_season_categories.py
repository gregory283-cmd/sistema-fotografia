from django.db import migrations, models


def seed_season_categories(apps, schema_editor):
    category_model = apps.get_model("catalog", "PortfolioCategory")
    for sort_order, name, slug in [
        (3, "Halloween", "halloween"),
        (4, "Navidad", "navidad"),
        (5, "Semana Santa", "semana-santa"),
    ]:
        category_model.objects.get_or_create(
            slug=slug,
            defaults={"name": name, "sort_order": sort_order, "active": True},
        )


class Migration(migrations.Migration):

    dependencies = [
        ("catalog", "0009_portfoliosettings_hero_video_sequence"),
    ]

    operations = [
        migrations.AddField(
            model_name="portfoliosettings",
            name="season_mode",
            field=models.CharField(
                choices=[
                    ("auto", "Automático según calendario"),
                    ("classic", "Temporada habitual"),
                    ("halloween", "Halloween"),
                    ("christmas", "Navidad"),
                    ("easter", "Semana Santa"),
                ],
                default="auto",
                max_length=16,
            ),
        ),
        migrations.RunPython(seed_season_categories, migrations.RunPython.noop),
    ]