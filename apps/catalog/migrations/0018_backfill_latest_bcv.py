from django.db import migrations


def backfill_latest_bcv(apps, schema_editor):
    CatalogRate = apps.get_model("catalog", "BCVRate")
    LegacyRate = apps.get_model("bookings", "BCVExchangeRate")

    catalog = CatalogRate.objects.order_by("-value_date", "-updated_at").first()
    legacy = LegacyRate.objects.order_by("-value_date", "-fetched_at").first()

    if legacy and (not catalog or (legacy.value_date, legacy.fetched_at) > (catalog.value_date, catalog.updated_at)):
        CatalogRate.objects.update_or_create(
            date=legacy.value_date,
            defaults={
                "rate": legacy.rate,
                "value_date": legacy.value_date,
                "is_manual": False,
                "source": legacy.source,
            },
        )
    elif catalog and not legacy:
        LegacyRate.objects.update_or_create(
            value_date=catalog.value_date,
            defaults={"rate": catalog.rate, "source": catalog.source},
        )


def noop(apps, schema_editor):
    pass


class Migration(migrations.Migration):
    dependencies = [
        ("catalog", "0017_alter_bcvrate_rate_alter_bcvrate_source"),
        ("bookings", "0021_payment_status_codes"),
    ]

    operations = [
        migrations.RunPython(backfill_latest_bcv, noop),
    ]
