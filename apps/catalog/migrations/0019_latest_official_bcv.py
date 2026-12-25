from django.db import migrations


def align_latest_official_bcv(apps, schema_editor):
    CatalogRate = apps.get_model("catalog", "BCVRate")
    LegacyRate = apps.get_model("bookings", "BCVExchangeRate")

    catalog = CatalogRate.objects.filter(source__icontains="bcv.org.ve").order_by("-value_date", "-updated_at").first()
    legacy = LegacyRate.objects.filter(source__icontains="bcv.org.ve").order_by("-value_date", "-fetched_at").first()

    candidates = [item for item in (catalog, legacy) if item is not None]
    if not candidates:
        return

    latest = max(candidates, key=lambda item: (item.value_date, getattr(item, "updated_at", getattr(item, "fetched_at", None))))

    CatalogRate.objects.update_or_create(
        date=latest.value_date,
        defaults={
            "rate": latest.rate,
            "value_date": latest.value_date,
            "is_manual": False,
            "source": "Banco Central de Venezuela (bcv.org.ve)",
        },
    )
    LegacyRate.objects.update_or_create(
        value_date=latest.value_date,
        defaults={
            "rate": latest.rate,
            "source": "bcv.org.ve",
        },
    )


def noop(apps, schema_editor):
    pass


class Migration(migrations.Migration):
    dependencies = [("catalog", "0018_backfill_latest_bcv")]

    operations = [migrations.RunPython(align_latest_official_bcv, noop)]
