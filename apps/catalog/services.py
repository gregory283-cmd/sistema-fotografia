from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from typing import TypedDict

from django.conf import settings
from django.db import transaction
from django.utils import timezone

from .models import AddOn, BCVRate, PortfolioSettings, Service

DEFAULT_COP_PER_USD = 3500
DEFAULT_COP_PER_VES = Decimal("3.0000")


class BookingPaymentAmounts(TypedDict):
    total_usd: Decimal
    total_ves: Decimal
    deposit_usd: Decimal
    deposit_ves: Decimal
    balance_usd: Decimal
    balance_ves: Decimal
    tasa_aplicada: Decimal


def fetch_bcv_rate():
    from apps.bookings.bcv import fetch_bcv_rate as fetch

    today = timezone.localdate()
    manual = BCVRate.objects.filter(date=today, is_manual=True).first()
    if manual:
        return manual
    try:
        fetched = fetch()
    except ValueError:
        previous = BCVRate.objects.first()
        if previous:
            return previous
        raise
    with transaction.atomic():
        # Keep a synchronized value in both models during migrations and older integrations.
        from apps.bookings.models import BCVExchangeRate

        if getattr(fetched, "value_date", None) and getattr(fetched, "rate", None):
            BCVExchangeRate.objects.update_or_create(
                value_date=fetched.value_date,
                defaults={"rate": fetched.rate, "source": fetched.source},
            )
        record, _ = BCVRate.objects.get_or_create(
            date=today, defaults={"rate": fetched.rate, "value_date": fetched.value_date, "source": fetched.source},
        )
        record = BCVRate.objects.select_for_update().get(pk=record.pk)
        if record.is_manual:
            return record
        if record.value_date > fetched.value_date:
            return record
        if record.value_date == fetched.value_date and record.rate == fetched.rate:
            return record
        record.rate = fetched.rate
        record.value_date = fetched.value_date
        record.source = fetched.source
        record.save()
        from django.core.cache import cache

        cache.delete(f"bcv:current:{timezone.localdate()}")
        cache.delete(f"bcv:current:{timezone.localdate()}:sync")
        cache.set(f"bcv:current:{timezone.localdate()}", record, 5 * 60)
        return record


def calculate_booking_payment(price_usd, rate_bcv) -> BookingPaymentAmounts:
    try:
        total = Decimal(str(price_usd))
        applied = Decimal(str(rate_bcv))
        if not total.is_finite() or total <= 0 or not applied.is_finite() or applied <= 0:
            raise ValueError("Importe o tasa no validos.")
        total = total.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
        deposit = (total * Decimal("0.30")).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
        balance = total - deposit
        total_ves = (total * applied).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
        deposit_ves = (deposit * applied).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    except (InvalidOperation, TypeError) as error:
        raise ValueError("No hay una tasa BCV valida disponible.") from error
    return {
        "total_usd": total, "total_ves": total_ves,
        "deposit_usd": deposit, "deposit_ves": deposit_ves,
        "balance_usd": balance, "balance_ves": (balance * applied).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP),
        "tasa_aplicada": applied,
    }


def get_booking_amounts(total_usd, rate=None):
    return calculate_booking_payment(total_usd, rate if rate is not None else BCVRate.get_current_rate())


def get_cop_per_usd():
    settings_record = PortfolioSettings.objects.filter(pk=1).only("cop_per_usd").first()
    return settings_record.cop_per_usd if settings_record else DEFAULT_COP_PER_USD


def get_cop_per_ves():
    settings_record = PortfolioSettings.objects.filter(pk=1).only("cop_per_ves").first()
    return settings_record.cop_per_ves if settings_record and settings_record.cop_per_ves else DEFAULT_COP_PER_VES


def convert_ves_to_cop(balance_ves):
    try:
        ves = Decimal(str(balance_ves))
        cop_per_ves = get_cop_per_ves()
        if ves.is_finite() and ves >= 0:
            exact_cop = ves * cop_per_ves
            rounded_cop = (exact_cop / Decimal("100")).quantize(Decimal("1"), rounding=ROUND_HALF_UP) * Decimal("100")
            return rounded_cop.quantize(Decimal("1"), rounding=ROUND_HALF_UP)
    except (InvalidOperation, TypeError):
        pass
    return Decimal("0.00")


def convert_cop_to_usd(amount_cop):
    try:
        cop = Decimal(str(amount_cop))
        cop_per_usd = Decimal(str(get_cop_per_usd()))
        if cop.is_finite() and cop >= 0 and cop_per_usd.is_finite() and cop_per_usd > 0:
            return (cop / cop_per_usd).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    except (InvalidOperation, TypeError):
        pass
    return Decimal("0.00")

def get_booking_configuration():
    record = PortfolioSettings.objects.filter(pk=1).only(
        "booking_buffer_minutes",
        "booking_wizard_layout",
        "cop_per_usd",
        "cop_per_ves",
    ).first()
    return {
        "bufferMinutes": record.booking_buffer_minutes if record else 0,
        "wizardLayout": record.booking_wizard_layout if record else "three",
        "copPerUsd": record.cop_per_usd if record else DEFAULT_COP_PER_USD,
        "copPerVes": str(record.cop_per_ves if record else DEFAULT_COP_PER_VES),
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