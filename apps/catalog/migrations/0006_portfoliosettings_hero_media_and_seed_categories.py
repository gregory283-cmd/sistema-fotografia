from django.db import migrations, models
import django.db.models.deletion


def seed_portfolio_categories(apps, schema_editor):
    category_model = apps.get_model("catalog", "PortfolioCategory")
    for sort_order, name, slug in [
        (0, "Retrato", "retrato"),
        (1, "Bodas", "bodas"),
        (2, "Moda", "moda"),
    ]:
        category_model.objects.get_or_create(
            slug=slug,
            defaults={"name": name, "sort_order": sort_order, "active": True},
        )


class Migration(migrations.Migration):

    dependencies = [
        ("catalog", "0005_portfoliocategory_portfoliosettings_and_more"),
    ]

    operations = [
        migrations.AddField(
            model_name="portfoliosettings",
            name="hero_media",
            field=models.ForeignKey(
                blank=True,
                null=True,
                on_delete=django.db.models.deletion.SET_NULL,
                related_name="hero_settings",
                to="catalog.instagrammedia",
            ),
        ),
        migrations.RunPython(seed_portfolio_categories, migrations.RunPython.noop),
    ]