from django.db import migrations


SERVICES = [
    ("portrait", "Retrato Studio", 150, 1, 50),
    ("wedding", "Eventos / Bodas", 350, 1, 50),
    ("commercial", "Marca / Producto", 220, 1, 50),
    ("editorial", "Editorial", 220, 1, 50),
]
ADDONS = [
    ("makeup", "Maquillaje profesional", 60),
    ("drone", "Fotografía / video aéreo", 90),
    ("express", "Entrega express 24h", 45),
    ("raw", "Licencia comercial RAW", 120),
]


def seed_catalog(apps, schema_editor):
    Service = apps.get_model("catalog", "Service")
    AddOn = apps.get_model("catalog", "AddOn")
    for service_id, title, base_price, base_hours, hourly_rate in SERVICES:
        Service.objects.update_or_create(
            id=service_id,
            defaults={"title": title, "base_price": base_price, "base_hours": base_hours,
                      "hourly_rate": hourly_rate, "active": True},
        )
    for addon_id, name, price in ADDONS:
        AddOn.objects.update_or_create(
            id=addon_id,
            defaults={"name": name, "price": price, "active": True},
        )


class Migration(migrations.Migration):
    dependencies = [("catalog", "0001_initial")]
    operations = [migrations.RunPython(seed_catalog, migrations.RunPython.noop)]