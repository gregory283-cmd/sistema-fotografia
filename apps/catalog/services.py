from django.conf import settings

from .models import AddOn, PortfolioSettings, Service

DEFAULT_COP_PER_USD = 3500


def get_cop_per_usd():
    settings_record = PortfolioSettings.objects.filter(pk=1).only("cop_per_usd").first()
    return settings_record.cop_per_usd if settings_record else DEFAULT_COP_PER_USD


def get_booking_configuration():
    record = PortfolioSettings.objects.filter(pk=1).only(
        "booking_buffer_minutes",
        "booking_wizard_layout",
        "cop_per_usd",
    ).first()
    return {
        "bufferMinutes": record.booking_buffer_minutes if record else 0,
        "wizardLayout": record.booking_wizard_layout if record else "three",
        "copPerUsd": record.cop_per_usd if record else DEFAULT_COP_PER_USD,
    }


def catalog_payload():
    active_services = list(Service.objects.filter(active=True))
    active_services.sort(key=lambda service: (service.id != "portrait", service.title))
    services = [{
        "id": item.id,
        "title": item.title,
        "basePrice": item.base_price,
        "baseHours": item.base_hours,
        "hourlyRate": item.hourly_rate,
    } for item in active_services]
    addons = [{"id": item.id, "name": item.name, "price": item.price} for item in AddOn.objects.filter(active=True)]
    return {
        "services": services,
        "addons": addons,
        "seasonMultiplier": settings.SEASON_MULTIPLIER,
        **get_booking_configuration(),
    }


def calculate_pricing(payload):
    service_id = payload.get("serviceId", "portrait")
    service = Service.objects.filter(pk=service_id, active=True).first()
    if not service:
        raise ValueError("Servicio no válido")

    selected_hours = int(payload.get("selectedHours", 2))
    if not 1 <= selected_hours <= 8:
        raise ValueError("La duración debe estar entre 1 y 8 horas.")

    addon_ids = payload.get("addonIds", [])
    if not isinstance(addon_ids, list) or any(not isinstance(item, str) for item in addon_ids):
        raise ValueError("Uno o más adicionales no son válidos.")
    if len(set(addon_ids)) != len(addon_ids):
        raise ValueError("No se permiten adicionales duplicados.")
    addons = list(AddOn.objects.filter(pk__in=addon_ids, active=True))
    addon_map = {item.id: item for item in addons}
    if len(addon_map) != len(addon_ids):
        raise ValueError("Uno o más adicionales no son válidos.")

    extra_hours_cost = max(0, selected_hours - service.base_hours) * service.hourly_rate
    addons_total = sum(item.price for item in addons)
    subtotal = service.base_price + extra_hours_cost + addons_total
    if not 1 <= settings.SEASON_MULTIPLIER <= 2:
        raise ValueError("La configuración de temporada no es válida.")
    total = round(subtotal * settings.SEASON_MULTIPLIER)
    deposit = (total * 30 + 50) // 100
    return {
        "service": {"id": service.id, "title": service.title, "basePrice": service.base_price,
                    "baseHours": service.base_hours, "hourlyRate": service.hourly_rate},
        "selectedHours": selected_hours,
        "extraHoursCost": extra_hours_cost,
        "addons": [{"id": item.id, "name": item.name, "price": item.price} for item in addons],
        "addonsTotal": addons_total,
        "subtotal": subtotal,
        "total": total,
        "deposit": deposit,
        "remainingBalance": total - deposit,
    }