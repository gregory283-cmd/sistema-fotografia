import base64
import json
from datetime import timedelta
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import patch

import qrcode
from django.core.cache import cache
from django.test import RequestFactory, SimpleTestCase, TestCase, override_settings
from django.utils import timezone

from apps.bookings.models import BCVExchangeRate
from apps.bookings.services import generar_qr_pago_movil
from apps.bookings.views import _booking_payment_qr, hold_booking_slot
from apps.catalog.models import Service


class PaymentQRTests(SimpleTestCase):
    def test_qr_contains_normalized_payment_data_and_png(self):
        with patch("apps.bookings.services.qrcode.make", wraps=qrcode.make) as make_qr:
            result = generar_qr_pago_movil("0105 - Mercantil", "0424-123.45.67", "V-12.345.678", "22775.19", "Persona de prueba")
        make_qr.assert_called_once_with("PAGOMOVIL;0105;04241234567;V12345678;22775.19;Persona de prueba")
        self.assertTrue(result.startswith("data:image/png;base64,"))
        self.assertTrue(base64.b64decode(result.split(",", 1)[1]).startswith(b"\x89PNG\r\n\x1a\n"))

    @override_settings(PAGO_MOVIL_ENABLED=True, PAGO_MOVIL_DEMO=True, PAGO_MOVIL_BANK="0105 - Mercantil",
                       PAGO_MOVIL_PHONE="04241234567", PAGO_MOVIL_ID="V12345678", PAGO_MOVIL_HOLDER="Prueba")
    @patch("apps.bookings.views._booking_summary_data", return_value={})
    @patch("apps.bookings.views.get_booking_amounts", return_value={"deposit_ves": Decimal("123.45")})
    @patch("apps.bookings.views.pago_movil_ves_rate", return_value=Decimal("100"))
    @patch("apps.bookings.views.calculate_pricing", return_value={"total": 100})
    @patch("apps.bookings.views.consume_hourly_cache_limit", return_value=True)
    def test_hold_qr_uses_calculated_deposit(self, limit, pricing, rate, amounts, summary):
        day = timezone.localdate() + timedelta(days=5)
        request = RequestFactory().post("/api/v1/bookings/hold", data=json.dumps({
            "date": day.isoformat(), "timeSlot": "09:00", "pricing": {},
        }), content_type="application/json")
        request._dont_enforce_csrf_checks = True
        with patch("apps.bookings.services.qrcode.make", wraps=qrcode.make) as make_qr:
            response = hold_booking_slot(request)
        self.assertEqual(response.status_code, 200)
        payload = json.loads(response.content)
        self.assertEqual(payload["depositVes"], "123.45")
        self.assertTrue(payload["qr_pago_movil_base64"].startswith("data:image/png;base64,"))
        make_qr.assert_called_once_with("PAGOMOVIL;0105;04241234567;V12345678;123.45;Prueba")

    @override_settings(PAGO_MOVIL_ENABLED=True, PAGO_MOVIL_DEMO=False, PAGO_MOVIL_BANK="0105 - Mercantil",
                       PAGO_MOVIL_PHONE="04241234567", PAGO_MOVIL_ID="V12345678", PAGO_MOVIL_HOLDER="Prueba")
    @patch("apps.bookings.views._booking_summary_data", return_value={})
    @patch("apps.bookings.views._booking_owner_key", return_value="owner")
    @patch("apps.bookings.views.reserve_booking_slot")
    @patch("apps.bookings.views.get_booking_amounts", side_effect=[
        {"deposit_ves": Decimal("123.45"), "tasa_aplicada": Decimal("100")},
        {"deposit_ves": Decimal("300.00")},
    ])
    @patch("apps.bookings.views.pago_movil_ves_rate", return_value=Decimal("100"))
    @patch("apps.bookings.views.calculate_pricing", return_value={"total": 100})
    @patch("apps.bookings.views.consume_hourly_cache_limit", return_value=True)
    def test_real_hold_qr_uses_frozen_amount(self, limit, pricing, rate, amounts, reserve, owner, summary):
        reserve.return_value = SimpleNamespace(pk="hold-test", pricing={"total": 100}, bcv_rate=Decimal("100"),
                                               expires_at=timezone.now() + timedelta(minutes=15))
        day = timezone.localdate() + timedelta(days=5)
        request = RequestFactory().post("/api/v1/bookings/hold", data=json.dumps({
            "date": day.isoformat(), "timeSlot": "09:00", "pricing": {},
        }), content_type="application/json")
        request._dont_enforce_csrf_checks = True
        with patch("apps.bookings.services.qrcode.make", wraps=qrcode.make) as make_qr:
            response = hold_booking_slot(request)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(json.loads(response.content)["depositVes"], "300.00")
        make_qr.assert_called_once_with("PAGOMOVIL;0105;04241234567;V12345678;300.00;Prueba")

    def test_invalid_payment_data_does_not_generate_qr(self):
        for amount in ("0", "NaN", "0.001"):
            with self.subTest(amount=amount), self.assertRaises(ValueError):
                generar_qr_pago_movil("0105", "04241234567", "V12345678", amount, "Prueba")
        with self.assertRaises(ValueError):
            generar_qr_pago_movil("Banco sin código", "04241234567", "V12345678", "100", "Prueba")

    @override_settings(PAGO_MOVIL_ENABLED=True, PAGO_MOVIL_BANK="0105 - Mercantil",
                       PAGO_MOVIL_PHONE="04241234567", PAGO_MOVIL_ID="V12345678", PAGO_MOVIL_HOLDER="Prueba")
    def test_qr_changes_with_payment_details(self):
        first_image, first_details = _booking_payment_qr(Decimal("100.00"))
        with override_settings(PAGO_MOVIL_PHONE="04121234567"):
            second_image, second_details = _booking_payment_qr(Decimal("100.00"))
        self.assertNotEqual(first_image, second_image)
        self.assertNotEqual(first_details["phone"], second_details["phone"])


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