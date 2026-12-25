from decimal import Decimal

from django.core.cache import cache
from django.test import TestCase, override_settings
from django.utils import timezone

from apps.bookings.models import BCVExchangeRate
from apps.catalog.models import Service


@override_settings(BCV_AUTO_SYNC=False, PAGO_MOVIL_DEMO=False)
class BookingRateCacheTests(TestCase):
    def test_summary_reuses_cached_exchange_rate(self):
        cache.clear()
        self.addCleanup(cache.clear)
        BCVExchangeRate.objects.create(value_date=timezone.localdate(), rate=Decimal("949.2226"), source="ve.dolarapi.com")
        Service.objects.create(id="rate-test", title="Prueba", base_price=220, base_hours=1, hourly_rate=100)

        for _ in range(2):
            response = self.client.get("/api/v1/bookings/summary", {"serviceId": "rate-test", "selectedHours": 1})
            self.assertEqual(response.status_code, 200)
            self.assertEqual(response.json()["bcv_rate"], "949.2226")
            self.assertEqual(response.json()["rate_source"], "ve.dolarapi.com")