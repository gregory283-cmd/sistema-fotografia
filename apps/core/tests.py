import json
import re
import sqlite3
import tempfile
from datetime import date, timedelta
from decimal import Decimal
from io import BytesIO, StringIO
from pathlib import Path
from unittest.mock import MagicMock, patch
from urllib.parse import parse_qs, urlparse

from django.contrib.auth import get_user_model
from django.contrib.auth.hashers import make_password
from django.core.exceptions import ImproperlyConfigured
from django.core.management import call_command
from django.core.files.uploadedfile import SimpleUploadedFile
from django.core.files.storage import FileSystemStorage
from django.core.cache import cache
from django.core import mail
from django.db import DatabaseError, connection
from django.test import Client as HttpClient, SimpleTestCase, TestCase, override_settings
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone
from cryptography.fernet import Fernet
from PIL import Image

from apps.accounts.models import AdminPasskey, Client, CodigoVerificacionWhatsApp, EmailVerification, RateLimitBucket, StaffAccount
from apps.accounts.services.whatsapp_service import enviar_otp_whatsapp
from apps.bookings.bcv import BCVRateError, parse_bcv_rate, sync_bcv_rate
from apps.bookings.models import Appointment, AppointmentAuditLog, AvailabilityBlock, BCVExchangeRate, NotificationDelivery, Payment, SlotLock
from apps.bookings.notifications import enqueue_notification, process_due_notifications, schedule_appointment_reminders
from apps.bookings.services import pago_movil_ves_rate, public_slots
from apps.catalog.instagram import sync_instagram_media
from apps.catalog.forms import PortfolioSettingsForm
from apps.catalog.models import (
    AddOn,
    InstagramAccessToken,
    InstagramMedia,
    PortfolioCategory,
    PortfolioSettings,
    Service,
)
from apps.catalog.seasons import active_season
from apps.galleries.models import Gallery, GalleryImage
from apps.galleries.storage import PrivateGalleryStorage


def _close_response_resources(response):
    for close_resource in getattr(response, "_resource_closers", ()):
        close_resource()


class BCVRateParserTests(SimpleTestCase):
    def test_usd_strong_takes_priority_over_field_content_container(self):
        rate, value_date = parse_bcv_rate(
            '<div id="dolar"><div class="field-content"><div><span>USD</span></div>'
            '<div><strong class="strong-tb">949,22260000</strong></div></div></div>'
            '<span property="dc:date" content="2026-12-28T00:00:00-04:00"></span>'
        )
        self.assertEqual(rate, Decimal("949.2226"))
        self.assertEqual(value_date, date(2026, 12, 28))

    @override_settings(BCV_USE_SYSTEM_CA=True)
    @patch("apps.bookings.bcv.requests.Session")
    @patch("apps.bookings.bcv.requests.get")
    def test_tls_failure_retries_with_verified_system_store(self, get_request, session_factory):
        import requests
        from apps.bookings.bcv import _official_response

        get_request.side_effect = requests.exceptions.SSLError("missing intermediate")
        response = _official_response()
        session = session_factory.return_value.__enter__.return_value
        self.assertEqual(response, session.get.return_value)
        self.assertTrue(session.get.call_args.kwargs["verify"])
        session.mount.assert_called_once()

    def test_reference_bcv_rate_keeps_published_value_date(self):
        rate, value_date = parse_bcv_rate(
            '<span property="dc:date" content="2026-12-28T00:00:00-04:00"></span>'
            '<div id="dolar"><strong>949,22260000</strong></div>'
        )
        self.assertEqual(rate, Decimal("949.2226"))
        self.assertEqual(value_date, date(2026, 12, 28))

    def test_decimal_booking_split_preserves_total(self):
        from apps.catalog.services import get_booking_amounts

        amounts = get_booking_amounts("221", "123.4567")
        self.assertEqual(str(amounts["deposit_usd"]), "66.30")
        self.assertEqual(amounts["deposit_usd"] + amounts["balance_usd"], amounts["total_usd"])
        self.assertEqual(amounts["deposit_ves"] + amounts["balance_ves"], amounts["total_ves"])
        for invalid in ["NaN", "Infinity", "-1", "0"]:
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                get_booking_amounts(invalid, "123.4567")

    def test_whatsapp_link_encodes_newlines_and_unicode(self):
        from urllib.parse import parse_qs, urlparse
        from apps.accounts.services.whatsapp_service import WhatsAppMessageBuilder

        text = "Reserva #12\nAbono 30% \U0001f4f8"
        link = WhatsAppMessageBuilder.link("+58 412 1234567", text)
        self.assertEqual(urlparse(link).path, "/584121234567")
        self.assertEqual(parse_qs(urlparse(link).query)["text"], [text])

    @override_settings(WHATSAPP_FREE_SERVICE_URL="", WHATSAPP_FREE_SERVICE_TOKEN="")
    def test_free_whatsapp_fallback_is_not_reported_as_sent(self):
        from apps.accounts.services.whatsapp_service import send_free_whatsapp_notification

        result = send_free_whatsapp_notification("+584121234567", "Hola")
        self.assertFalse(result["sent"])
        self.assertEqual(result["mode"], "link")

    def test_reads_usd_and_its_value_date(self):
        rate, value_date = parse_bcv_rate(
            '<div id="dolar"><div><img><span>USD</span><strong>1.234,56789123</strong>'
            '</div></div><span property="dc:date" content="2026-12-28T00:00:00-04:00">fecha</span>'
            '<span property="dc:date" content="2027-01-10T00:00:00-04:00">otra fecha</span>'
        )
        self.assertEqual(str(rate), "1234.5679")
        self.assertEqual(value_date, date(2026, 12, 28))

    def test_rejects_missing_or_invalid_values(self):
        for html in ["", '<div id="dolar"><strong>0,0000</strong></div>',
                     '<div id="dolar"><strong>123,45</strong></div><span property="dc:date" content="bad">']:
            with self.subTest(html=html), self.assertRaises(BCVRateError):
                parse_bcv_rate(html)

    @patch("apps.bookings.bcv.requests.get")
    def test_connection_failure_does_not_save_a_rate(self, request):
        import requests

        request.side_effect = requests.exceptions.SSLError("certificate failed")
        with patch("apps.bookings.bcv.BCVExchangeRate.objects.update_or_create") as save:
            with self.assertRaises(BCVRateError):
                sync_bcv_rate()
            save.assert_not_called()

    @override_settings(CRON_SECRET_TOKEN="test-cron")
    def test_sync_endpoint_requires_bearer_authentication(self):
        with patch("apps.core.views.sync_bcv_rate") as sync:
            self.assertEqual(self.client.post("/api/tasks/sync-bcv/").status_code, 403)
            sync.assert_not_called()

    @patch("apps.core.views.connection")
    def test_readiness_reports_database_failure(self, database):
        database.cursor.side_effect = DatabaseError("database unavailable")
        with self.assertLogs("apps.core.views", level="ERROR"):
            response = self.client.get("/api/v1/readiness")
        self.assertEqual(response.status_code, 503)
        self.assertFalse(response.json()["ok"])

    @patch("apps.core.views.connection")
    def test_readiness_checks_database(self, database):
        response = self.client.get("/api/v1/readiness")
        self.assertEqual(response.status_code, 200)
        database.cursor.return_value.__enter__.return_value.execute.assert_called_once_with("SELECT 1")


class BCVRateSelectionTests(TestCase):
    def setUp(self):
        cache.clear()
        self.addCleanup(cache.clear)

    def test_manual_catalog_rate_is_cached_and_not_overwritten(self):
        from apps.catalog.models import BCVRate
        from apps.catalog.services import fetch_bcv_rate

        record = BCVRate.objects.create(rate="123.4567", is_manual=True, source="manual")
        with patch("apps.bookings.bcv.fetch_bcv_rate") as fetch:
            self.assertEqual(fetch_bcv_rate().pk, record.pk)
            fetch.assert_not_called()
        self.assertEqual(BCVRate.get_current_rate(), Decimal(record.rate))
        record.rate = Decimal("234.5678")
        record.save()
        self.assertEqual(BCVRate.get_current_rate(), Decimal("234.5678"))

    @override_settings(BCV_AUTO_SYNC=True)
    def test_missing_daily_rate_synchronizes_once_and_caches(self):
        from apps.catalog.models import BCVRate

        with patch("apps.catalog.services.fetch_bcv_rate", side_effect=lambda: BCVRate.objects.create(rate="949.2226")) as fetch:
            self.assertEqual(BCVRate.get_current_rate(), Decimal("949.2226"))
            self.assertEqual(BCVRate.get_current_rate(), Decimal("949.2226"))
            fetch.assert_called_once_with()

    def test_current_rate_cache_expires_after_five_minutes(self):
        from apps.catalog.models import BCVRate

        record = BCVRate.objects.create(rate="949.2226")
        with patch("apps.catalog.models.cache.set", wraps=cache.set) as set_cache:
            self.assertEqual(BCVRate.get_current_rate(), Decimal("949.2226"))
        set_cache.assert_called_once_with(f"bcv:current:{timezone.localdate()}", record, 300)

    @override_settings(BCV_AUTO_SYNC=True)
    def test_recent_scheduled_sync_avoids_another_network_request(self):
        from apps.catalog.models import BCVRate

        BCVExchangeRate.objects.create(rate="949.2226", value_date=timezone.localdate())
        with patch("apps.catalog.services.fetch_bcv_rate") as fetch:
            self.assertEqual(BCVRate.get_current_rate(), Decimal("949.2226"))
            fetch.assert_not_called()

    def test_today_manual_rate_takes_precedence_over_synchronized_rate(self):
        from apps.catalog.models import BCVRate

        BCVExchangeRate.objects.create(rate="949.2226", value_date=timezone.localdate() + timedelta(days=3))
        manual = BCVRate.objects.create(rate="950.0000", is_manual=True, source="manual")
        self.assertEqual(BCVRate.get_latest_record(), manual)
        self.assertEqual(BCVRate.get_current_rate(), Decimal("950.0000"))

    @patch("apps.bookings.bcv.requests.get")
    def test_bcv_failure_uses_public_official_api(self, request):
        import requests
        from apps.bookings.bcv import fetch_bcv_rate

        response = MagicMock()
        response.json.return_value = {"promedio": 123.4567, "fechaActualizacion": timezone.localdate().isoformat() + "T12:00:00-04:00"}
        request.side_effect = [requests.exceptions.Timeout(), response]
        record = fetch_bcv_rate()
        self.assertEqual(record.rate, Decimal("123.4567"))
        self.assertEqual(record.source, "ve.dolarapi.com")

    @patch("apps.bookings.bcv.requests.get")
    def test_bcv_total_failure_preserves_last_database_rate(self, request):
        import requests
        from apps.bookings.bcv import fetch_bcv_rate

        previous = BCVExchangeRate.objects.create(value_date=timezone.localdate() - timedelta(days=2), rate="123.4567")
        request.side_effect = requests.exceptions.Timeout()
        self.assertEqual(fetch_bcv_rate().pk, previous.pk)

    @override_settings(PAGO_MOVIL_DEMO=False, PAGO_MOVIL_VES_PER_USD="100")
    def test_selects_latest_published_rate_even_with_future_value_date(self):
        today = timezone.localdate()
        BCVExchangeRate.objects.create(value_date=today - timedelta(days=1), rate="123.4567")
        BCVExchangeRate.objects.create(value_date=today + timedelta(days=1), rate="234.5678")
        self.assertEqual(str(pago_movil_ves_rate()), "234.5678")

    @override_settings(PAGO_MOVIL_DEMO=False, PAGO_MOVIL_VES_PER_USD="100")
    def test_uses_latest_published_rate_instead_of_configured_fallback(self):
        BCVExchangeRate.objects.create(value_date=timezone.localdate() + timedelta(days=1), rate="234.5678")
        self.assertEqual(str(pago_movil_ves_rate()), "234.5678")

    def test_catalog_and_summary_use_monday_rate_before_monday(self):
        from apps.catalog.models import BCVRate

        value_date = timezone.localdate() + timedelta(days=4)
        record = BCVRate.objects.create(rate="949.2226", value_date=value_date, source="bcv.org.ve")
        self.assertEqual(BCVRate.get_current_rate(), Decimal("949.2226"))
        response = self.client.get("/api/v1/bookings/summary", {"serviceId": "editorial", "selectedHours": 1})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["bcv_rate"], "949.2226")
        self.assertEqual(response.json()["rate_date"], record.value_date.isoformat())
        self.assertEqual(response.json()["deposit_30_ves"], "62648.69")

    def test_weekend_uses_latest_published_bcv_not_last_disabled_day(self):
        from apps.catalog.models import BCVRate

        saturday = date(2026, 12, 26)
        monday = date(2026, 12, 28)
        old = BCVExchangeRate.objects.create(value_date=date(2026, 12, 23), rate="948.9664", source="bcv.org.ve")
        BCVRate.objects.create(rate="949.2226", value_date=monday, source="bcv.org.ve")
        self.assertEqual(saturday.weekday(), 5)
        self.assertEqual(BCVRate.get_latest_record().rate, Decimal("949.2226"))
        self.assertEqual(str(pago_movil_ves_rate()), "949.2226")
        self.assertEqual(Decimal(str(old.rate)), Decimal("948.9664"))

    def test_newer_legacy_rate_is_used_for_booking_and_cache(self):
        from apps.catalog.models import BCVRate

        today = timezone.localdate()
        BCVRate.objects.create(rate="948.9664", value_date=today - timedelta(days=2), source="bcv.org.ve")
        latest = BCVExchangeRate.objects.create(rate="949.2226", value_date=today + timedelta(days=3), source="bcv.org.ve")
        self.assertEqual(BCVRate.get_current_rate(), Decimal("949.2226"))
        self.assertEqual(BCVRate.get_current_rate(), Decimal("949.2226"))
        response = self.client.get("/api/v1/bookings/summary", {"serviceId": "editorial", "selectedHours": 1})
        self.assertEqual(response.json()["bcv_rate"], "949.2226")
        self.assertEqual(response.json()["rate_date"], latest.value_date.isoformat())

    def test_newer_alternative_rate_is_not_hidden_by_older_official_rate(self):
        from apps.catalog.models import BCVRate

        today = timezone.localdate()
        BCVRate.objects.create(rate="948.9664", value_date=today - timedelta(days=2), source="bcv.org.ve")
        latest = BCVExchangeRate.objects.create(rate="949.2226", value_date=today, source="ve.dolarapi.com")
        self.assertEqual(BCVRate.get_latest_record(), latest)

    def test_older_fallback_does_not_replace_latest_published_rate(self):
        from apps.catalog.models import BCVRate
        from apps.catalog.services import fetch_bcv_rate

        current = BCVRate.objects.create(rate="949.2226", value_date=timezone.localdate() + timedelta(days=4), source="bcv.org.ve")
        older = BCVExchangeRate(value_date=timezone.localdate(), rate=Decimal("948.9664"), source="ve.dolarapi.com")
        with patch("apps.bookings.bcv.fetch_bcv_rate", return_value=older):
            self.assertEqual(fetch_bcv_rate().pk, current.pk)
        current.refresh_from_db()
        self.assertEqual(current.rate, Decimal("949.2226"))

    @override_settings(PAGO_MOVIL_DEMO=False, PAGO_MOVIL_VES_PER_USD="100")
    def test_old_synchronized_rate_does_not_fall_back_silently(self):
        BCVExchangeRate.objects.create(value_date=timezone.localdate() - timedelta(days=11), rate="123.4567")
        self.assertIsNone(pago_movil_ves_rate())

    @patch("apps.bookings.bcv.requests.get")
    def test_synchronization_saves_and_updates_value_date(self, request):
        value_date = timezone.localdate() + timedelta(days=1)
        response = request.return_value
        response.status_code = 200
        response.content = b"valid"
        response.text = (
            '<div id="dolar"><strong>123,456789</strong></div>'
            f'<span property="dc:date" content="{value_date.isoformat()}T00:00:00-04:00">fecha</span>'
        )
        sync_bcv_rate()
        sync_bcv_rate()
        self.assertEqual(BCVExchangeRate.objects.count(), 1)
        self.assertEqual(str(BCVExchangeRate.objects.get().rate), "123.4568")

    @override_settings(CRON_SECRET_TOKEN="test-cron")
    @patch("apps.core.views.sync_bcv_rate")
    def test_sync_endpoint_reports_success(self, sync):
        sync.return_value = BCVExchangeRate(value_date=date(2026, 12, 28), rate="123.4567")
        response = self.client.post("/api/tasks/sync-bcv/", HTTP_AUTHORIZATION="Bearer test-cron")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["value_date"], "2026-12-28")
        sync.assert_called_once_with()

    @override_settings(CRON_SECRET_TOKEN="test-cron")
    @patch("apps.core.views.sync_bcv_rate")
    def test_sync_endpoint_accepts_authenticated_post_without_csrf_cookie(self, sync):
        sync.return_value = BCVExchangeRate(value_date=timezone.localdate(), rate="123.4567")
        client = HttpClient(enforce_csrf_checks=True)
        self.assertEqual(client.post("/api/tasks/sync-bcv/", HTTP_AUTHORIZATION="Bearer test-cron").status_code, 200)
        self.assertEqual(client.get("/api/tasks/sync-bcv/", HTTP_AUTHORIZATION="Bearer test-cron").status_code, 405)
        self.assertEqual(client.post("/api/tasks/sync-bcv/").status_code, 403)


@override_settings(
    SEASON_MULTIPLIER=1.0,
    EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend",
    DEFAULT_FROM_EMAIL="reservas@example.com",
    PAGO_MOVIL_DEMO=False,
)
class BookingApiTests(TestCase):
    def setUp(self):
        self.client = HttpClient()
        cache.clear()
        self.gallery_storage = GalleryImage._meta.get_field("storage_key").storage
        self.gallery_storage_temp = tempfile.TemporaryDirectory()
        original_gallery_backend = self.gallery_storage.backend
        self.gallery_storage.backend = FileSystemStorage(location=self.gallery_storage_temp.name)
        self.addCleanup(self.gallery_storage_temp.cleanup)
        self.addCleanup(setattr, self.gallery_storage, "backend", original_gallery_backend)
        get_user_model().objects.create_superuser(
            username="admin",
            email="admin@example.com",
            password="admin-password",
        )
        login = self.post_json("/api/v1/admin/login", {
            "username": "admin", "password": "admin-password"
        })
        self.assertEqual(login.status_code, 200)
        self.admin_headers = {}

    def test_admin_modules_share_latest_bcv_and_pending_payment_context(self):
        from apps.catalog.models import BCVRate

        BCVRate.objects.create(rate="949.2226", value_date=timezone.localdate() + timedelta(days=4))
        response = self.client.get("/gestion/pagos/")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context["admin_bcv_rate"].rate, Decimal("949.2226"))
        self.assertContains(response, 'class="workspace-rate-footer"')
        self.assertContains(response, 'data-admin-module="payments"')

    def test_admin_modules_render_workspace_and_remain_without_cop(self):
        routes = {
            "pagos": ("/gestion/pagos/", "admin-payments-module"),
            "agenda": ("/gestion/agenda/", "master-calendar-panel"),
            "notificaciones": ("/gestion/notificaciones/", "admin-notifications-module"),
            "albumes": ("/gestion/albumes/", "admin-albums-layout"),
            "experiencia": ("/gestion/experiencia/", "experience-editor-form"),
            "ajustes": ("/gestion/ajustes/", "admin-settings-form"),
            "portafolio": ("/gestion/portafolio/", "admin-portfolio-editor"),
            "presupuesto": ("/gestion/presupuesto/", "admin-pricing-form"),
        }
        for name, (route, marker) in routes.items():
            with self.subTest(module=name):
                response = self.client.get(route)
                self.assertEqual(response.status_code, 200)
                content = response.content.decode()
                self.assertIn(marker, content)
                self.assertIn('admin-workspace', content)
                if name == "ajustes":
                    self.assertIn('Tasa manual fronteriza: COP por 1 VES', content)
                    self.assertIn('settings-cop_per_ves', content)

    def test_admin_navigation_switch_is_only_shown_to_admins(self):
        admin_home = self.client.get("/")
        self.assertContains(admin_home, 'aria-label="Volver al panel administrativo"')
        self.assertContains(admin_home, 'href="/gestion/resumen/"')

        admin_dashboard = self.client.get("/gestion/resumen/")
        self.assertContains(admin_dashboard, 'aria-label="Volver al sitio web"')
        self.assertContains(admin_dashboard, 'href="/"')
        admin_dashboard_html = admin_dashboard.content.decode()
        self.assertLess(admin_dashboard_html.index('id="admin-logout"'), admin_dashboard_html.index("data-season-indicator"))
        self.assertLess(admin_dashboard_html.index("data-season-indicator"), admin_dashboard_html.index("data-theme-toggle"))
        self.assertContains(self.client.get("/gestion/agenda/"), 'aria-label="Volver al sitio web"')

        self.client.logout()
        self.assertNotContains(self.client.get("/"), 'aria-label="Volver al panel administrativo"')

        client_user = get_user_model().objects.create_user(
            username="ordinary-client", password="client-password"
        )
        self.client.force_login(client_user)
        self.assertNotContains(self.client.get("/"), 'aria-label="Volver al panel administrativo"')

    def test_summary_dashboard_refresh_reports_latest_rate_and_pending_payments(self):
        from apps.catalog.models import BCVRate

        BCVRate.objects.create(rate="949.2226", value_date=timezone.localdate() + timedelta(days=4))
        customer = Client.objects.create(name="Resumen", email="summary-dashboard@example.com")
        appointment = Appointment.objects.create(client=customer, service=Service.objects.get(pk="portrait"),
            date=timezone.localdate(), time_slot="09:00", selected_hours=1, status=Appointment.Status.EDITING,
            total_amount=150, deposit_amount=45, balance_due=105)
        payment = Payment.objects.create(appointment=appointment, amount=45, amount_usd="45.30", status=Payment.Status.REVIEW)
        NotificationDelivery.objects.create(appointment=appointment, channel="email", event_type="booking_received",
            idempotency_key="summary-sent", recipient=customer.email, status=NotificationDelivery.Status.SENT)
        response = self.client.get("/gestion/resumen/")
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'class="admin-home"')
        self.assertContains(response, 'href="/gestion/agenda/?new=1"')
        self.assertContains(response, 'data-summary-badge="payments"')
        self.assertContains(response, 'id="admin-income-sparkline"')
        metrics = self.client.get("/api/v1/admin/kpis").json()
        self.assertEqual(metrics["bcv"]["rate"], "949.2226")
        self.assertEqual(metrics["operations"]["payments_to_review"], 1)
        self.assertEqual(metrics["operations"]["notifications_sent"], 1)
        payment.status = Payment.Status.SUCCEEDED
        payment.save(update_fields=["status"])
        refreshed = self.client.get("/api/v1/admin/kpis").json()
        self.assertEqual(refreshed["operations"]["payments_to_review"], 0)
        self.assertEqual(refreshed["monthlyIncome"], 45.30)

    def test_admin_views_agree_on_newest_published_bcv_rate(self):
        from apps.catalog.models import BCVRate

        today = timezone.localdate()
        BCVRate.objects.create(rate="948.9664", value_date=today - timedelta(days=2), source="bcv.org.ve")
        latest = BCVExchangeRate.objects.create(rate=Decimal("949.2226"), value_date=today + timedelta(days=3), source="bcv.org.ve")
        summary = self.client.get("/gestion/resumen/")
        settings_response = self.client.get("/gestion/ajustes/")
        payments = self.client.get("/gestion/pagos/")
        metrics = self.client.get("/api/v1/admin/kpis").json()
        self.assertEqual(summary.context["summary_bcv_rate"].rate, latest.rate)
        self.assertEqual(summary.context["admin_bcv_rate"].rate, latest.rate)
        self.assertEqual(settings_response.context["bcv_current_rate"].rate, latest.rate)
        self.assertEqual(payments.context["admin_bcv_rate"].rate, latest.rate)
        self.assertEqual(metrics["bcv"]["rate"], "949.2226")

    def test_summary_displays_operational_counts(self):
        client_record = Client.objects.create(name="Cliente", email="operations@example.com")
        appointment = Appointment.objects.create(
            client=client_record, service=Service.objects.get(pk="portrait"), date=timezone.localdate(),
            time_slot="09:00", selected_hours=1, status=Appointment.Status.EDITING,
            total_amount=100, deposit_amount=30, balance_due=70,
        )
        Payment.objects.create(appointment=appointment, amount=30, status=Payment.Status.REVIEW)
        NotificationDelivery.objects.create(
            appointment=appointment, channel=NotificationDelivery.Channel.EMAIL, event_type="booking_received",
            idempotency_key="operations-test", recipient="operations@example.com", status=NotificationDelivery.Status.FAILED,
        )
        response = self.client.get("/gestion/resumen/")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context["payments_to_review"], 1)
        self.assertEqual(response.context["sessions_editing"], 1)
        self.assertEqual(response.context["notifications_failed"], 1)
        self.assertEqual(response.context["notifications_overdue"], 0)

    def test_settings_shows_current_and_future_bcv_rates(self):
        today = timezone.localdate()
        BCVExchangeRate.objects.create(value_date=today, rate="123.4567")
        BCVExchangeRate.objects.create(value_date=today + timedelta(days=1), rate="234.5678")
        response = self.client.get("/gestion/ajustes/")
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Tasa de cambio BCV")
        self.assertEqual(str(response.context["bcv_current_rate"].rate), "234.5678")
        self.assertEqual(str(response.context["bcv_future_rate"].rate), "234.5678")

    def test_payment_keeps_bcv_rate_after_later_update(self):
        rate = BCVExchangeRate.objects.create(value_date=timezone.localdate(), rate="123.4567")
        response = self.submit_payment_proof(self.payload(), "987654321")
        self.assertEqual(response.status_code, 201)
        payment = Payment.objects.get(pk=response.json()["paymentId"])
        self.assertEqual(str(payment.ves_rate_applied), "123.4567")
        self.assertEqual(payment.reference, "987654321")
        appointment = payment.appointment
        self.assertEqual(appointment.total_usd, appointment.deposit_usd + appointment.balance_due_usd)
        self.assertEqual(appointment.bcv_rate, payment.ves_rate_applied)
        self.assertEqual(appointment.receipt_image.name, payment.evidence.name)
        rate.rate = "234.5678"
        rate.save()
        payment.refresh_from_db()
        self.assertEqual(str(payment.ves_rate_applied), "123.4567")

    def test_payment_uses_financial_half_up_rounding_for_ves(self):
        BCVExchangeRate.objects.create(value_date=timezone.localdate(), rate="1.0010")
        reservation = self.payload(pricing={"serviceId": "portrait", "selectedHours": 1, "addonIds": []})
        response = self.submit_payment_proof(reservation, "987654321")
        self.assertEqual(response.status_code, 201)
        payment = Payment.objects.get(pk=response.json()["paymentId"])
        self.assertEqual(payment.amount, 45)
        self.assertEqual(str(payment.expected_amount_ves), "45.05")

    def test_booking_summary_uses_catalog_price_and_decimal_rate(self):
        from apps.catalog.models import BCVRate, PortfolioSettings

        cache.clear()
        PortfolioSettings.objects.update_or_create(
            pk=1, defaults={"cop_per_ves": "3.0000", "cop_per_usd": 3400},
        )
        BCVRate.objects.create(rate="123.4567", source="manual", is_manual=True)
        response = self.client.get("/api/v1/bookings/summary", {"serviceId": "portrait", "selectedHours": 1, "total_usd": "1"})
        self.assertEqual(response.status_code, 200)
        body = response.json()
        self.assertEqual(body["total_usd"], "150.00")
        self.assertEqual(body["deposit_30_usd"], "45.00")
        self.assertEqual(body["balance_70_usd"], "105.00")
        self.assertEqual(body["balance_70_cop"], "38900")
        self.assertEqual(body["balance_70_cash_usd"], "11.44")
        self.assertEqual(body["bcv_rate"], "123.4567")
        self.assertTrue(body["rate_is_manual"])

    def test_ves_balance_is_converted_to_configured_cop_rate(self):
        from apps.catalog.models import PortfolioSettings
        from apps.catalog.services import convert_ves_to_cop

        PortfolioSettings.objects.update_or_create(pk=1, defaults={"cop_per_ves": "3.0000"})
        self.assertEqual(str(convert_ves_to_cop("27000")), "81000")
        self.assertEqual(str(convert_ves_to_cop("53236.23")), "159700")

    def test_existing_deposit_requires_owner_and_csrf(self):
        self.client.logout()
        response = self.client.post("/api/v1/payments/deposit", {"appointmentId": "invalid"})
        self.assertEqual(response.status_code, 401)
        secure_client = HttpClient(enforce_csrf_checks=True)
        self.assertEqual(secure_client.post("/api/v1/payments/deposit", {}).status_code, 403)

    def test_balance_payment_requires_finished_session_and_is_single_use(self):
        client_record = Client.objects.create(name="Saldo", email="balance@example.com")
        appointment = Appointment.objects.create(
            client=client_record, service=Service.objects.get(pk="portrait"),
            date=timezone.localdate() + timedelta(days=1), time_slot="09:00", selected_hours=1,
            status=Appointment.Status.CONFIRMED, total_amount=150, deposit_amount=45, balance_due=105,
            total_usd="150", deposit_usd="45", balance_due_usd="105", deposit_paid_at=timezone.now(),
        )
        endpoint = f"/api/v1/admin/bookings/{appointment.pk}/balance"
        payload = {"paymentMethod": "cash", "sessionCompleted": True}
        self.assertEqual(self.post_json(endpoint, {**payload, "paymentMethod": "pago_movil", "currency": "VES"}).status_code, 400)
        self.assertEqual(self.post_json(endpoint, payload).status_code, 409)
        appointment.date = timezone.localdate() - timedelta(days=1)
        appointment.save(update_fields=["date"])
        self.assertEqual(self.post_json(endpoint, payload).status_code, 200)
        appointment.refresh_from_db()
        self.assertEqual(appointment.status, Appointment.Status.COMPLETED)
        payment = appointment.payments.get()
        self.assertTrue(payment.verified)
        self.assertEqual(payment.payment_type, Payment.Type.BALANCE)
        self.assertEqual(self.post_json(endpoint, payload).status_code, 409)
        metrics = self.client.get("/api/v1/admin/kpis").json()
        self.assertEqual(metrics["activeAppointments"], 0)
        self.assertEqual(metrics["conversion"], 100)

    def test_fractional_deposit_is_preserved_in_portal_and_admin(self):
        service = Service.objects.get(pk="portrait")
        service.base_price = 151
        service.save(update_fields=["base_price"])
        reservation = self.payload(pricing={"serviceId": "portrait", "selectedHours": 1, "addonIds": []})
        hold = self.post_json("/api/v1/bookings/hold", reservation).json()
        response = self.submit_payment_proof(reservation, "6655443322", amount=hold["depositVes"], hold_token=hold["holdToken"])
        self.assertEqual(response.status_code, 201)
        self.assertEqual(response.json()["appointment"]["depositAmount"], 45.30)
        self.assertEqual(response.json()["appointment"]["balanceDue"], 105.70)
        self.assertEqual(response.json()["payment"]["amount"], 45.30)
        items = self.client.get("/api/v1/admin/appointments").json()["items"]
        self.assertEqual(items[0]["depositAmount"], 45.30)
        self.assertEqual(items[0]["balanceDue"], 105.70)
        self.assertEqual(items[0]["payments"][0]["amount"], 45.30)
        review = self.post_json(f"/api/v1/admin/payments/{response.json()['paymentId']}/review", {"decision": "approve"})
        self.assertEqual(review.status_code, 200)
        self.assertEqual(self.client.get("/api/v1/admin/kpis").json()["monthlyIncome"], 45.30)

    def test_legacy_currency_archive_preserves_rate_only_record(self):
        from importlib import import_module
        from types import SimpleNamespace

        payment_model, audit_model = MagicMock(), MagicMock()
        payment_model.objects.using.return_value.exclude.return_value.iterator.return_value = [
            SimpleNamespace(pk="legacy-payment", appointment_id="legacy-appointment", amount_cop=None, cop_rate_applied=3500),
        ]
        migration_apps = MagicMock()
        migration_apps.get_model.side_effect = [payment_model, audit_model]
        editor = SimpleNamespace(connection=SimpleNamespace(alias="default"))
        import_module("apps.bookings.migrations.0020_remove_cop_payment_fields").archive_legacy_amounts(migration_apps, editor)
        payment_model.objects.using.return_value.exclude.assert_called_once_with(amount_cop__isnull=True, cop_rate_applied__isnull=True)
        details = audit_model.objects.using.return_value.create.call_args.kwargs["details"]
        self.assertEqual(details["legacyRate"], 3500)
        self.assertIsNone(details["legacyAmount"])

    def test_horizontal_booking_has_two_summary_columns_without_cop(self):
        from bs4 import BeautifulSoup

        response = self.client.get("/reservar/")
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'id="payment-label">Pago Móvil / Transferencia en Bs (VES)</span>')
        self.assertNotContains(response, "Bolívares")
        soup = BeautifulSoup(response.content, "html.parser")
        columns = soup.select(".booking-summary-columns > section")
        self.assertEqual(len(columns), 2)
        self.assertIsNotNone(columns[1].select_one("#wizard-next"))
        self.assertIsNotNone(columns[1].select_one("#summary-balance-usd"))
        self.assertIsNotNone(columns[0].select_one("#summary-total-ves"))
        self.assertNotRegex(soup.select_one("#booking").get_text(), r"\bCOP\b")

    def test_horizontal_schedule_exposes_reference_times(self):
        future = timezone.localdate() + timedelta(days=3)
        response = self.client.get("/api/v1/calendar", {"month": future.strftime("%Y-%m"), "hours": 1, "schedule": "booking"})
        self.assertEqual(response.status_code, 200)
        day = next(item for item in response.json()["days"] if item["date"] == future.isoformat())
        self.assertEqual([slot["timeSlot"] for slot in day["slots"]], ["09:00", "10:30", "12:00", "13:30", "15:00", "16:30", "18:00"])
        slots = self.client.get("/api/v1/slots", {"date": future.isoformat(), "hours": 1, "schedule": "booking"}).json()["slots"]
        self.assertEqual([slot["timeSlot"] for slot in slots], ["09:00", "10:30", "12:00", "13:30", "15:00", "16:30", "18:00"])

    def test_prepayment_hold_excludes_other_sessions_and_expires(self):
        from apps.bookings.models import BookingSlotHold

        reservation = self.payload(pricing={"serviceId": "portrait", "selectedHours": 1, "addonIds": []})
        first = self.post_json("/api/v1/bookings/hold", reservation)
        self.assertEqual(first.status_code, 200)
        repeated = self.post_json("/api/v1/bookings/hold", reservation)
        self.assertEqual(repeated.json()["holdToken"], first.json()["holdToken"])
        other = HttpClient()
        self.assertEqual(other.post("/api/v1/bookings/hold", data=json.dumps(reservation), content_type="application/json").status_code, 409)
        held_slot = next(slot for slot in public_slots(date.fromisoformat(reservation["date"]), 1) if slot["timeSlot"] == reservation["timeSlot"])
        self.assertFalse(held_slot["available"])
        hold = BookingSlotHold.objects.get()
        self.assertLessEqual(hold.expires_at - timezone.now(), timedelta(minutes=15))
        hold.expires_at = timezone.now() - timedelta(seconds=1)
        hold.save(update_fields=["expires_at"])
        self.assertEqual(other.post("/api/v1/bookings/hold", data=json.dumps(reservation), content_type="application/json").status_code, 200)

    def test_hold_requires_exact_deposit_and_preserves_rate(self):
        from apps.catalog.models import BCVRate
        from apps.bookings.models import BookingSlotHold

        rate = BCVRate.objects.create(rate="123.4567")
        reservation = self.payload(pricing={"serviceId": "portrait", "selectedHours": 1, "addonIds": []})
        hold = self.post_json("/api/v1/bookings/hold", reservation).json()
        self.assertEqual(hold["summary"]["bcv_rate"], "123.4567")
        self.assertEqual(hold["summary"]["deposit_30_usd"], "45.00")
        rate.rate = Decimal("234.5678")
        rate.save()
        token = self.email_verification_token(reservation["client"]["email"])
        short = self.submit_payment_proof(reservation, "987654321", amount="1.00", verification_token=token, hold_token=hold["holdToken"])
        self.assertEqual(short.status_code, 409)
        self.assertEqual(Appointment.objects.count(), 0)
        self.assertEqual(BookingSlotHold.objects.count(), 1)
        paid = self.submit_payment_proof(reservation, "987654321", amount=hold["depositVes"], verification_token=token, hold_token=hold["holdToken"])
        self.assertEqual(paid.status_code, 201)
        payment = Payment.objects.get()
        self.assertEqual(payment.ves_rate_applied, Decimal("123.4567"))
        self.assertEqual(payment.appointment.bcv_rate_applied, Decimal("123.4567"))
        self.assertEqual(BookingSlotHold.objects.count(), 0)

    def payload(self, **overrides):
        values = {
            "date": (timezone.localdate() + timedelta(days=4)).isoformat(),
            "timeSlot": "14:00",
            "location": "studio",
            "policyAccepted": True,
            "client": {
                "name": "Persona de prueba",
                "email": "person@example.com",
                "phone": "+584121234567",
                "cedula": "V12345678",
            },
            "pricing": {"serviceId": "wedding", "selectedHours": 4, "addonIds": ["makeup", "drone"]},
        }
        values.update(overrides)
        return values

    def post_json(self, path, payload, **extra):
        return self.client.post(path, data=json.dumps(payload), content_type="application/json", **extra)

    def email_verification_token(self, email):
        phone = "+584121234567"
        sent = self.post_json("/api/v1/email-verification/send", {"email": email, "phone": phone})
        self.assertEqual(sent.status_code, 200)
        code = re.search(r"\b\d{6}\b", mail.outbox[-1].body).group()
        verified = self.post_json("/api/v1/email-verification/verify", {"email": email, "phone": phone, "code": code})
        self.assertEqual(verified.status_code, 200)
        return verified.json()["verificationToken"]

    def whatsapp_verification_token(self, phone="+584121234567", cedula="V12345678"):
        sent = self.post_json("/api/v1/whatsapp-verification/send", {"phone": phone, "cedula": cedula})
        self.assertEqual(sent.status_code, 200)
        code = sent.json()["testCode"]
        verified = self.post_json("/api/v1/whatsapp-verification/verify", {
            "phone": phone, "cedula": cedula, "code": code
        })
        self.assertEqual(verified.status_code, 200)
        return verified.json()["verificationToken"]

    def submit_payment_proof(
        self, reservation, reference, amount="19.500,50", sender_phone="+584121234567", verification_token=None, hold_token=None
    ):
        if verification_token is None:
            verification_token = self.email_verification_token(reservation["client"]["email"])
        return self.client.post("/api/v1/payments/submit", {
            "reservation": json.dumps(reservation),
            "verificationToken": verification_token,
            "holdToken": hold_token or "",
            "reference": reference,
            "amount": amount,
            "senderPhone": sender_phone,
            "senderBank": "0105 - Banco Mercantil",
            "evidence": SimpleUploadedFile(
                "capture.png", b"\x89PNG\r\n\x1a\nproof", content_type="image/png"
            ),
        })

    def test_email_verification_code_is_required_and_single_use(self):
        phone = "+584121234567"
        sent = self.post_json("/api/v1/email-verification/send", {"email": "person@example.com", "phone": phone})
        self.assertEqual(sent.status_code, 200)
        self.assertEqual(len(mail.outbox), 1)
        self.assertEqual(mail.outbox[0].to, ["person@example.com"])
        code = re.search(r"\b\d{6}\b", mail.outbox[0].body).group()
        html_message = mail.outbox[0].alternatives[0][0]
        self.assertIn(f">{code}</div>", html_message)
        self.assertIn("EUSNOLIA FOTOGRAFÍA", html_message)
        self.assertIn("Hola,", mail.outbox[0].body)
        self.assertIn("Hola,", html_message)
        self.assertNotIn("Volver a la página para verificar", html_message)
        self.assertNotIn("<a ", html_message)

        invalid = self.post_json("/api/v1/email-verification/verify", {
            "email": "person@example.com", "phone": phone, "code": "000000" if code != "000000" else "111111"
        })
        self.assertEqual(invalid.status_code, 400)
        verified = self.post_json("/api/v1/email-verification/verify", {
            "email": "person@example.com", "phone": phone, "code": code
        })
        self.assertEqual(verified.status_code, 200)
        self.assertTrue(verified.json()["verificationToken"])
        self.assertNotIn(code, json.dumps(verified.json()))

        reused = self.post_json("/api/v1/email-verification/verify", {
            "email": "person@example.com", "phone": phone, "code": code
        })
        self.assertEqual(reused.status_code, 400)

    def test_booking_email_verification_requires_a_valid_phone(self):
        missing_phone = self.post_json("/api/v1/email-verification/send", {"email": "person@example.com"})
        invalid_phone = self.post_json("/api/v1/email-verification/send", {
            "email": "person@example.com", "phone": "not-a-phone"
        })
        self.assertEqual(missing_phone.status_code, 400)
        self.assertEqual(invalid_phone.status_code, 400)

        sent = self.post_json("/api/v1/email-verification/send", {
            "email": "person@example.com", "phone": "+584121234567"
        })
        code = re.search(r"\b\d{6}\b", mail.outbox[-1].body).group()
        missing_phone_verification = self.post_json("/api/v1/email-verification/verify", {
            "email": "person@example.com", "code": code
        })
        self.assertEqual(sent.status_code, 200)
        self.assertEqual(missing_phone_verification.status_code, 400)

    @override_settings(DEBUG=True)
    def test_cash_booking_requires_email_and_whatsapp_verification_and_waits_for_approval(self):
        reservation = self.payload(client={
            "name": "Cliente en efectivo",
            "email": "cash-booking@example.com",
            "phone": "+584121234567",
            "cedula": "V12345678",
            "notificationConsent": {"email": False, "whatsapp": False},
        })
        missing_token = self.post_json("/api/v1/bookings/cash", {"reservation": reservation})
        self.assertEqual(missing_token.status_code, 403)

        verification_token = self.email_verification_token(reservation["client"]["email"])
        missing_whatsapp = self.post_json("/api/v1/bookings/cash", {
            "reservation": reservation,
            "verificationToken": verification_token,
        })
        self.assertEqual(missing_whatsapp.status_code, 403)
        whatsapp_token = self.whatsapp_verification_token()
        response = self.post_json("/api/v1/bookings/cash", {
            "reservation": reservation,
            "verificationToken": verification_token,
            "whatsappVerificationToken": whatsapp_token,
        })

        self.assertEqual(response.status_code, 201)
        result = response.json()
        appointment = Appointment.objects.get(pk=result["appointment"]["id"])
        self.assertEqual(appointment.status, Appointment.Status.PENDING_APPROVAL)
        self.assertTrue(appointment.cash_due_at_session)
        self.assertTrue(result["appointment"]["cashDueAtSession"])
        self.assertGreater(appointment.expires_at, timezone.now())
        self.assertEqual(appointment.deposit_amount, 0)
        self.assertEqual(appointment.balance_due, appointment.total_amount)
        self.assertFalse(Payment.objects.filter(appointment=appointment).exists())
        self.assertTrue(SlotLock.objects.filter(appointment=appointment).exists())
        self.assertNotIn("copPerUsd", result)
        self.assertNotIn("totalCop", result)
        self.assertEqual(result["totalUsd"], str(appointment.total_amount))
        self.assertIsNotNone(EmailVerification.objects.get(email=reservation["client"]["email"]).consumed_at)
        client = Client.objects.get(email=reservation["client"]["email"])
        self.assertTrue(client.whatsapp_verificado)
        self.assertEqual(client.cedula, "V12345678")
        self.assertEqual(client.telefono_whatsapp, "+584121234567")
        bypass = self.client.patch(
            f"/api/v1/admin/appointments/{appointment.id}/status",
            data=json.dumps({"status": Appointment.Status.CONFIRMED}),
            content_type="application/json",
            **self.admin_headers,
        )
        self.assertEqual(bypass.status_code, 409)
        appointment.refresh_from_db()
        self.assertEqual(appointment.status, Appointment.Status.PENDING_APPROVAL)

    @override_settings(DEBUG=True)
    def test_whatsapp_otp_expires_after_three_failed_attempts(self):
        sent = self.post_json("/api/v1/whatsapp-verification/send", {
            "phone": "+584121234567", "cedula": "V12345678"
        })
        self.assertEqual(sent.status_code, 200)
        code = sent.json()["testCode"]
        for _attempt in range(3):
            invalid = self.post_json("/api/v1/whatsapp-verification/verify", {
                "phone": "+584121234567", "cedula": "V12345678", "code": "000000" if code != "000000" else "111111"
            })
            self.assertEqual(invalid.status_code, 400)
        challenge = CodigoVerificacionWhatsApp.objects.get(telefono="+584121234567")
        self.assertEqual(challenge.intentos_fallidos, 3)
        rejected = self.post_json("/api/v1/whatsapp-verification/verify", {
            "phone": "+584121234567", "cedula": "V12345678", "code": code
        })
        self.assertEqual(rejected.status_code, 400)

    @override_settings(
        DEBUG=False,
        WHATSAPP_ACCESS_TOKEN="meta-test-token",
        WHATSAPP_PHONE_NUMBER_ID="1234567890",
        WHATSAPP_API_VERSION="v23.0",
        WHATSAPP_OTP_TEMPLATE_NAME="verification_code",
        WHATSAPP_OTP_TEMPLATE_LANGUAGE="es",
        WHATSAPP_OTP_SIMULATE=False,
    )
    @patch("apps.accounts.services.whatsapp_service.requests.post")
    def test_whatsapp_otp_uses_meta_cloud_api_authentication_template(self, post_request):
        post_request.return_value = MagicMock(status_code=200)
        result = enviar_otp_whatsapp("+584121234567", "135790")

        self.assertEqual(result, {"sent": True, "simulated": False})
        post_request.assert_called_once()
        url = post_request.call_args.args[0]
        request = post_request.call_args.kwargs
        self.assertEqual(url, "https://graph.facebook.com/v23.0/1234567890/messages")
        self.assertEqual(request["headers"]["Authorization"], "Bearer meta-test-token")
        self.assertEqual(request["json"]["to"], "584121234567")
        components = request["json"]["template"]["components"]
        self.assertEqual(components[0]["parameters"][0]["text"], "135790")
        self.assertEqual(components[1]["parameters"][0]["text"], "135790")

    def test_cash_receipt_records_usd_only(self):
        appointment = Appointment.objects.create(
            client=Client.objects.create(name="Pago efectivo", email="cash-receipt@example.com"),
            service=Service.objects.get(pk="portrait"),
            date=timezone.localdate() + timedelta(days=2),
            time_slot="14:00",
            selected_hours=1,
            status=Appointment.Status.CONFIRMED,
            total_amount=150,
            deposit_amount=0,
            balance_due=150,
            cash_due_at_session=True,
        )
        payment = Payment.objects.create(
            appointment=appointment,
            amount=150,
            payment_method="cash",
            status=Payment.Status.CASH_PENDING,
        )
        response = self.post_json(
            f"/api/v1/admin/payments/{payment.id}/cash-received",
            {"currency": "USD"},
        )
        self.assertEqual(response.status_code, 200)
        payment.refresh_from_db()
        self.assertEqual(payment.status, Payment.Status.CASH_PAID)
        self.assertEqual(payment.received_currency, "USD")
        self.assertEqual(payment.received_amount, 150)
        self.assertEqual(payment.amount_usd, 150)
        self.assertTrue(payment.verified)

    def test_no_show_increments_strikes_and_blocks_after_repeat(self):
        client = Client.objects.create(name="Cliente ausente", email="no-show@example.com")
        appointments = [Appointment.objects.create(
            client=client,
            service=Service.objects.get(pk="portrait"),
            date=timezone.localdate() - timedelta(days=day),
            time_slot="14:00",
            selected_hours=1,
            status=Appointment.Status.CONFIRMED,
            total_amount=150,
            deposit_amount=0,
            balance_due=150,
        ) for day in (2, 1)]
        for appointment in appointments:
            response = self.client.patch(
                f"/api/v1/admin/appointments/{appointment.id}/status",
                data=json.dumps({"status": "NO_SHOW"}),
                content_type="application/json",
            )
            self.assertEqual(response.status_code, 200)
        client.refresh_from_db()
        self.assertEqual(client.strikes_inasistencia, 2)
        self.assertTrue(client.bloqueado_reservas)

    @override_settings(OTP_SEND_MAX_PER_EMAIL=1)
    def test_email_code_sends_are_throttled_and_rate_limit_keys_are_hashed(self):
        email = "rate-limited@example.com"
        first = self.post_json("/api/v1/email-verification/send", {"email": email, "phone": "+584121234567"})
        second = self.post_json("/api/v1/email-verification/send", {"email": email, "phone": "+584121234567"})
        self.assertEqual(first.status_code, 200)
        self.assertEqual(second.status_code, 429)
        self.assertIn("Retry-After", second)
        self.assertFalse(RateLimitBucket.objects.filter(key_hash__contains=email).exists())

    @override_settings(GALLERY_PIN_MAX_PER_GALLERY=2, GALLERY_PIN_MAX_PER_IP=20)
    def test_gallery_pin_is_throttled_after_configured_failures(self):
        appointment = Appointment.objects.create(
            client=Client.objects.create(name="PIN protegido", email="gallery-throttle@example.com"),
            service=Service.objects.get(pk="portrait"),
            date=timezone.localdate() + timedelta(days=4),
            time_slot="14:00",
            selected_hours=1,
            status=Appointment.Status.CONFIRMED,
            total_amount=150,
            deposit_amount=45,
            balance_due=105,
        )
        created = self.post_json("/api/v1/admin/galleries/create", {
            "appointmentId": str(appointment.id),
            "imageKeys": [],
        })
        self.assertEqual(created.status_code, 201)
        payload = {"galleryId": created.json()["gallery"]["id"], "pin": "0000"}

        self.assertEqual(self.post_json("/api/v1/gallery/access", payload).status_code, 403)
        self.assertEqual(self.post_json("/api/v1/gallery/access", payload).status_code, 403)
        blocked = self.post_json("/api/v1/gallery/access", payload)
        self.assertEqual(blocked.status_code, 429)
        self.assertIn("Retry-After", blocked)

    def test_booking_notifications_follow_channel_consent_and_status_events(self):
        reservation = self.payload()
        reservation["client"]["notificationConsent"] = {"email": True, "whatsapp": False}
        proof = self.submit_payment_proof(reservation, "77770001")
        self.assertEqual(proof.status_code, 201)

        client_record = Client.objects.get(email=reservation["client"]["email"])
        self.assertIsNotNone(client_record.email_notifications_consented_at)
        self.assertIsNone(client_record.whatsapp_notifications_consented_at)
        receipt = NotificationDelivery.objects.get(
            channel=NotificationDelivery.Channel.EMAIL,
            event_type="booking_received",
        )
        self.assertEqual(receipt.event_type, "booking_received")
        self.assertIsNotNone(receipt.consent_recorded_at)
        self.assertEqual(
            NotificationDelivery.objects.get(event_type="deposit_due").status,
            NotificationDelivery.Status.CANCELLED,
        )
        self.assertFalse(NotificationDelivery.objects.filter(channel=NotificationDelivery.Channel.WHATSAPP).exists())

        with patch("apps.bookings.notifications.send_mail", return_value=1):
            self.assertEqual(process_due_notifications(), 1)
        receipt.refresh_from_db()
        self.assertEqual(receipt.status, NotificationDelivery.Status.SENT)

        payment_id = proof.json()["paymentId"]
        approved = self.post_json(
            f"/api/v1/admin/payments/{payment_id}/review", {"decision": "approve"}, **self.admin_headers
        )
        self.assertEqual(approved.status_code, 200)
        self.assertTrue(NotificationDelivery.objects.filter(event_type="payment_approved").exists())
        self.assertTrue(NotificationDelivery.objects.filter(event_type="reminder_48h").exists())

        appointment_id = proof.json()["appointment"]["id"]
        cancelled = self.client.patch(
            f"/api/v1/admin/appointments/{appointment_id}/status",
            data=json.dumps({"status": Appointment.Status.CANCELLED}),
            content_type="application/json",
            **self.admin_headers,
        )
        self.assertEqual(cancelled.status_code, 200)
        self.assertTrue(NotificationDelivery.objects.filter(event_type="booking_cancelled").exists())
        self.assertEqual(
            NotificationDelivery.objects.get(event_type="payment_approved").status,
            NotificationDelivery.Status.CANCELLED,
        )
        self.assertFalse(NotificationDelivery.objects.filter(
            event_type__in=["reminder_7d", "reminder_48h", "reminder_24h", "reminder_same_day"],
            status=NotificationDelivery.Status.QUEUED,
        ).exists())

    @override_settings(NOTIFICATIONS_SYNC=True)
    def test_synchronous_notifications_run_after_commit_without_blocking_on_failure(self):
        client_record = Client.objects.create(
            name="Cliente síncrono",
            email="sync-notification@example.com",
            email_notifications_consented_at=timezone.now(),
        )
        appointment = Appointment.objects.create(
            client=client_record,
            service=Service.objects.get(pk="portrait"),
            date=timezone.localdate() + timedelta(days=4),
            time_slot="14:00",
            selected_hours=1,
            status=Appointment.Status.CONFIRMED,
            total_amount=150,
            deposit_amount=45,
            balance_due=105,
        )

        with patch(
            "apps.bookings.notifications.process_due_notifications",
            side_effect=RuntimeError("fallo externo simulado"),
        ) as process_due:
            with self.captureOnCommitCallbacks(execute=True) as callbacks:
                deliveries = enqueue_notification(appointment, "booking_confirmed", "sync-test")

        self.assertEqual(len(callbacks), 1)
        process_due.assert_called_once_with(
            limit=1,
            delivery_ids=(deliveries[0].pk,),
            reconcile=False,
        )

    @override_settings(
        BOOKING_ALERT_EMAIL="studio@example.com",
        BOOKING_ALERT_WHATSAPP="+584120000000",
        WHATSAPP_ACCESS_TOKEN="test-token",
        WHATSAPP_PHONE_NUMBER_ID="test-phone-number-id",
        PUBLIC_SITE_URL="https://studio.example.com",
    )
    def test_booking_receipt_alerts_studio_on_configured_channels_without_client_consent(self):
        reservation = self.payload()
        reservation["client"]["notificationConsent"] = {"email": False, "whatsapp": False}
        response = self.submit_payment_proof(reservation, "77770011")
        self.assertEqual(response.status_code, 201)

        alerts = NotificationDelivery.objects.filter(event_type="studio_booking_received")
        self.assertEqual(alerts.count(), 2)
        email_alert = alerts.get(channel=NotificationDelivery.Channel.EMAIL)
        whatsapp_alert = alerts.get(channel=NotificationDelivery.Channel.WHATSAPP)
        self.assertEqual(email_alert.recipient, "studio@example.com")
        self.assertEqual(whatsapp_alert.recipient, "+584120000000")
        self.assertIsNone(email_alert.consent_recorded_at)
        self.assertIn(reservation["client"]["email"], email_alert.payload["clientEmail"])

        sent_before = len(mail.outbox)
        self.assertEqual(process_due_notifications(limit=1), 1)
        self.assertEqual(len(mail.outbox), sent_before + 1)
        email_message = mail.outbox[-1]
        self.assertEqual(email_message.to, ["studio@example.com"])
        html_message = email_message.alternatives[0][0]
        self.assertIn("Escribir al cliente", html_message)
        self.assertIn("https://wa.me/", html_message)
        self.assertIn("Revisar reserva y comprobante", html_message)
        self.assertIn(f"https://studio.example.com/gestion/agenda/?appointment={email_alert.appointment_id}", html_message)
        self.assertIn("Adicionales:", email_message.body)
        self.assertEqual(email_message.attachments[0].content, b"\x89PNG\r\n\x1a\nproof")
        self.assertEqual(HttpClient().get(f"/api/v1/admin/payments/{email_alert.payload['paymentId']}/evidence").status_code, 401)
        email_alert.refresh_from_db()
        self.assertEqual(email_alert.status, NotificationDelivery.Status.SENT)
        response = MagicMock()
        response.__enter__.return_value.status = 200
        with patch("apps.bookings.notifications.urlopen", return_value=response) as urlopen:
            self.assertEqual(process_due_notifications(limit=1), 1)
        whatsapp_delivery = NotificationDelivery.objects.get(channel=NotificationDelivery.Channel.WHATSAPP)
        self.assertEqual(whatsapp_delivery.status, NotificationDelivery.Status.SENT)
        request_payload = json.loads(urlopen.call_args.args[0].data)
        parameters = request_payload["template"]["components"][0]["parameters"]
        self.assertEqual(parameters[0]["text"], "Equipo Eusnolia")
        self.assertIn(reservation["client"]["name"], parameters[1]["text"])
        self.assertIn("4 h", parameters[2]["text"])
        self.assertIn("https://studio.example.com/gestion/agenda/?appointment=", parameters[3]["text"])

    def test_agenda_link_preserves_appointment_for_admin_login(self):
        appointment_id = "12345678-1234-1234-1234-123456789abc"
        anonymous = HttpClient()
        response = anonymous.get("/gestion/agenda/", {"appointment": appointment_id})
        self.assertRedirects(response, f"/gestion/?appointment={appointment_id}", fetch_redirect_response=False)
        invalid = anonymous.get("/gestion/agenda/", {"appointment": "https://evil.example/"})
        self.assertRedirects(invalid, "/gestion/", fetch_redirect_response=False)
        self.assertEqual(self.client.get("/gestion/agenda/", {"appointment": appointment_id}).status_code, 200)

    def test_outbox_deduplicates_repeated_event_enqueues(self):
        client_record = Client.objects.create(
            name="Cliente idempotente",
            email="idempotency@example.com",
            email_notifications_consented_at=timezone.now(),
        )
        appointment = Appointment.objects.create(
            client=client_record,
            service=Service.objects.get(pk="portrait"),
            date=timezone.localdate() + timedelta(days=4),
            time_slot="14:00",
            selected_hours=1,
            status=Appointment.Status.CONFIRMED,
            total_amount=150,
            deposit_amount=45,
            balance_due=105,
        )

        enqueue_notification(appointment, "booking_confirmed", "duplicate-confirmation")
        enqueue_notification(appointment, "booking_confirmed", "duplicate-confirmation")
        self.assertEqual(NotificationDelivery.objects.filter(
            appointment=appointment,
            event_type="booking_confirmed",
            channel=NotificationDelivery.Channel.EMAIL,
        ).count(), 1)

    def test_whatsapp_worker_uses_configured_approved_template(self):
        reservation = self.payload()
        reservation["client"]["notificationConsent"] = {"email": False, "whatsapp": True}
        proof = self.submit_payment_proof(reservation, "77770002")
        self.assertEqual(proof.status_code, 201)
        response = MagicMock()
        response.__enter__.return_value.status = 200

        with override_settings(
            WHATSAPP_ACCESS_TOKEN="test-token",
            WHATSAPP_PHONE_NUMBER_ID="phone-number-id",
            WHATSAPP_TEMPLATE_NAME="appointment_update",
            WHATSAPP_TEMPLATE_LANGUAGE="es",
            WHATSAPP_TEMPLATE_URL_BUTTON_INDEX="0",
            PUBLIC_SITE_URL="https://studio.example.com",
        ), patch("apps.bookings.notifications.urlopen", return_value=response) as urlopen_mock:
            self.assertEqual(process_due_notifications(), 1)

        delivery = NotificationDelivery.objects.get(
            channel=NotificationDelivery.Channel.WHATSAPP,
            event_type="booking_received",
        )
        self.assertEqual(delivery.status, NotificationDelivery.Status.SENT)
        request = urlopen_mock.call_args.args[0]
        message = json.loads(request.data)
        self.assertEqual(message["type"], "template")
        self.assertEqual(message["template"]["name"], "appointment_update")
        self.assertEqual(len(message["template"]["components"][0]["parameters"]), 4)
        self.assertIn("https://studio.example.com/mi-cuenta/", message["template"]["components"][0]["parameters"][3]["text"])
        self.assertEqual(message["template"]["components"][1], {
            "type": "button", "sub_type": "url", "index": "0",
            "parameters": [{"type": "text", "text": "mi-cuenta/"}],
        })

    def test_whatsapp_notification_uses_supplied_whatsapp_number(self):
        client_record = Client.objects.create(
            name="Cliente de prueba", email="number@example.com", phone="+584121111111",
            telefono_whatsapp="+584242222222", whatsapp_verificado=True,
            whatsapp_notifications_consented_at=timezone.now(),
        )
        appointment = Appointment.objects.create(
            client=client_record, service=Service.objects.get(pk="portrait"),
            date=timezone.localdate() + timedelta(days=4), time_slot="14:00", selected_hours=1,
            status=Appointment.Status.CONFIRMED, total_amount=100, deposit_amount=30, balance_due=70,
        )
        deliveries = enqueue_notification(appointment, "payment_approved", "whatsapp-recipient-test")
        self.assertEqual(len(deliveries), 1)
        self.assertEqual(deliveries[0].recipient, "+584242222222")

    def test_payment_approval_sends_three_parameter_whatsapp_confirmation(self):
        reservation = self.payload()
        reservation["client"]["notificationConsent"] = {"email": False, "whatsapp": True}
        proof = self.submit_payment_proof(reservation, "77770005")
        self.assertEqual(proof.status_code, 201)
        payment_id = proof.json()["paymentId"]
        approved = self.post_json(f"/api/v1/admin/payments/{payment_id}/review", {"decision": "approve"})
        self.assertEqual(approved.status_code, 200)
        delivery = NotificationDelivery.objects.get(
            event_type="payment_approved", channel=NotificationDelivery.Channel.WHATSAPP,
        )
        delivery.recipient = "04121234567"
        delivery.save(update_fields=["recipient"])
        response = MagicMock()
        response.__enter__.return_value.status = 200
        with override_settings(
            WHATSAPP_DELIVERY_MODE="cloud_confirmations", WHATSAPP_ACCESS_TOKEN="test-token",
            WHATSAPP_PHONE_NUMBER_ID="123456789", WHATSAPP_CONFIRMATION_TEMPLATE_NAME="confirmacion_sesion",
            WHATSAPP_CONFIRMATION_TEMPLATE_LANGUAGE="es", WHATSAPP_TEMPLATE_URL_BUTTON_INDEX="0",
        ), patch("apps.bookings.notifications.urlopen", return_value=response) as send:
            self.assertEqual(process_due_notifications(delivery_ids=[delivery.pk], reconcile=False), 1)
            self.assertEqual(process_due_notifications(delivery_ids=[delivery.pk], reconcile=False), 0)
        send.assert_called_once()
        request = send.call_args.args[0]
        self.assertEqual(request.full_url, "https://graph.facebook.com/v23.0/123456789/messages")
        message = json.loads(request.data)
        self.assertEqual(message["to"], "584121234567")
        self.assertEqual(message["template"]["name"], "confirmacion_sesion")
        self.assertEqual(message["template"]["language"], {"code": "es"})
        self.assertEqual(message["template"]["components"], [{
            "type": "body", "parameters": [
                {"type": "text", "text": delivery.appointment.client.name},
                {"type": "text", "text": delivery.appointment.date.strftime("%d/%m/%Y")},
                {"type": "text", "text": "02:00 PM"},
            ],
        }])
        delivery.refresh_from_db()
        self.assertEqual(delivery.status, NotificationDelivery.Status.SENT)

    def test_whatsapp_service_message_includes_client_portal(self):
        reservation = self.payload()
        reservation["client"]["notificationConsent"] = {"email": False, "whatsapp": True}
        self.assertEqual(self.submit_payment_proof(reservation, "77770004").status_code, 201)
        with override_settings(WHATSAPP_DELIVERY_MODE="link", PUBLIC_SITE_URL="https://studio.example.com"), patch(
            "apps.accounts.services.whatsapp_service.send_free_whatsapp_notification",
            return_value={"sent": True},
        ) as send:
            self.assertEqual(process_due_notifications(), 1)
        self.assertIn("https://studio.example.com/mi-cuenta/", send.call_args.args[1])

    def test_cloud_confirmation_mode_does_not_send_other_templates(self):
        reservation = self.payload()
        reservation["client"]["notificationConsent"] = {"email": False, "whatsapp": True}
        self.assertEqual(self.submit_payment_proof(reservation, "77770006").status_code, 201)
        with override_settings(WHATSAPP_DELIVERY_MODE="cloud_confirmations"), patch(
            "apps.accounts.services.whatsapp_service.send_free_whatsapp_notification",
            return_value={"sent": False, "url": "https://wa.me/584121234567?text=Prueba"},
        ), patch("apps.bookings.notifications.urlopen") as cloud:
            self.assertEqual(process_due_notifications(), 1)
        cloud.assert_not_called()
        delivery = NotificationDelivery.objects.get(event_type="booking_received", channel=NotificationDelivery.Channel.WHATSAPP)
        self.assertEqual(delivery.status, NotificationDelivery.Status.FAILED)
        self.assertIn("whatsappUrl", delivery.payload)

    def test_whatsapp_client_portal_rejects_unsafe_site_url(self):
        from apps.accounts.services.whatsapp_service import client_portal_url

        for base in ("javascript:alert(1)", "https://user:secret@studio.example.com", "https://studio.example.com?token=secret"):
            with self.subTest(base=base), override_settings(PUBLIC_SITE_URL=base, DEBUG=False):
                self.assertEqual(client_portal_url(), "")

    @override_settings(NOTIFICATION_MAX_ATTEMPTS=2)
    def test_notification_worker_retries_and_persists_terminal_error(self):
        reservation = self.payload()
        reservation["client"]["notificationConsent"] = {"email": True, "whatsapp": False}
        proof = self.submit_payment_proof(reservation, "77770003")
        self.assertEqual(proof.status_code, 201)
        delivery = NotificationDelivery.objects.get(
            channel=NotificationDelivery.Channel.EMAIL,
            event_type="booking_received",
        )

        with patch("apps.bookings.notifications.send_mail", side_effect=RuntimeError("SMTP unavailable")):
            self.assertEqual(process_due_notifications(), 1)
        delivery.refresh_from_db()
        self.assertEqual(delivery.status, NotificationDelivery.Status.QUEUED)
        self.assertEqual(delivery.attempt_count, 1)
        self.assertIn("SMTP unavailable", delivery.last_error)

        NotificationDelivery.objects.filter(pk=delivery.pk).update(next_attempt_at=timezone.now())
        with patch("apps.bookings.notifications.send_mail", side_effect=RuntimeError("SMTP unavailable")):
            self.assertEqual(process_due_notifications(), 1)
        delivery.refresh_from_db()
        self.assertEqual(delivery.status, NotificationDelivery.Status.FAILED)
        self.assertEqual(delivery.attempt_count, 2)

    @override_settings(CRON_SECRET_TOKEN="test-cron")
    def test_notification_cron_requires_authorization(self):
        with patch("apps.core.views.process_due_notifications", return_value=2) as process:
            self.assertEqual(self.client.post("/api/tasks/notifications/").status_code, 403)
            process.assert_not_called()
            response = self.client.post("/api/tasks/notifications/", HTTP_AUTHORIZATION="Bearer test-cron")
            self.assertEqual(response.json()["notifications_processed"], 2)
            process.assert_called_once_with()

    def test_confirmed_appointment_reminders_are_scheduled_in_the_future(self):
        client_record = Client.objects.create(
            name="Cliente con recordatorios",
            email="reminders@example.com",
            email_notifications_consented_at=timezone.now(),
        )
        appointment = Appointment.objects.create(
            client=client_record,
            service=Service.objects.get(pk="portrait"),
            date=timezone.localdate() + timedelta(days=12),
            time_slot="08:00",
            selected_hours=1,
            status=Appointment.Status.CONFIRMED,
            total_amount=150,
            deposit_amount=45,
            balance_due=105,
        )

        schedule_appointment_reminders(appointment)
        deliveries = list(NotificationDelivery.objects.filter(appointment=appointment))
        same_day = next(item for item in deliveries if item.event_type == "reminder_same_day")
        self.assertEqual(timezone.localtime(same_day.next_attempt_at).hour, 7)
        self.assertEqual(
            {delivery.event_type for delivery in deliveries},
            {"reminder_7d", "reminder_48h", "reminder_24h", "reminder_same_day"},
        )
        self.assertTrue(all(delivery.next_attempt_at > timezone.now() for delivery in deliveries))
        self.assertEqual(process_due_notifications(), 0)
        appointment.date += timedelta(days=2)
        appointment.save(update_fields=["date"])
        self.assertEqual(process_due_notifications(), 0)
        old_reminders = NotificationDelivery.objects.filter(
            appointment=appointment,
            event_type__in=["reminder_7d", "reminder_48h", "reminder_24h", "reminder_same_day"],
            status=NotificationDelivery.Status.CANCELLED,
        )
        new_reminders = NotificationDelivery.objects.filter(
            appointment=appointment,
            event_type__in=["reminder_7d", "reminder_48h", "reminder_24h", "reminder_same_day"],
            status=NotificationDelivery.Status.QUEUED,
        )
        self.assertEqual(old_reminders.count(), 4)
        self.assertEqual(new_reminders.count(), 4)

    def test_client_can_change_notification_preferences_and_cancel_queued_reminders(self):
        client_record = Client.objects.create(
            name="Cliente preferencias",
            email="preferences@example.com",
            phone="+584121234567",
        )
        user = get_user_model().objects.create_user(
            username="preferences-client",
            email=client_record.email,
            password="client-password",
        )
        client_record.user = user
        client_record.save(update_fields=["user"])
        appointment = Appointment.objects.create(
            client=client_record,
            service=Service.objects.get(pk="portrait"),
            date=timezone.localdate() + timedelta(days=12),
            time_slot="14:00",
            selected_hours=1,
            status=Appointment.Status.CONFIRMED,
            total_amount=150,
            deposit_amount=45,
            balance_due=105,
        )
        client_http = HttpClient()
        client_http.force_login(user)
        defaults = client_http.get("/api/v1/client/dashboard").json()["notificationPreferences"]
        self.assertEqual(defaults, {"email": True, "whatsapp": True})

        updated = client_http.patch(
            "/api/v1/client/notifications",
            data=json.dumps({"phone": "+584129876543", "email": True, "whatsapp": False}),
            content_type="application/json",
        )
        self.assertEqual(updated.status_code, 200)
        self.assertEqual(client_http.get("/api/v1/client/dashboard").json()["notificationPreferences"], {
            "email": True, "whatsapp": False,
        })
        client_record.refresh_from_db()
        self.assertEqual(client_record.phone, "+584129876543")
        self.assertEqual(NotificationDelivery.objects.filter(
            appointment=appointment,
            channel=NotificationDelivery.Channel.EMAIL,
            event_type__startswith="reminder_",
            status=NotificationDelivery.Status.QUEUED,
        ).count(), 4)
        self.assertFalse(NotificationDelivery.objects.filter(
            appointment=appointment,
            channel=NotificationDelivery.Channel.WHATSAPP,
        ).exists())

        switched = client_http.patch(
            "/api/v1/client/notifications",
            data=json.dumps({"email": False, "whatsapp": True}),
            content_type="application/json",
        )
        self.assertEqual(switched.status_code, 200)
        self.assertEqual(client_http.get("/api/v1/client/dashboard").json()["notificationPreferences"], {
            "email": False, "whatsapp": True,
        })
        client_record.refresh_from_db()
        self.assertIsNotNone(client_record.whatsapp_notifications_consented_at)
        self.assertEqual(NotificationDelivery.objects.filter(
            appointment=appointment,
            channel=NotificationDelivery.Channel.EMAIL,
            status=NotificationDelivery.Status.CANCELLED,
        ).count(), 4)
        whatsapp_queued = NotificationDelivery.objects.filter(
            appointment=appointment,
            channel=NotificationDelivery.Channel.WHATSAPP,
            status=NotificationDelivery.Status.QUEUED,
        )
        self.assertEqual(whatsapp_queued.count(), 4, list(NotificationDelivery.objects.filter(
            appointment=appointment,
        ).values_list("event_type", "channel", "status", "last_error")))

        withdrawn = client_http.patch(
            "/api/v1/client/notifications",
            data=json.dumps({"email": False, "whatsapp": False}),
            content_type="application/json",
        )
        self.assertEqual(withdrawn.status_code, 200)
        self.assertFalse(NotificationDelivery.objects.filter(
            appointment=appointment,
            status=NotificationDelivery.Status.QUEUED,
        ).exists())

    def test_client_notification_preference_change_requires_csrf(self):
        client_record = Client.objects.create(
            name="Cuenta protegida",
            email="csrf-notifications@example.com",
        )
        user = get_user_model().objects.create_user(
            username="csrf-notifications-client",
            email=client_record.email,
            password="client-password",
        )
        client_record.user = user
        client_record.save(update_fields=["user"])
        client_http = HttpClient(enforce_csrf_checks=True)
        client_http.force_login(user)
        self.assertEqual(client_http.get("/mi-cuenta/").status_code, 200)
        payload = json.dumps({"email": True, "whatsapp": False})

        missing_token = client_http.patch(
            "/api/v1/client/notifications",
            data=payload,
            content_type="application/json",
        )
        self.assertEqual(missing_token.status_code, 403)
        missing_phone_csrf = client_http.post(
            "/api/v1/client/phone",
            data=json.dumps({"phone": "+584121234567", "whatsappConsent": False}),
            content_type="application/json",
        )
        self.assertEqual(missing_phone_csrf.status_code, 403)
        saved = client_http.patch(
            "/api/v1/client/notifications",
            data=payload,
            content_type="application/json",
            HTTP_X_CSRFTOKEN=client_http.cookies["csrftoken"].value,
        )
        self.assertEqual(saved.status_code, 200)
        saved_phone = client_http.post(
            "/api/v1/client/phone",
            data=json.dumps({"phone": "+584121234567", "whatsappConsent": False}),
            content_type="application/json",
            HTTP_X_CSRFTOKEN=client_http.cookies["csrftoken"].value,
        )
        self.assertEqual(saved_phone.status_code, 200)

    @override_settings(ADMIN_LOGIN_MAX_PER_USERNAME=2, ADMIN_LOGIN_MAX_PER_IP=10)
    def test_admin_login_is_throttled_by_username(self):
        invalid_credentials = {"username": "unknown-admin", "password": "wrong-password"}
        self.assertEqual(self.post_json("/api/v1/admin/login", invalid_credentials).status_code, 401)
        self.assertEqual(self.post_json("/api/v1/admin/login", invalid_credentials).status_code, 401)
        blocked = self.post_json("/api/v1/admin/login", invalid_credentials)
        self.assertEqual(blocked.status_code, 429)
        self.assertIn("Retry-After", blocked)

    def test_admin_passkey_registration_requires_platform_user_verification_and_admin_session(self):
        anonymous = HttpClient()
        self.assertEqual(anonymous.get("/api/v1/admin/passkeys").status_code, 401)
        self.assertEqual(anonymous.post("/api/v1/admin/passkeys/register/options", data="{}", content_type="application/json").status_code, 401)

        options_response = self.client.post(
            "/api/v1/admin/passkeys/register/options",
            data="{}",
            content_type="application/json",
        )
        self.assertEqual(options_response.status_code, 200, options_response.content)
        options = options_response.json().get("publicKey", options_response.json())
        self.assertEqual(options["authenticatorSelection"]["authenticatorAttachment"], "platform")
        self.assertEqual(options["authenticatorSelection"]["residentKey"], "required")
        self.assertEqual(options["authenticatorSelection"]["userVerification"], "required")

        invalid_credential = self.client.post(
            "/api/v1/admin/passkeys/register/verify",
            data=json.dumps({"credential": {}}),
            content_type="application/json",
        )
        self.assertEqual(invalid_credential.status_code, 400)
        replayed = self.client.post(
            "/api/v1/admin/passkeys/register/verify",
            data=json.dumps({"credential": {}}),
            content_type="application/json",
        )
        self.assertEqual(replayed.status_code, 400)
        self.assertEqual(self.client.post(
            "/api/v1/admin/passkeys/authenticate/options",
            data="{}",
            content_type="application/json",
        ).status_code, 404)

    def test_mobile_passkey_button_shares_the_admin_login_form(self):
        admin_user = get_user_model().objects.get(username="admin")
        AdminPasskey.objects.create(
            user=admin_user,
            credential_id="mobile-test-credential",
            public_key="dGVzdC1wdWJsaWMta2V5",
        )
        response = HttpClient().get("/gestion/")

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.content.count(b'id="admin-login-form"'), 1)
        self.assertContains(response, 'class="admin-login-submit-row has-passkey"')
        self.assertContains(response, 'id="admin-passkey-login"')

    def test_client_otp_login_creates_an_isolated_session(self):
        client_record = Client.objects.create(
            name="Cliente de cuenta",
            email="account@example.com",
            phone="+584121234567",
        )
        sent = self.post_json("/api/v1/client/login/send", {"email": client_record.email})
        self.assertEqual(sent.status_code, 200)
        self.assertEqual(mail.outbox[-1].to, [client_record.email])
        code = re.search(r"\b\d{6}\b", mail.outbox[-1].body).group()

        verified = self.post_json("/api/v1/client/login/verify", {
            "email": client_record.email, "code": code
        })
        self.assertEqual(verified.status_code, 200)
        self.assertEqual(verified.json()["user"]["role"], "client")
        self.assertTrue(verified.json()["csrfToken"])

        client_record.refresh_from_db()
        self.assertIsNotNone(client_record.user_id)
        self.assertFalse(client_record.user.has_usable_password())
        self.assertEqual(self.client.get("/api/v1/client/session").status_code, 200)
        self.assertEqual(self.client.get("/api/v1/admin/appointments").status_code, 403)
        self.assertEqual(HttpClient().get("/api/v1/client/session").status_code, 401)
        account_page = self.client.get("/mi-cuenta/")
        self.assertContains(account_page, 'id="client-overview-section"')
        self.assertContains(account_page, client_record.email)
        self.assertContains(account_page, 'id="client-notification-preferences-form"')
        self.assertNotContains(account_page, 'id="client-login-email-form"')

        logged_out = self.client.post("/api/v1/client/logout", data="{}", content_type="application/json")
        self.assertEqual(logged_out.status_code, 200)
        self.assertEqual(self.client.get("/api/v1/client/session").status_code, 401)
        self.assertContains(self.client.get("/mi-cuenta/"), 'id="client-login-email-form"')
        reused = self.post_json("/api/v1/client/login/verify", {
            "email": client_record.email, "code": code
        })
        self.assertEqual(reused.status_code, 400)

    @patch("apps.accounts.views.id_token.verify_oauth2_token")
    def test_google_sign_in_links_verified_client_and_collects_whatsapp(self, verify_token):
        client_record = Client.objects.create(
            name="Cliente existente",
            email="google-link@example.com",
        )
        verify_token.return_value = {
            "email": client_record.email,
            "email_verified": True,
            "sub": "google-subject-123",
            "name": "Nombre Google",
            "picture": "https://lh3.googleusercontent.com/a/test-profile-image",
        }

        signed_in = self.post_json("/api/v1/client/google-login", {"credential": "mock-google-token"})
        self.assertEqual(signed_in.status_code, 200)
        self.assertTrue(signed_in.json()["phoneRequired"])
        verify_token.assert_called_once()
        self.assertTrue(verify_token.call_args.kwargs["audience"])
        client_record.refresh_from_db()
        self.assertEqual(client_record.google_sub, "google-subject-123")
        self.assertEqual(client_record.google_picture_url, "https://lh3.googleusercontent.com/a/test-profile-image")
        self.assertIsNotNone(client_record.user_id)
        self.assertEqual(self.client.get("/api/v1/client/session").status_code, 200)
        account_page = self.client.get("/mi-cuenta/")
        self.assertContains(account_page, 'id="client-phone-modal"')
        self.assertContains(account_page, 'class="client-account-menu"')
        self.assertContains(account_page, "Mi perfil")
        self.assertContains(account_page, "lh3.googleusercontent.com/a/test-profile-image")
        self.assertContains(account_page, 'id="client-email-consent" name="emailConsent" type="checkbox" checked')
        self.assertContains(account_page, 'id="client-whatsapp-consent" name="whatsappConsent" type="checkbox" checked')
        self.assertNotContains(account_page, 'id="client-login-email-form"')
        booking_page = self.client.get("/reservar/")
        self.assertContains(booking_page, 'class="client-account-menu"')
        self.assertContains(booking_page, "lh3.googleusercontent.com/a/test-profile-image")

        missing_phone_booking = self.client.post("/api/v1/payments/submit", {
            "reservation": json.dumps(self.payload()),
        })
        self.assertEqual(missing_phone_booking.status_code, 403)

        saved_phone = self.post_json("/api/v1/client/phone", {
            "phone": "+584121234567",
            "whatsappConsent": True,
        })
        self.assertEqual(saved_phone.status_code, 200)
        client_record.refresh_from_db()
        self.assertEqual(client_record.phone, "+584121234567")
        self.assertIsNotNone(client_record.whatsapp_notifications_consented_at)
        account_page = self.client.get("/mi-cuenta/")
        self.assertContains(account_page, 'data-client-section="settings"')
        self.assertContains(account_page, 'id="client-settings-phone"')

    @patch("apps.accounts.views.id_token.verify_oauth2_token")
    def test_google_sign_in_rejects_unverified_email(self, verify_token):
        verify_token.return_value = {
            "email": "unverified-google@example.com",
            "email_verified": False,
            "sub": "unverified-google-subject",
            "name": "No verificada",
        }
        response = self.post_json("/api/v1/client/google-login", {"credential": "mock-token"})
        self.assertEqual(response.status_code, 403)
        self.assertFalse(Client.objects.filter(email="unverified-google@example.com").exists())

    def test_authenticated_client_booking_uses_saved_profile_without_otp(self):
        client_record = Client.objects.create(
            name="Nombre verificado",
            email="verified-profile@example.com",
            phone="+584121234567",
            google_sub="verified-google-subject",
        )
        user = get_user_model().objects.create_user(
            username="verified-google-client",
            email=client_record.email,
            password=None,
        )
        client_record.user = user
        client_record.save(update_fields=["user"])
        other_client = Client.objects.create(
            name="Cuenta privada ajena",
            email="other-private-profile@example.com",
        )
        other_user = get_user_model().objects.create_user(
            username="other-private-profile", email=other_client.email, password=None
        )
        other_client.user = other_user
        other_client.save(update_fields=["user"])
        self.client.force_login(user)
        booking_page = self.client.get("/reservar/")
        self.assertContains(booking_page, 'id="authenticated-client-context"')
        self.assertNotContains(booking_page, 'id="client-email"')
        self.assertNotContains(booking_page, 'id="client-phone"')
        reservation = self.payload(client={
            "name": "Nombre falsificado",
            "email": "attacker@example.com",
            "phone": "+584129999999",
        })

        response = self.client.post("/api/v1/payments/submit", {
            "reservation": json.dumps(reservation),
            "reference": "765432109",
            "amount": "19500",
            "senderPhone": "+584121234567",
            "senderBank": "0105 - Banco Mercantil",
            "evidence": SimpleUploadedFile(
                "proof.png", b"\x89PNG\r\n\x1a\nproof", content_type="image/png"
            ),
        })
        self.assertEqual(response.status_code, 201, response.content)
        appointment = Appointment.objects.get(pk=response.json()["appointment"]["id"])
        self.assertEqual(appointment.client, client_record)
        self.assertEqual(appointment.client.email, "verified-profile@example.com")
        self.assertEqual(appointment.client.name, "Nombre verificado")
        self.assertFalse(EmailVerification.objects.filter(email=client_record.email).exists())

    def test_client_dashboard_scopes_appointments_and_private_gallery_photos(self):
        client_record = Client.objects.create(name="Dueña", email="owner@example.com")
        another_client = Client.objects.create(name="Otra persona", email="other-owner@example.com")
        service = Service.objects.get(pk="portrait")
        appointment = Appointment.objects.create(
            client=client_record,
            service=service,
            date=timezone.localdate() + timedelta(days=4),
            time_slot="14:00",
            selected_hours=1,
            status=Appointment.Status.CONFIRMED,
            total_amount=150,
            deposit_amount=45,
            balance_due=105,
        )
        Appointment.objects.create(
            client=another_client,
            service=service,
            date=timezone.localdate() + timedelta(days=5),
            time_slot="14:00",
            selected_hours=1,
            status=Appointment.Status.CONFIRMED,
            total_amount=150,
            deposit_amount=45,
            balance_due=105,
        )
        Payment.objects.create(
            appointment=appointment,
            amount=45,
            reported_amount="4500.00",
            currency="VES",
            status=Payment.Status.SUCCEEDED,
        )
        gallery = Gallery.objects.create(
            appointment=appointment,
            access_pin=make_password("1234"),
            client_name=client_record.name,
            expires_at=timezone.now() + timedelta(days=30),
        )

        with tempfile.TemporaryDirectory() as media_root, override_settings(MEDIA_ROOT=media_root):
            image = GalleryImage(gallery=gallery)
            image.storage_key.save(
                "portrait.jpg",
                SimpleUploadedFile("portrait.jpg", b"private-photo-bytes", content_type="image/jpeg"),
                save=True,
            )
            self.post_json("/api/v1/client/login/send", {"email": client_record.email})
            code = re.search(r"\b\d{6}\b", mail.outbox[-1].body).group()
            login = self.post_json("/api/v1/client/login/verify", {
                "email": client_record.email, "code": code
            })
            self.assertEqual(login.status_code, 200)

            dashboard = self.client.get("/api/v1/client/dashboard")
            self.assertEqual(dashboard.status_code, 200)
            self.assertEqual(len(dashboard.json()["appointments"]), 1)
            self.assertEqual(dashboard.json()["appointments"][0]["id"], str(appointment.id))
            self.assertEqual(len(dashboard.json()["appointments"][0]["payments"]), 1)
            photo_url = dashboard.json()["appointments"][0]["galleries"][0]["photos"][0]["url"]
            photo = dashboard.json()["appointments"][0]["galleries"][0]["photos"][0]
            self.assertTrue(photo["thumbnailUrl"].endswith("?variant=thumbnail"))
            self.assertTrue(photo["downloadUrl"].endswith("?download=1"))

            anonymous_photo = HttpClient().get(photo_url)
            self.assertEqual(anonymous_photo.status_code, 404)
            delivered_photo = self.client.get(photo_url)
            self.assertEqual(delivered_photo.status_code, 200)
            self.assertEqual(b"".join(delivered_photo.streaming_content), b"private-photo-bytes")
            self.assertEqual(delivered_photo["Cache-Control"], "private, no-store")
            _close_response_resources(delivered_photo)

            other_user = get_user_model().objects.create_user(
                username="other-client", email=another_client.email, password=None
            )
            another_client.user = other_user
            another_client.save(update_fields=["user"])
            other_session = HttpClient()
            other_session.force_login(other_user)
            self.assertEqual(other_session.get(photo_url).status_code, 404)

            pin_session = HttpClient()
            pin_response = pin_session.post("/api/v1/gallery/access", data=json.dumps({
                "galleryId": str(gallery.id), "pin": "1234"
            }), content_type="application/json")
            self.assertEqual(pin_response.status_code, 200)
            pin_photo = pin_session.get(photo_url)
            self.assertEqual(pin_photo.status_code, 200)
            _close_response_resources(pin_photo)

    def test_client_can_delete_only_its_demo_appointments_and_gallery_files(self):
        client_record = Client.objects.create(name="Dueña", email="owner@example.com")
        another_client = Client.objects.create(name="Otra persona", email="other-owner@example.com")
        service = Service.objects.get(pk="portrait")
        demo_appointment = Appointment.objects.create(
            client=client_record,
            service=service,
            date=timezone.localdate() - timedelta(days=4),
            time_slot="10:00",
            selected_hours=1,
            status=Appointment.Status.DELIVERED,
            total_amount=150,
            deposit_amount=45,
            balance_due=105,
            is_demo=True,
        )
        real_appointment = Appointment.objects.create(
            client=client_record,
            service=service,
            date=timezone.localdate() - timedelta(days=3),
            time_slot="10:00",
            selected_hours=1,
            status=Appointment.Status.DELIVERED,
            total_amount=150,
            deposit_amount=45,
            balance_due=105,
        )
        another_demo = Appointment.objects.create(
            client=another_client,
            service=service,
            date=timezone.localdate() - timedelta(days=2),
            time_slot="10:00",
            selected_hours=1,
            status=Appointment.Status.DELIVERED,
            total_amount=150,
            deposit_amount=45,
            balance_due=105,
            is_demo=True,
        )
        gallery = Gallery.objects.create(
            appointment=demo_appointment,
            access_pin=make_password("1234"),
            client_name=client_record.name,
            expires_at=timezone.now() + timedelta(days=30),
        )
        image_buffer = BytesIO()
        Image.new("RGB", (40, 30), (95, 120, 104)).save(image_buffer, format="JPEG")
        image = GalleryImage(gallery=gallery)
        image.storage_key.save(
            "demo-photo.jpg",
            SimpleUploadedFile("demo-photo.jpg", image_buffer.getvalue(), content_type="image/jpeg"),
            save=True,
        )
        original_key = image.storage_key.name
        thumbnail_key = image.thumbnail_key.name

        self.post_json("/api/v1/client/login/send", {"email": client_record.email})
        code = re.search(r"\b\d{6}\b", mail.outbox[-1].body).group()
        login = self.post_json("/api/v1/client/login/verify", {
            "email": client_record.email, "code": code
        })
        self.assertEqual(login.status_code, 200)

        response = self.client.delete("/api/v1/client/demo-data")

        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual(response.json(), {
            "success": True,
            "deletedAppointments": 1,
            "deletedGalleries": 1,
            "deletedImages": 1,
        })
        self.assertFalse(Appointment.objects.filter(pk=demo_appointment.pk).exists())
        self.assertTrue(Appointment.objects.filter(pk=real_appointment.pk).exists())
        self.assertTrue(Appointment.objects.filter(pk=another_demo.pk).exists())
        self.assertFalse(Gallery.objects.filter(pk=gallery.pk).exists())
        self.assertFalse(self.gallery_storage.exists(original_key))
        self.assertFalse(self.gallery_storage.exists(thumbnail_key))

    @override_settings(DEBUG=True)
    def test_demo_reservation_command_creates_non_notifying_agenda_sample(self):
        call_command("load_demo_reservation", stdout=StringIO())
        call_command("load_demo_reservation", stdout=StringIO())

        appointment = Appointment.objects.get(is_demo=True)
        payment = Payment.objects.get(appointment=appointment)
        self.assertEqual(appointment.status, Appointment.Status.CONFIRMED)
        self.assertEqual(payment.status, Payment.Status.SUCCEEDED)
        self.assertEqual(payment.transaction_ref, "DEMO-EUSNOLIA-BOOKING")
        self.assertFalse(NotificationDelivery.objects.filter(appointment=appointment).exists())
        self.assertEqual(self.client.get("/api/v1/admin/appointments").json()["items"], [])
        listed = self.client.get("/api/v1/admin/appointments?include_demo=1").json()["items"]
        self.assertEqual(len(listed), 1)
        self.assertTrue(listed[0]["isDemo"])

    @override_settings(DEBUG=True)
    def test_demo_data_command_is_idempotent_and_does_not_block_real_operations(self):
        client_record = Client.objects.create(name="Cuenta demo", email="demo-owner@example.com")

        call_command("load_client_demo_data", client_email=client_record.email, stdout=StringIO())
        call_command("load_client_demo_data", client_email=client_record.email, stdout=StringIO())

        appointments = list(Appointment.objects.filter(client=client_record).order_by("date"))
        self.assertEqual(len(appointments), 2)
        self.assertTrue(all(appointment.is_demo for appointment in appointments))
        self.assertEqual(Gallery.objects.filter(appointment__in=appointments).count(), 2)
        self.assertEqual(GalleryImage.objects.filter(gallery__appointment__in=appointments).count(), 6)
        self.assertEqual(Payment.objects.filter(appointment__in=appointments).count(), 2)

        upcoming = next(appointment for appointment in appointments if appointment.status == Appointment.Status.CONFIRMED)
        available_slots = public_slots(upcoming.date, requested_hours=1)
        self.assertTrue(next(slot for slot in available_slots if slot["timeSlot"] == upcoming.time_slot)["available"])
        self.assertEqual(self.client.get("/api/v1/admin/appointments").json()["items"], [])
        demo_items = self.client.get("/api/v1/admin/appointments?include_demo=1").json()["items"]
        self.assertEqual(len(demo_items), 2)
        self.assertTrue(all(item["isDemo"] for item in demo_items))
        metrics = self.client.get("/api/v1/admin/kpis").json()
        self.assertEqual(metrics["activeAppointments"], 0)
        self.assertEqual(metrics["monthlyIncome"], 0)
        self.assertTrue(all(item["appointments"] == 0 for item in metrics["monthlySeries"]))

        self.post_json("/api/v1/client/login/send", {"email": client_record.email})
        code = re.search(r"\b\d{6}\b", mail.outbox[-1].body).group()
        login = self.post_json("/api/v1/client/login/verify", {
            "email": client_record.email, "code": code
        })
        self.assertEqual(login.status_code, 200)
        dashboard = self.client.get("/api/v1/client/dashboard").json()
        self.assertEqual(len(dashboard["appointments"]), 2)
        self.assertTrue(all(appointment["isDemo"] for appointment in dashboard["appointments"]))
        photos = [
            photo
            for appointment in dashboard["appointments"]
            for gallery in appointment["galleries"]
            for photo in gallery["photos"]
        ]
        self.assertEqual(len(photos), 6)
        self.assertTrue(photos[0]["downloadUrl"].endswith("?download=1"))
        downloaded = self.client.get(photos[0]["downloadUrl"])
        self.assertEqual(downloaded.status_code, 200)
        _close_response_resources(downloaded)

    def test_client_can_register_without_a_reservation_using_email_otp(self):
        email = "new-client@example.com"
        name = "Nueva clienta"
        sent = self.post_json("/api/v1/client/login/send", {
            "email": email,
            "register": True,
            "name": name,
        })
        self.assertEqual(sent.status_code, 200, sent.content)
        self.assertEqual(mail.outbox[-1].to, [email])
        self.assertFalse(Client.objects.filter(email=email).exists())
        code = re.search(r"\b\d{6}\b", mail.outbox[-1].body).group()
        invalid_code = "000000" if code != "000000" else "111111"
        rejected = self.post_json("/api/v1/client/login/verify", {
            "email": email,
            "code": invalid_code,
            "register": True,
            "name": name,
        })
        self.assertEqual(rejected.status_code, 400)
        self.assertFalse(Client.objects.filter(email=email).exists())

        verified = self.post_json("/api/v1/client/login/verify", {
            "email": email,
            "code": code,
            "register": True,
            "name": name,
        })

        self.assertEqual(verified.status_code, 200, verified.content)
        client_record = Client.objects.get(email=email)
        self.assertEqual(client_record.name, name)
        self.assertIsNotNone(client_record.user)
        self.assertEqual(Appointment.objects.filter(client=client_record).count(), 0)
        self.assertEqual(self.client.get("/api/v1/client/dashboard").json()["appointments"], [])

    def test_google_sign_in_allows_oauth_popup_to_message_the_opener(self):
        response = HttpClient().get("/mi-cuenta/")

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response["Cross-Origin-Opener-Policy"], "same-origin-allow-popups")

    def test_existing_client_can_still_log_in_with_email_code(self):
        email = "existing-client@example.com"
        Client.objects.create(name="Cliente existente", email=email)

        sent = self.post_json("/api/v1/client/login/send", {"email": email})
        self.assertEqual(sent.status_code, 200, sent.content)
        code = re.search(r"\b\d{6}\b", mail.outbox[-1].body).group()
        verified = self.post_json("/api/v1/client/login/verify", {"email": email, "code": code})

        self.assertEqual(verified.status_code, 200, verified.content)
        self.assertEqual(self.client.get("/api/v1/client/dashboard").status_code, 200)

    def test_admin_kpis_include_real_monthly_appointments_and_payments(self):
        from apps.galleries.models import Gallery
        from apps.catalog.models import BCVRate

        client_record = Client.objects.create(name="Cliente real", email="real-kpi@example.com")
        now = timezone.now()
        BCVRate.objects.create(rate="949.2226", value_date=timezone.localdate())
        appointment = Appointment.objects.create(
            client=client_record,
            service=Service.objects.get(pk="portrait"),
            date=timezone.localdate(),
            time_slot="15:00",
            selected_hours=1,
            status=Appointment.Status.CONFIRMED,
            total_amount=100,
            deposit_amount=30,
            balance_due=70,
            deposit_paid_at=now,
        )
        Payment.objects.create(
            appointment=appointment,
            amount=45,
            status=Payment.Status.SUCCEEDED,
            reviewed_at=now,
        )
        completed = Appointment.objects.create(
            client=client_record,
            service=Service.objects.get(pk="portrait"),
            date=timezone.localdate() - timedelta(days=1),
            time_slot="16:00",
            selected_hours=1,
            status=Appointment.Status.COMPLETED,
            total_amount=100,
            deposit_amount=30,
            balance_due=70,
            deposit_paid_at=now,
        )
        Payment.objects.create(
            appointment=completed,
            amount=30,
            payment_type=Payment.Type.DEPOSIT,
            status=Payment.Status.SUCCEEDED,
            reviewed_at=now - timedelta(days=40),
        )
        Gallery.objects.create(
            appointment=appointment,
            client=client_record,
            client_name=client_record.name,
            access_pin="1234",
            expires_at=now + timedelta(days=3),
        )

        metrics = self.client.get("/api/v1/admin/kpis").json()

        self.assertEqual(metrics["monthlyIncome"], 45)
        self.assertEqual(metrics["monthlySeries"][-1]["income"], 45)
        self.assertEqual(metrics["monthlySeries"][-1]["appointments"], 2)
        self.assertEqual([item["count"] for item in metrics["bookingFunnel"]["items"]], [2, 2, 2, 1])
        self.assertEqual(metrics["upcomingSessions"]["count"], 1)
        self.assertEqual(metrics["upcomingSessions"]["items"][0]["action"], "Abrir cita")
        self.assertEqual(metrics["galleryFollowup"]["pendingCount"], 1)
        self.assertEqual(metrics["galleryFollowup"]["expiringCount"], 1)

    def test_admin_dashboard_renders_operation_modules_and_instagram_portfolio(self):
        post = InstagramMedia.objects.create(
            instagram_id="admin-portfolio-post",
            media_type="IMAGE",
            caption="Retrato del portafolio",
            image_url="https://cdn.example.com/portrait.jpg",
            permalink="https://www.instagram.com/p/example/",
            published_at=timezone.now(),
        )

        public = self.client.get("/")
        self.assertEqual(public.status_code, 200)
        self.assertEqual(public.context["hero_image_url"], f"/instagram/media/{post.pk}/0/")
        booking = self.client.get("/reservar/")
        self.assertEqual(booking.content.count(b'class="service-card active"'), 1)
        self.assertContains(public, 'id="site-intro-video"')
        self.assertContains(public, "/static/js/site-intro.js")
        self.assertContains(public, 'id="access-transition"')
        self.assertContains(public, 'href="/mi-cuenta/"')
        self.assertNotContains(public, 'aria-label="Acceso al panel administrativo"')
        self.assertNotContains(public, 'href="/gestion/"')
        self.assertContains(public, "/static/js/admin-mobile-entry.js")
        self.assertContains(public, "access-transition.js")

        intro = self.client.get("/gestion/")
        self.assertRedirects(intro, "/gestion/resumen/")

        summary = self.client.get("/gestion/resumen/")
        payments = self.client.get("/gestion/pagos/")
        agenda = self.client.get("/gestion/agenda/")
        albums = self.client.get("/gestion/albumes/")
        settings_page = self.client.get("/gestion/ajustes/")
        portfolio = self.client.get("/gestion/portafolio/")
        pricing = self.client.get("/gestion/presupuesto/")
        self.assertContains(summary, "Resumen del estudio")
        self.assertContains(summary, 'id="admin-booking-funnel"')
        self.assertContains(summary, 'id="admin-upcoming-sessions"')
        self.assertContains(summary, 'id="admin-gallery-pending"')
        self.assertContains(summary, 'id="admin-gallery-expiring"')
        self.assertContains(payments, "Revisión e historial de pagos")
        self.assertContains(agenda, "Calendario de sesiones")
        self.assertContains(albums, "Publicar en el espacio del cliente")
        self.assertContains(albums, "admin-albums.js")
        self.assertContains(settings_page, "Inicio con passkey en el teléfono")
        self.assertContains(settings_page, "Temporadas")
        self.assertContains(settings_page, "admin-hero-picker")
        self.assertContains(settings_page, "admin-passkey-enable")
        self.assertContains(agenda, 'href="/gestion/albumes/"')
        self.assertContains(agenda, 'id="admin-menu-toggle"')
        self.assertContains(summary, 'id="admin-menu-toggle"')
        self.assertContains(portfolio, "Retrato del portafolio")
        self.assertContains(portfolio, "Categorías")
        self.assertNotContains(portfolio, "Hero del sitio")
        self.assertContains(pricing, "Tarifas de sesión")
        self.assertContains(pricing, "Servicios adicionales")
        self.assertNotContains(summary, "Calendario de sesiones")
        self.assertNotContains(payments, "Calendario de sesiones")
        self.assertNotContains(agenda, "payment-kanban")
        self.assertNotContains(agenda, "Portafolio de Instagram")
        self.client.logout()
        self.assertRedirects(
            self.client.get("/gestion/pagos/"), "/gestion/", fetch_redirect_response=False
        )
        self.assertRedirects(
            self.client.get("/gestion/albumes/"), "/gestion/", fetch_redirect_response=False
        )

    def test_automatic_season_modes_follow_calendar_and_easter(self):
        self.assertEqual(active_season("auto", date(2026, 1, 31)), "classic")
        self.assertEqual(active_season("auto", date(2026, 2, 1)), "amor-amistad")
        self.assertEqual(active_season("auto", date(2026, 2, 14)), "amor-amistad")
        self.assertEqual(active_season("auto", date(2026, 2, 15)), "classic")
        self.assertEqual(active_season("auto", date(2026, 10, 24)), "classic")
        self.assertEqual(active_season("auto", date(2026, 10, 25)), "halloween")
        self.assertEqual(active_season("auto", date(2026, 12, 1)), "christmas")
        self.assertEqual(active_season("auto", date(2026, 3, 29)), "easter")
        self.assertEqual(active_season("auto", date(2026, 4, 6)), "classic")
        self.assertEqual(active_season("halloween", date(2026, 4, 6)), "halloween")

    def test_admin_can_save_christmas_without_category_formset(self):
        response = self.client.post("/gestion/ajustes/", {
            "settings-season_mode": "christmas",
            "settings-cop_per_usd": "4200",
            "settings-cop_per_ves": "3.0000",
            "settings-booking_buffer_minutes": "0",
            "settings-booking_wizard_layout": "three",
            "settings-hero_media": "",
            "settings-hero_media_index": "0",
            "settings-hero_alt": "Retrato seleccionado del portafolio",
        })

        self.assertRedirects(response, "/gestion/ajustes/?saved=1")
        self.assertEqual(PortfolioSettings.objects.get(pk=1).season_mode, "christmas")
        self.assertEqual(PortfolioSettings.objects.get(pk=1).cop_per_usd, 4200)
        self.assertEqual(self.client.get("/api/v1/catalog").json()["copPerUsd"], 4200)
        for path in (
            "/", "/portafolio/", "/reservar/", "/gestion/resumen/", "/gestion/pagos/",
            "/gestion/agenda/", "/gestion/albumes/", "/gestion/ajustes/",
            "/gestion/portafolio/", "/gestion/presupuesto/",
        ):
            with self.subTest(path=path):
                self.assertContains(self.client.get(path), 'data-season="christmas"')
        homepage = self.client.get("/")
        self.assertContains(homepage, 'data-social="instagram"')
        self.assertContains(homepage, 'data-social="whatsapp"')
        self.assertContains(homepage, 'class="social-contact-phone"')
        anonymous_client = HttpClient()
        for path in ("/mi-cuenta/", "/gestion/"):
            with self.subTest(path=path):
                self.assertContains(anonymous_client.get(path), 'data-season="christmas"')
        self.assertEqual(self.client.get("/api/v1/site-season").json(), {"season": "christmas"})

    def test_admin_can_save_valentines_season(self):
        response = self.client.post("/gestion/ajustes/", {
            "settings-season_mode": "amor-amistad",
            "settings-booking_buffer_minutes": "0",
            "settings-booking_wizard_layout": "three",
            "settings-hero_media": "",
            "settings-hero_media_index": "0",
            "settings-hero_alt": "Retrato seleccionado del portafolio",
        })

        self.assertRedirects(response, "/gestion/ajustes/?saved=1")
        self.assertEqual(PortfolioSettings.objects.get(pk=1).season_mode, "amor-amistad")
        self.assertTrue(PortfolioCategory.objects.filter(slug="amor-amistad", active=True).exists())
        self.assertContains(self.client.get("/gestion/ajustes/"), 'data-season-card="amor-amistad"')
        for path in (
            "/", "/portafolio/", "/reservar/", "/gestion/resumen/", "/gestion/pagos/",
            "/gestion/agenda/", "/gestion/albumes/", "/gestion/ajustes/",
            "/gestion/portafolio/", "/gestion/presupuesto/",
        ):
            with self.subTest(path=path):
                self.assertContains(self.client.get(path), 'data-season="amor-amistad"')
        self.assertEqual(self.client.get("/api/v1/site-season").json(), {"season": "amor-amistad"})

    def test_active_season_prioritizes_matching_posts_on_homepage(self):
        PortfolioSettings.objects.create(season_mode="christmas")
        christmas = PortfolioCategory.objects.get(slug="navidad")
        seasonal_post = InstagramMedia.objects.create(
            instagram_id="seasonal-priority-post",
            media_type="IMAGE",
            caption="Retrato navideño",
            image_url="https://cdn.example.com/christmas.jpg",
            published_at=timezone.now() - timedelta(days=10),
            category=christmas,
        )
        InstagramMedia.objects.create(
            instagram_id="newer-standard-post",
            media_type="IMAGE",
            caption="Retrato reciente",
            image_url="https://cdn.example.com/recent.jpg",
            published_at=timezone.now(),
        )

        homepage = self.client.get("/")
        season_status = self.client.get("/api/v1/site-season")

        self.assertEqual(homepage.context["season_mode"], "christmas")
        self.assertEqual(homepage.context["instagram_posts"][0].pk, seasonal_post.pk)
        self.assertContains(homepage, 'data-season="christmas"')
        self.assertEqual(homepage.context["portfolio_posts_page"].paginator.per_page, 12)
        self.assertEqual(season_status.json(), {"season": "christmas"})

    def test_admin_can_assign_instagram_posts_to_categories_and_select_hero(self):
        media = InstagramMedia.objects.create(
            instagram_id="editable-portfolio-post",
            media_type="IMAGE",
            caption="Boda en jardín",
            image_url="https://cdn.example.com/garden-wedding.jpg",
            published_at=timezone.now(),
        )
        categories = list(PortfolioCategory.objects.order_by("sort_order", "name"))
        settings_data = {
            "settings-season_mode": "halloween",
            "settings-booking_buffer_minutes": "0",
            "settings-booking_wizard_layout": "three",
            "settings-hero_media": str(media.pk),
            "settings-hero_media_index": "0",
            "settings-hero_alt": "Boda seleccionada",
            "categories-TOTAL_FORMS": str(len(categories) + 1),
            "categories-INITIAL_FORMS": str(len(categories)),
        }
        for index, category in enumerate(categories):
            prefix = f"categories-{index}"
            settings_data.update({
                f"{prefix}-id": str(category.pk),
                f"{prefix}-name": category.name,
                f"{prefix}-sort_order": str(category.sort_order),
                f"{prefix}-active": "on" if category.active else "",
            })
        new_prefix = f"categories-{len(categories)}"
        settings_data.update({
            f"{new_prefix}-name": "Eventos",
            f"{new_prefix}-sort_order": "3",
            f"{new_prefix}-active": "on",
        })

        settings_response = self.client.post("/gestion/ajustes/", settings_data)
        self.assertRedirects(settings_response, "/gestion/ajustes/?saved=1")
        response = self.client.post("/gestion/portafolio/", {
            "posts_page": "1",
            "category_id": "unassigned",
            "posts-TOTAL_FORMS": "1",
            "posts-INITIAL_FORMS": "1",
            "posts-0-id": str(media.pk),
            "posts-0-category": str(PortfolioCategory.objects.get(slug="bodas").pk),
            "posts-0-is_visible": "on",
        })

        self.assertRedirects(response, "/gestion/portafolio/?saved=1&category_id=unassigned&posts_page=1")
        media.refresh_from_db()
        self.assertEqual(media.category.slug, "bodas")
        self.assertTrue(media.is_visible)
        self.assertTrue(PortfolioCategory.objects.filter(slug="eventos").exists())
        self.assertEqual(PortfolioSettings.objects.get(pk=1).hero_media, media)
        self.assertEqual(PortfolioSettings.objects.get(pk=1).season_mode, "halloween")
        public = self.client.get("/")
        self.assertContains(public, 'data-season="halloween"')
        self.assertContains(public, f"/instagram/media/{media.pk}/0/")
        portfolio_page = self.client.get("/portafolio/")
        self.assertContains(portfolio_page, 'data-category="bodas"')
        self.assertContains(portfolio_page, 'data-filter="eventos"')

    def test_admin_can_bulk_assign_posts_from_unassigned_to_category(self):
        category = PortfolioCategory.objects.create(name="Asignación de prueba", slug="asignacion-prueba", sort_order=10)
        posts = [InstagramMedia.objects.create(
            instagram_id=f"unassigned-bulk-{index}",
            media_type="IMAGE",
            image_url=f"https://cdn.example.com/unassigned-{index}.jpg",
            published_at=timezone.now() - timedelta(minutes=index),
        ) for index in range(2)]

        unassigned = self.client.get("/gestion/portafolio/?category_id=unassigned")
        self.assertEqual(len(unassigned.context["admin_instagram_posts"].forms), 2)
        self.assertContains(unassigned, "Sin asignar")
        self.assertContains(unassigned, 'name="selected_posts"')

        response = self.client.post("/gestion/portafolio/?category_id=unassigned", {
            "portfolio_action": "assign_selected",
            "category_id": "unassigned",
            "target_category_id": str(category.pk),
            "posts_page": "1",
            "selected_posts": [str(post.pk) for post in posts],
        })

        self.assertRedirects(
            response,
            f"/gestion/portafolio/?category_id={category.pk}&posts_page=1&assigned=2#portfolio-admin-posts",
            fetch_redirect_response=False,
        )
        self.assertEqual(InstagramMedia.objects.filter(pk__in=[post.pk for post in posts], category=category).count(), 2)
        category_page = self.client.get(f"/gestion/portafolio/?category_id={category.pk}")
        self.assertEqual(len(category_page.context["admin_instagram_posts"].forms), 2)

    def test_admin_can_delete_category_and_return_posts_to_unassigned(self):
        category = PortfolioCategory.objects.create(name="Temporal", slug="temporal", sort_order=10)
        media = InstagramMedia.objects.create(
            instagram_id="deleted-category-post",
            media_type="IMAGE",
            image_url="https://cdn.example.com/uncategorized-after-delete.jpg",
            published_at=timezone.now(),
            category=category,
        )
        response = self.client.post("/gestion/ajustes/", {
            "delete_category_id": str(category.pk),
        })

        self.assertRedirects(response, "/gestion/ajustes/")
        self.assertFalse(PortfolioCategory.objects.filter(pk=category.pk).exists())
        media.refresh_from_db()
        self.assertIsNone(media.category_id)
        self.assertContains(self.client.get("/gestion/portafolio/?category_id=unassigned"), media.caption or "Sin asignar")

    def test_admin_can_create_category_and_upload_multiple_local_portfolio_media(self):
        category_response = self.client.post("/gestion/ajustes/", {
            "category_action": "create",
            "name": "Sesiones familiares",
            "sort_order": "0",
            "active": "on",
        })
        self.assertRedirects(category_response, "/gestion/ajustes/?category_saved=created")
        category = PortfolioCategory.objects.get(slug="sesiones-familiares")
        self.assertEqual(category.sort_order, max(PortfolioCategory.objects.exclude(pk=category.pk).values_list("sort_order", flat=True)) + 1)

        uploads = []
        image_bytes = []
        for index, color in enumerate(((40, 100, 160), (180, 90, 40))):
            content = BytesIO()
            Image.new("RGB", (12, 8), color=color).save(content, format="JPEG")
            image_bytes.append(content.getvalue())
            uploads.append(SimpleUploadedFile(f"familia-{index}.jpg", content.getvalue(), content_type="image/jpeg"))
        upload_response = self.client.post("/gestion/ajustes/", {
            "category_action": "upload",
            "category_id": str(category.pk),
            "media_files": uploads,
        })
        self.assertRedirects(upload_response, "/gestion/ajustes/?category_saved=2")

        media = list(InstagramMedia.objects.filter(category=category).order_by("-published_at"))
        self.assertEqual(len(media), 2)
        self.assertEqual([item.caption for item in media], ["familia-0", "familia-1"])
        self.assertTrue(all(item.local_file for item in media))
        self.assertTrue(all(item.is_visible for item in media))
        public = self.client.get(f"/instagram/media/{media[0].pk}/0/")
        self.assertEqual(public.status_code, 200)
        self.assertEqual(b"".join(public.streaming_content), image_bytes[0])
        _close_response_resources(public)

    def test_public_and_admin_portfolios_can_browse_more_than_24_instagram_posts(self):
        published_at = timezone.now()
        full_caption = f"Descripción completa del carrusel {'detalle ' * 20}fin"
        for index in range(50):
            InstagramMedia.objects.create(
                instagram_id=f"portfolio-page-{index}",
                media_type="IMAGE",
                caption=full_caption if index == 49 else f"Publicación {index}",
                image_url=f"https://cdn.example.com/portfolio-{index}.jpg",
                media_items=[
                    {"type": "IMAGE", "url": "https://scontent.cdninstagram.com/carousel-cover.jpg"},
                    {"type": "VIDEO", "url": "https://cdn.example.com/carousel-video.mp4",
                     "thumbnail_url": "https://cdn.example.com/carousel-video.jpg"},
                ] if index == 49 else [],
                published_at=published_at - timedelta(minutes=index),
            )

        public = self.client.get("/")
        self.assertEqual(public.content.count(b'class="portfolio-item instagram"'), 12)
        self.assertContains(public, 'href="/portafolio/"')
        self.assertNotContains(public, 'id="booking"')
        self.assertNotContains(public, "Publicación 49")

        portfolio_page = self.client.get("/portafolio/")
        self.assertEqual(portfolio_page.content.count(b'class="portfolio-item instagram"'), 24)
        self.assertContains(portfolio_page, "Página 1 de 3")
        self.assertContains(portfolio_page, 'href="?portfolio_page=2#portfolio"')
        self.assertContains(portfolio_page, "data-page-input")
        self.assertNotContains(portfolio_page, 'id="booking"')

        final_portfolio_page = self.client.get("/portafolio/?portfolio_page=3")
        self.assertEqual(final_portfolio_page.content.count(b'class="portfolio-item instagram"'), 2)
        carousel = InstagramMedia.objects.get(instagram_id="portfolio-page-49")
        self.assertContains(final_portfolio_page, f"/instagram/media/{carousel.pk}/1/")
        self.assertContains(final_portfolio_page, full_caption)

        booking_page = self.client.get("/reservar/")
        self.assertContains(booking_page, 'id="booking"')
        self.assertNotContains(booking_page, 'class="portfolio-item instagram"')

        with CaptureQueriesContext(connection) as captured_queries:
            first_admin_page = self.client.get("/gestion/portafolio/?posts_page=1")
        category_queries = [
            query for query in captured_queries.captured_queries
            if PortfolioCategory._meta.db_table in query["sql"]
        ]
        self.assertEqual(len(first_admin_page.context["admin_instagram_posts"].forms), 24)
        self.assertEqual(len(category_queries), 1)
        first_page_media = InstagramMedia.objects.get(instagram_id="portfolio-page-0")
        self.assertContains(first_admin_page, f'src="/instagram/media/{first_page_media.pk}/0/?thumbnail=1&amp;admin=1"')

        admin_page = self.client.get("/gestion/portafolio/?posts_page=3")
        self.assertEqual(admin_page.status_code, 200)
        self.assertEqual(admin_page.context["posts_page"].paginator.count, 50)
        self.assertEqual(len(admin_page.context["admin_instagram_posts"].forms), 2)
        self.assertContains(admin_page, "Página 3 de 3")
        self.assertContains(admin_page, "data-preview-instagram")
        carousel = InstagramMedia.objects.get(instagram_id="portfolio-page-49")
        self.assertContains(admin_page, 'src="https://scontent.cdninstagram.com/carousel-cover.jpg"')
        self.assertContains(admin_page, f"/instagram/media/{carousel.pk}/1/?admin=1")
        self.assertContains(admin_page, 'id="admin-instagram-preview-prev"')
        self.assertContains(admin_page, 'id="admin-instagram-preview-video"')

        hero_page = self.client.get("/gestion/ajustes/?hero_page=2")
        self.assertContains(hero_page, "Página 2 de 2")
        self.assertContains(hero_page, "data-page-input")
        self.assertNotContains(hero_page, 'id="admin-hero-picker" hidden')

    def test_admin_can_sync_instagram_from_portfolio(self):
        page = self.client.get("/gestion/portafolio/")
        self.assertContains(page, "Sincronizar Instagram ahora")

        with patch("apps.core.views.sync_instagram_media", return_value=5) as sync_media:
            response = self.client.post("/gestion/portafolio/", {"portfolio_action": "sync_instagram"})

        self.assertEqual(response.status_code, 302)
        self.assertEqual(
            response.url,
            "/gestion/portafolio/?sync_count=5&category_id=unassigned&posts_page=1",
        )
        sync_media.assert_called_once_with()

    @override_settings(CRON_SECRET_TOKEN="cron-test-secret")
    def test_instagram_cron_endpoint_authenticates_and_returns_sync_summary(self):
        endpoint = "/api/tasks/sync-instagram/"
        self.assertEqual(self.client.get(endpoint).status_code, 403)
        self.assertEqual(self.client.get(f"{endpoint}?token=wrong-token").status_code, 403)
        with override_settings(CRON_SECRET_TOKEN=""):
            self.assertEqual(self.client.get(f"{endpoint}?token=cron-test-secret").status_code, 403)

        with (
            patch("apps.core.views.sync_instagram_media", return_value=7) as sync_media,
            patch("apps.core.views.process_due_notifications", return_value=3) as process_notifications,
        ):
            query_response = self.client.get(f"{endpoint}?token=cron-test-secret")
            bearer_response = self.client.post(endpoint, HTTP_AUTHORIZATION="Bearer cron-test-secret")

        self.assertEqual(query_response.status_code, 200)
        self.assertEqual(query_response.json(), {"ok": True, "synced": 7, "notifications_processed": 3})
        self.assertEqual(bearer_response.status_code, 200)
        self.assertEqual(bearer_response.json(), {"ok": True, "synced": 7, "notifications_processed": 3})
        self.assertEqual(sync_media.call_count, 2)
        self.assertEqual(process_notifications.call_count, 2)

    def test_admin_can_upload_a_custom_hero_image(self):
        categories = list(PortfolioCategory.objects.order_by("sort_order", "name"))
        post_data = {
            "categories-TOTAL_FORMS": str(len(categories) + 1),
            "categories-INITIAL_FORMS": str(len(categories)),
            "posts-TOTAL_FORMS": "0",
            "posts-INITIAL_FORMS": "0",
            "settings-booking_buffer_minutes": "0",
            "settings-booking_wizard_layout": "three",
            "settings-hero_media": "",
            "settings-hero_alt": "Retrato cargado",
        }
        for index, category in enumerate(categories):
            prefix = f"categories-{index}"
            post_data.update({
                f"{prefix}-id": str(category.pk),
                f"{prefix}-name": category.name,
                f"{prefix}-sort_order": str(category.sort_order),
                f"{prefix}-active": "on" if category.active else "",
            })
        post_data.update({
            f"categories-{len(categories)}-name": "",
            f"categories-{len(categories)}-sort_order": "0",
            f"categories-{len(categories)}-active": "",
        })
        image_buffer = BytesIO()
        Image.new("RGB", (2, 2), color=(150, 100, 80)).save(image_buffer, format="PNG")
        upload = SimpleUploadedFile("hero.png", image_buffer.getvalue(), content_type="image/png")

        with tempfile.TemporaryDirectory() as media_root, override_settings(MEDIA_ROOT=media_root):
            response = self.client.post(
                "/gestion/ajustes/",
                {**post_data, "settings-hero_image": upload},
            )

            self.assertRedirects(response, "/gestion/ajustes/?saved=1")
            settings_record = PortfolioSettings.objects.get(pk=1)
            self.assertTrue(settings_record.hero_image.name.endswith("hero.png"))
            self.assertIsNone(settings_record.hero_media)
            self.assertFalse(settings_record.hero_video)
            homepage = self.client.get("/")
            self.assertEqual(homepage.context["hero_image_url"], settings_record.hero_image.url)

    def test_admin_can_select_an_instagram_carousel_video_for_hero(self):
        media = InstagramMedia.objects.create(
            instagram_id="hero-carousel-video",
            media_type="CAROUSEL_ALBUM",
            media_items=[
                {"type": "IMAGE", "url": "https://scontent.cdninstagram.com/hero-cover.jpg"},
                {
                    "type": "VIDEO",
                    "url": "https://instagram.fsci1-2.fna.fbcdn.net/hero-background.mp4",
                    "thumbnail_url": "https://scontent.cdninstagram.com/hero-poster.jpg",
                },
            ],
            image_url="https://scontent.cdninstagram.com/hero-cover.jpg",
            published_at=timezone.now(),
        )
        settings_record = PortfolioSettings.objects.create(hero_alt="Video de quince años")
        form = PortfolioSettingsForm(
            data={
                "booking_buffer_minutes": "0",
                "booking_wizard_layout": "three",
                "hero_media": str(media.pk),
                "hero_media_index": "1",
                "hero_alt": "Video de quince años",
            },
            instance=settings_record,
        )

        self.assertTrue(form.is_valid(), form.errors)
        form.save()
        homepage = self.client.get("/")

        self.assertEqual(homepage.context["hero_video_url"], f"/instagram/media/{media.pk}/1/")
        self.assertEqual(homepage.context["hero_poster_url"], f"/instagram/media/{media.pk}/1/?thumbnail=1")
        self.assertNotContains(homepage, "data-fallback-video")
        self.assertContains(homepage, "autoplay muted loop playsinline")
        self.assertNotContains(homepage, "Sesión confirmada")
        admin_page = self.client.get("/gestion/ajustes/")
        self.assertContains(admin_page, "data-hero-media-select")
        self.assertContains(admin_page, "data-hero-media-index")
        self.assertContains(admin_page, f'<option value="{media.pk}"')

    def test_admin_can_play_recent_instagram_videos_in_hero_sequence(self):
        published_at = timezone.now()
        for index in range(3):
            InstagramMedia.objects.create(
                instagram_id=f"hero-sequence-{index}",
                media_type="CAROUSEL_ALBUM",
                media_items=[{
                    "type": "VIDEO",
                    "url": f"https://instagram.fsci1-2.fna.fbcdn.net/hero-sequence-{index}.mp4",
                    "thumbnail_url": f"https://scontent.cdninstagram.com/hero-sequence-{index}.jpg",
                }],
                image_url=f"https://scontent.cdninstagram.com/hero-sequence-{index}.jpg",
                published_at=published_at - timedelta(minutes=index),
            )
        settings_record = PortfolioSettings.objects.create()
        self.assertFalse(settings_record.hero_video_sequence)

        homepage = self.client.get("/")

        self.assertEqual(len(homepage.context["hero_video_sequence"]), 3)
        self.assertContains(homepage, 'id="hero-video-sequence"')
        self.assertNotContains(homepage, "data-fallback-video")
        sequence_ids = list(InstagramMedia.objects.order_by("-published_at").values_list("pk", flat=True))
        self.assertEqual(
            [item["url"] for item in homepage.context["hero_video_sequence"]],
            [f"/instagram/media/{media_id}/0/" for media_id in sequence_ids],
        )
        admin_page = self.client.get("/gestion/ajustes/")
        self.assertContains(admin_page, "Reproducir videos de Instagram en secuencia")
        self.assertContains(admin_page, 'name="settings-hero_video_sequence"')

    def test_admin_can_upload_local_hero_video(self):
        video = SimpleUploadedFile("hero.mp4", b"video-data", content_type="video/mp4")
        settings_record = PortfolioSettings.objects.create(
            hero_image="website/old-cover.png",
            hero_alt="Video local",
        )
        form = PortfolioSettingsForm(
            data={"hero_alt": "Video local", "booking_buffer_minutes": "0", "booking_wizard_layout": "three"},
            files={"hero_video": video},
            instance=settings_record,
        )

        self.assertTrue(form.is_valid(), form.errors)
        with tempfile.TemporaryDirectory() as media_root, override_settings(MEDIA_ROOT=media_root):
            settings_record = form.save()
            homepage = self.client.get("/")

            self.assertTrue(settings_record.hero_video.name.endswith(".mp4"))
            self.assertFalse(settings_record.hero_image)
            self.assertEqual(homepage.context["hero_video_url"], settings_record.hero_video.url)
            self.assertContains(homepage, "autoplay muted loop playsinline")

    def test_admin_can_update_service_and_addon_prices_used_by_quotes(self):
        services = list(Service.objects.order_by("title"))
        addons = list(AddOn.objects.order_by("name"))
        pricing_data = {
            "services-TOTAL_FORMS": str(len(services)),
            "services-INITIAL_FORMS": str(len(services)),
            "addons-TOTAL_FORMS": str(len(addons)),
            "addons-INITIAL_FORMS": str(len(addons)),
        }
        for index, service in enumerate(services):
            prefix = f"services-{index}"
            pricing_data.update({
                f"{prefix}-id": service.pk,
                f"{prefix}-title": service.title,
                f"{prefix}-base_price": "175" if service.pk == "portrait" else str(service.base_price),
                f"{prefix}-base_hours": str(service.base_hours),
                f"{prefix}-hourly_rate": str(service.hourly_rate),
            })
            if service.active:
                pricing_data[f"{prefix}-active"] = "on"
        for index, addon in enumerate(addons):
            prefix = f"addons-{index}"
            pricing_data.update({
                f"{prefix}-id": addon.pk,
                f"{prefix}-name": addon.name,
                f"{prefix}-price": "65" if addon.pk == "makeup" else str(addon.price),
            })
            if addon.active:
                pricing_data[f"{prefix}-active"] = "on"

        response = self.client.post("/gestion/presupuesto/", pricing_data)

        self.assertRedirects(response, "/gestion/presupuesto/?saved=1")
        catalog = self.client.get("/api/v1/catalog").json()
        portrait = next(item for item in catalog["services"] if item["id"] == "portrait")
        makeup = next(item for item in catalog["addons"] if item["id"] == "makeup")
        self.assertEqual(portrait["basePrice"], 175)
        self.assertEqual(makeup["price"], 65)
        quote = self.post_json("/api/v1/quote", {
            "serviceId": "portrait", "selectedHours": 1, "addonIds": ["makeup"]
        }).json()
        self.assertEqual(quote["total"], 240)

    def test_authenticated_booking_confirmation_uses_profile_without_contact_fields(self):
        client_record = Client.objects.create(
            name="Cliente autenticada",
            email="authenticated-booking@example.com",
            phone="+584121234567",
        )
        user = get_user_model().objects.create_user(
            username="authenticated-booking-client",
            email=client_record.email,
        )
        client_record.user = user
        client_record.save(update_fields=["user"])
        self.client.force_login(user)

        response = self.client.get("/reservar/")

        self.assertContains(response, "Perfil listo")
        self.assertContains(response, "Cliente autenticada")
        self.assertContains(response, client_record.email)
        self.assertContains(response, client_record.phone)
        self.assertContains(response, f'href="mailto:{client_record.email}"')
        self.assertContains(response, f'href="tel:{client_record.phone}"')
        self.assertContains(response, "images/favicon.png")
        self.assertContains(response, "authenticated-client-panel")
        self.assertNotContains(response, 'id="client-name"')
        self.assertNotContains(response, 'id="client-email"')
        self.assertNotContains(response, 'id="client-phone"')

    def test_instagram_sync_paginates_upserts_and_renders_visible_media_only(self):
        encryption_key = Fernet.generate_key().decode("ascii")
        first_page = {
            "data": [
                {
                    "id": "ig-image-1",
                    "caption": "Retrato con luz natural",
                    "media_type": "IMAGE",
                    "media_url": "https://scontent.cdninstagram.com/portrait.jpg",
                    "permalink": "https://www.instagram.com/p/example1/",
                    "timestamp": "2026-11-27T12:00:00+00:00",
                },
                {
                    "id": "ig-carousel-1",
                    "caption": "Boda en exterior",
                    "media_type": "CAROUSEL_ALBUM",
                    "permalink": "https://www.instagram.com/p/example2/",
                    "timestamp": "2026-11-26T12:00:00+00:00",
                    "children": {"data": [
                        {"media_type": "IMAGE", "media_url": "https://scontent.cdninstagram.com/wedding.jpg"},
                        {
                            "media_type": "VIDEO",
                            "media_url": "https://scontent.cdninstagram.com/wedding-clip.mp4",
                            "thumbnail_url": "https://scontent.cdninstagram.com/wedding-clip.jpg",
                        },
                    ]},
                },
            ],
            "paging": {"next": "https://graph.facebook.com/v27.0/ig-user-1/media?after=next&access_token=secret"},
        }
        second_page = {"data": [{
            "id": "ig-image-1",
            "caption": "Retrato actualizado",
            "media_type": "IMAGE",
            "media_url": "https://scontent.cdninstagram.com/portrait-new.jpg",
            "permalink": "https://www.instagram.com/p/example1/",
            "timestamp": "2026-11-27T12:00:00+00:00",
        }]}
        responses = [MagicMock(ok=True, status_code=200), MagicMock(ok=True, status_code=200)]
        responses[0].json.return_value = first_page
        responses[1].json.return_value = second_page

        with override_settings(
            INSTAGRAM_TOKEN_ENCRYPTION_KEY=encryption_key,
            INSTAGRAM_SYSTEM_USER_ACCESS_TOKEN="unified-test-token",
            INSTAGRAM_ACCOUNT_ID="ig-user-1",
            INSTAGRAM_APP_SECRET="instagram-app-secret",
            INSTAGRAM_GRAPH_API_VERSION="v27.0",
        ), patch("apps.catalog.instagram.requests.get", side_effect=responses) as graph_get:
            synced = sync_instagram_media(limit=3)

        self.assertEqual(synced, 3)
        self.assertEqual(InstagramMedia.objects.count(), 2)
        updated = InstagramMedia.objects.get(instagram_id="ig-image-1")
        self.assertEqual(updated.caption, "Retrato actualizado")
        self.assertEqual(updated.image_url, "https://scontent.cdninstagram.com/portrait-new.jpg")
        carousel = InstagramMedia.objects.get(instagram_id="ig-carousel-1")
        self.assertEqual(carousel.image_url, "https://scontent.cdninstagram.com/wedding.jpg")
        self.assertEqual([item["type"] for item in carousel.media_items], ["IMAGE", "VIDEO"])
        self.assertEqual(carousel.media_items[1]["url"], "https://scontent.cdninstagram.com/wedding-clip.mp4")
        self.assertEqual(
            carousel.media_items[1]["thumbnail_url"],
            "https://scontent.cdninstagram.com/wedding-clip.jpg",
        )
        self.assertEqual(graph_get.call_args_list[0].args[0], "https://graph.facebook.com/v27.0/ig-user-1/media")
        self.assertEqual(graph_get.call_args_list[0].kwargs["params"]["access_token"], "unified-test-token")
        credential = InstagramAccessToken.objects.get(pk=1)
        self.assertEqual(credential.instagram_account_id, "ig-user-1")
        self.assertIsNone(credential.expires_at)
        self.assertNotIn("unified-test-token", credential.encrypted_access_token)

        updated.is_visible = False
        updated.save(update_fields=["is_visible"])
        response = self.client.get("/portafolio/")
        self.assertContains(response, "Boda en exterior")
        self.assertContains(response, f"/instagram/media/{carousel.pk}/1/")
        self.assertContains(response, 'id="lightbox-video"')
        self.assertContains(response, 'id="lightbox-loading"')
        self.assertContains(response, 'id="lightbox-prev"')
        self.assertContains(response, 'id="lightbox-next"')
        self.assertContains(response, 'controlsList="nodownload"')
        self.assertNotContains(response, 'id="lightbox-instagram-link"')
        self.assertTemplateUsed(response, "catalog/portfolio.html")
        self.assertTemplateUsed(response, "catalog/portfolio_lightbox.html")
        self.assertNotContains(response, "Retrato actualizado")
        self.assertNotContains(response, "long-lived-test-token")

    def test_instagram_media_proxy_streams_video_ranges_and_rejects_untrusted_hosts(self):
        media = InstagramMedia.objects.create(
            instagram_id="proxy-video-test",
            media_type="VIDEO",
            media_items=[{
                "type": "VIDEO",
                "url": "https://instagram.fsci1-2.fna.fbcdn.net/sample.mp4",
                "thumbnail_url": "https://scontent.cdninstagram.com/sample.jpg",
            }],
            image_url="https://scontent.cdninstagram.com/sample.jpg",
            published_at=timezone.now(),
        )
        upstream = MagicMock(status_code=206)
        upstream.headers = {
            "Content-Type": "video/mp4",
            "Content-Length": "4",
            "Content-Range": "bytes 0-3/8",
            "Accept-Ranges": "bytes",
        }
        upstream.iter_content.return_value = iter([b"data"])

        with patch("apps.core.views.requests.get", return_value=upstream) as fetch_media:
            response = self.client.get(f"/instagram/media/{media.pk}/0/", HTTP_RANGE="bytes=0-3")

        self.assertEqual(response.status_code, 206)
        self.assertEqual(response["Content-Type"], "video/mp4")
        self.assertEqual(response["Content-Range"], "bytes 0-3/8")
        self.assertEqual(b"".join(response.streaming_content), b"data")
        request_headers = fetch_media.call_args.kwargs["headers"]
        self.assertEqual(request_headers["Range"], "bytes=0-3")
        self.assertIn("User-Agent", request_headers)
        self.assertEqual(request_headers["Referer"], "https://www.instagram.com/")

        media.media_items[0]["url"] = "https://example.com/asset.mp4"
        media.save(update_fields=["media_items"])
        with patch("apps.core.views.requests.get") as fetch_untrusted:
            rejected = self.client.get(f"/instagram/media/{media.pk}/0/")
        self.assertEqual(rejected.status_code, 404)
        fetch_untrusted.assert_not_called()

        media.media_items[0]["url"] = "https://scontent.cdninstagram.com/sample.jpg"
        media.is_visible = False
        media.save(update_fields=["media_items", "is_visible"])
        admin_upstream = MagicMock(status_code=200)
        admin_upstream.headers = {"Content-Type": "image/jpeg", "Content-Length": "4"}
        admin_upstream.iter_content.return_value = iter([b"data"])
        with patch("apps.core.views.requests.get", return_value=admin_upstream):
            admin_preview = self.client.get(f"/instagram/media/{media.pk}/0/?admin=1")
        self.assertEqual(admin_preview.status_code, 200)
        unauthorized_preview = HttpClient().get(f"/instagram/media/{media.pk}/0/?admin=1")
        self.assertEqual(unauthorized_preview.status_code, 403)
        self.assertEqual(self.client.get(f"/instagram/media/{media.pk}/0/").status_code, 404)

    def test_instagram_video_proxy_uses_open_range_when_client_omits_one(self):
        media = InstagramMedia.objects.create(
            instagram_id="proxy-video-open-range-test",
            media_type="VIDEO",
            media_items=[{
                "type": "VIDEO",
                "url": "https://instagram.fsci1-2.fna.fbcdn.net/sample.mp4",
                "thumbnail_url": "https://scontent.cdninstagram.com/sample.jpg",
            }],
            image_url="https://scontent.cdninstagram.com/sample.jpg",
            published_at=timezone.now(),
        )
        upstream = MagicMock(status_code=206)
        upstream.headers = {
            "Content-Type": "video/mp4",
            "Content-Length": "4",
            "Content-Range": "bytes 0-3/4",
            "Accept-Ranges": "bytes",
        }
        upstream.iter_content.return_value = iter([b"data"])

        with patch("apps.core.views.requests.get", return_value=upstream) as fetch_media:
            response = self.client.get(f"/instagram/media/{media.pk}/0/")

        self.assertEqual(response.status_code, 206)
        self.assertEqual(response["Content-Range"], "bytes 0-3/4")
        self.assertEqual(b"".join(response.streaming_content), b"data")
        self.assertEqual(fetch_media.call_args.kwargs["headers"]["Range"], "bytes=0-")

    def test_instagram_media_proxy_keeps_failed_refresh_same_origin(self):
        media = InstagramMedia.objects.create(
            instagram_id="proxy-refresh-failure-test",
            media_type="VIDEO",
            media_items=[{
                "type": "VIDEO",
                "url": "https://instagram.fsci1-2.fna.fbcdn.net/sample.mp4",
                "thumbnail_url": "https://scontent.cdninstagram.com/sample.jpg",
            }],
            image_url="https://scontent.cdninstagram.com/sample.jpg",
            published_at=timezone.now(),
        )
        upstream = MagicMock(status_code=403)
        upstream.headers = {}

        with (
            patch("apps.core.views.requests.get", return_value=upstream),
            patch("apps.core.views.cache.add", return_value=True),
            patch("apps.core.views.cache.delete") as release_refresh_lock,
            patch("apps.core.views.sync_instagram_media", side_effect=RuntimeError("reconnect required")),
        ):
            response = self.client.get(f"/instagram/media/{media.pk}/0/")

        self.assertEqual(response.status_code, 502)
        self.assertNotIn("Location", response)
        release_refresh_lock.assert_called_once_with(f"instagram-media-refresh:{media.pk}")

    def test_instagram_media_proxy_follows_only_trusted_cdn_redirects(self):
        media = InstagramMedia.objects.create(
            instagram_id="proxy-redirect-test",
            media_type="IMAGE",
            media_items=[{"type": "IMAGE", "url": "https://scontent.cdninstagram.com/original.jpg"}],
            image_url="https://scontent.cdninstagram.com/original.jpg",
            published_at=timezone.now(),
        )
        redirect_response = MagicMock(status_code=302)
        redirect_response.headers = {"Location": "https://instagram.fsci1-2.fna.fbcdn.net/final.jpg"}
        final_response = MagicMock(status_code=200)
        final_response.headers = {"Content-Type": "image/jpeg", "Content-Length": "4"}
        final_response.iter_content.return_value = iter([b"data"])

        with patch("apps.core.views.requests.get", side_effect=[redirect_response, final_response]) as fetch_media:
            response = self.client.get(f"/instagram/media/{media.pk}/0/")

        self.assertEqual(response.status_code, 200)
        self.assertEqual(b"".join(response.streaming_content), b"data")
        self.assertEqual(fetch_media.call_count, 2)
        self.assertEqual(fetch_media.call_args_list[1].args[0], redirect_response.headers["Location"])
        self.assertTrue(redirect_response.close.called)

        redirect_response.close.reset_mock()
        redirect_response.headers["Location"] = "https://example.com/final.jpg"
        with patch("apps.core.views.requests.get", return_value=redirect_response) as fetch_untrusted:
            rejected = self.client.get(f"/instagram/media/{media.pk}/0/")
        self.assertEqual(rejected.status_code, 502)
        self.assertEqual(fetch_untrusted.call_count, 1)

    def test_instagram_sync_uses_unified_login_token(self):
        encryption_key = Fernet.generate_key().decode("ascii")
        media_response = MagicMock(ok=True, status_code=200)
        media_response.json.return_value = {"data": [{
            "id": "ig-token-check",
            "media_type": "IMAGE",
            "media_url": "https://scontent.cdninstagram.com/unified.jpg",
            "permalink": "https://www.instagram.com/p/unified/",
            "timestamp": "2026-11-27T12:00:00+00:00",
        }]}

        with override_settings(
            INSTAGRAM_TOKEN_ENCRYPTION_KEY=encryption_key,
            INSTAGRAM_SYSTEM_USER_ACCESS_TOKEN="unified-system-token",
            INSTAGRAM_ACCOUNT_ID="ig-user-2",
            INSTAGRAM_APP_SECRET="instagram-app-secret",
            INSTAGRAM_GRAPH_API_VERSION="v27.0",
        ), patch("apps.catalog.instagram.requests.get", return_value=media_response) as graph_get:
            synced = sync_instagram_media(limit=1)

        self.assertEqual(synced, 1)
        self.assertEqual(graph_get.call_count, 1)
        self.assertEqual(graph_get.call_args.args[0], "https://graph.facebook.com/v27.0/ig-user-2/media")
        self.assertEqual(graph_get.call_args.kwargs["params"]["access_token"], "unified-system-token")
        credential = InstagramAccessToken.objects.get(pk=1)
        self.assertEqual(credential.instagram_account_id, "ig-user-2")
        self.assertIsNone(credential.expires_at)
        self.assertNotIn("unified-system-token", credential.encrypted_access_token)

    def test_instagram_unified_login_connect_exchanges_code_and_stores_suat(self):
        encryption_key = Fernet.generate_key().decode("ascii")
        code_response = MagicMock(ok=True, status_code=200)
        code_response.json.return_value = {"access_token": "unified-system-token"}
        business_response = MagicMock(ok=True, status_code=200)
        business_response.json.return_value = {"id": "app-user-id", "client_business_id": "business-123"}
        accounts_response = MagicMock(ok=True, status_code=200)
        accounts_response.json.return_value = {"data": [{"id": "ig-user-123", "username": "eusnolia"}]}

        with override_settings(
            INSTAGRAM_APP_ID="instagram-app-id",
            INSTAGRAM_APP_SECRET="instagram-app-secret",
            INSTAGRAM_CONFIG_ID="config-123",
            INSTAGRAM_REDIRECT_URI="https://test.example.com/instagram/callback/",
            INSTAGRAM_ACCOUNT_ID="",
            INSTAGRAM_TOKEN_ENCRYPTION_KEY=encryption_key,
            INSTAGRAM_GRAPH_API_VERSION="v27.0",
        ):
            connect = self.client.get("/instagram/connect/")
            self.assertEqual(connect.status_code, 302)
            login_url = urlparse(connect["Location"])
            login_params = parse_qs(login_url.query)
            self.assertEqual(login_url.netloc, "www.facebook.com")
            self.assertEqual(login_url.path, "/dialog/oauth")
            self.assertEqual(login_params["config_id"], ["config-123"])
            self.assertEqual(login_params["redirect_uri"], ["https://test.example.com/instagram/callback/"])
            self.assertEqual(login_params["prompt"], ["login"])
            state = login_params["state"][0]

            with patch(
                "apps.catalog.instagram.requests.get",
                side_effect=[code_response, business_response, accounts_response],
            ) as graph_get:
                callback = self.client.get("/instagram/callback/", {"code": "one-time-code", "state": state})

        self.assertEqual(callback.status_code, 302)
        self.assertEqual(callback["Location"], "/gestion/")
        self.assertEqual(graph_get.call_args_list[0].args[0], "https://graph.facebook.com/v27.0/oauth/access_token")
        self.assertEqual(graph_get.call_args_list[0].kwargs["params"]["code"], "one-time-code")
        self.assertEqual(graph_get.call_args_list[0].kwargs["params"]["client_secret"], "instagram-app-secret")
        self.assertEqual(
            graph_get.call_args_list[0].kwargs["params"]["redirect_uri"],
            "https://test.example.com/instagram/callback/",
        )
        self.assertEqual(graph_get.call_args_list[1].args[0], "https://graph.facebook.com/v27.0/me")
        self.assertEqual(graph_get.call_args_list[2].args[0], "https://graph.facebook.com/v27.0/me/assigned_instagram_accounts")
        credential = InstagramAccessToken.objects.get(pk=1)
        self.assertEqual(credential.instagram_account_id, "ig-user-123")
        self.assertEqual(credential.client_business_id, "business-123")
        self.assertIsNone(credential.expires_at)
        self.assertNotIn("unified-system-token", credential.encrypted_access_token)
        public_html = self.client.get("/").content.decode()
        self.assertNotIn("unified-system-token", public_html)
        self.assertNotIn("instagram-app-secret", public_html)

    def test_instagram_callback_displays_meta_token_exchange_error(self):
        with override_settings(
            INSTAGRAM_APP_ID="instagram-app-id",
            INSTAGRAM_APP_SECRET="instagram-app-secret",
            INSTAGRAM_CONFIG_ID="config-123",
            INSTAGRAM_REDIRECT_URI="https://test.example.com/instagram/callback/",
        ):
            self.client.get("/instagram/connect/")
            state = self.client.session["instagram_oauth_state"]["value"]
            error_response = MagicMock(ok=False, status_code=400)
            error_response.json.return_value = {
                "error": {"message": "The authorization code is invalid or expired."}
            }
            with patch("apps.catalog.instagram.requests.get", return_value=error_response):
                response = self.client.get("/instagram/callback/", {
                    "code": "one-time-test-code",
                    "state": state,
                })

        self.assertEqual(response.status_code, 400)
        self.assertContains(response, "The authorization code is invalid or expired.", status_code=400)
        self.assertNotContains(response, "one-time-test-code", status_code=400)

    @override_settings(
        EMAIL_BACKEND="django.core.mail.backends.smtp.EmailBackend",
        EMAIL_HOST="",
    )
    def test_email_verification_fails_closed_without_smtp(self):
        response = self.post_json("/api/v1/email-verification/send", {
            "email": "person@example.com", "phone": "+584121234567"
        })
        self.assertEqual(response.status_code, 503)
        self.assertEqual(EmailVerification.objects.count(), 0)
        self.assertNotIn("code", response.json())

    @override_settings(EMAIL_BACKEND="anymail.backends.resend.EmailBackend", ANYMAIL={"RESEND_API_KEY": ""})
    def test_email_verification_fails_closed_without_resend_key(self):
        response = self.post_json("/api/v1/email-verification/send", {
            "email": "person@example.com", "phone": "+584121234567"
        })
        self.assertEqual(response.status_code, 503)
        self.assertEqual(EmailVerification.objects.count(), 0)

    @override_settings(
        EMAIL_BACKEND="anymail.backends.resend.EmailBackend",
        ANYMAIL={"RESEND_API_KEY": "test-api-key"},
        DEFAULT_FROM_EMAIL="Estudio <reservas@example.com>",
    )
    @patch("requests.sessions.Session.request")
    def test_email_verification_uses_resend_https_api(self, request):
        request.return_value.status_code = 200
        request.return_value.json.return_value = {"id": "test-message"}
        response = self.post_json("/api/v1/email-verification/send", {
            "email": "person@example.com", "phone": "+584121234567"
        })
        self.assertEqual(response.status_code, 200)
        self.assertEqual(EmailVerification.objects.count(), 1)
        self.assertEqual(request.call_args.kwargs["url"], "https://api.resend.com/emails")
        sent = json.loads(request.call_args.kwargs["data"])
        self.assertEqual(sent["to"], ["person@example.com"])
        self.assertIn("html", sent)

    @override_settings(
        EMAIL_BACKEND="anymail.backends.resend.EmailBackend",
        ANYMAIL={"RESEND_API_KEY": "test-api-key"},
        DEFAULT_FROM_EMAIL="Estudio <reservas@example.com>",
    )
    @patch("requests.sessions.Session.request", side_effect=RuntimeError("provider unavailable"))
    def test_email_verification_does_not_keep_code_when_provider_fails(self, request):
        with self.assertLogs("apps.accounts.views", level="ERROR"):
            response = self.post_json("/api/v1/email-verification/send", {
                "email": "person@example.com", "phone": "+584121234567"
            })
        self.assertEqual(response.status_code, 503)
        self.assertEqual(EmailVerification.objects.count(), 0)
        self.assertNotIn("code", response.json())
        request.assert_called_once()

    def test_booking_form_keeps_policy_without_optional_production_fields(self):
        response = self.client.get("/reservar/")
        self.assertContains(response, 'id="booking-policy-accepted"')
        self.assertContains(response, 'id="summary-deposit-usd"')
        self.assertContains(response, 'id="summary-deposit-ves"')
        self.assertContains(response, 'class="booking-summary-cover"')
        self.assertContains(response, 'aria-label="Progreso de reserva"')
        for field in ("session-location-detail", "session-people", "session-wardrobe", "session-creative-note"):
            self.assertNotContains(response, f'id="{field}"')

    def test_booking_summary_uses_studio_portrait_when_latest_media_is_video(self):
        media = InstagramMedia.objects.create(
            instagram_id="booking-cover-video", media_type="VIDEO", image_url="https://example.com/video.mp4",
            published_at=timezone.now(),
        )
        response = self.client.get("/reservar/")
        self.assertContains(response, 'src="/static/images/eusnolia.jpg" data-fallback-src="/static/images/eusnolia.jpg"')

    @override_settings(
        PAGO_MOVIL_ENABLED=True,
        PAGO_MOVIL_DEMO=False,
        PAGO_MOVIL_BANK="Banco de prueba",
        PAGO_MOVIL_PHONE="+584120000000",
        PAGO_MOVIL_ID="V-00000000",
        PAGO_MOVIL_HOLDER="EUSNOLIA - DATOS DE PRUEBA",
        PAGO_MOVIL_ACCOUNT_TYPE="Cuenta de prueba",
        PAGO_MOVIL_VES_PER_USD="100",
    )
    def test_pago_movil_instructions_include_configured_ves_rate(self):
        response = self.client.get("/api/v1/payment-instructions")
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.json()["configured"])
        self.assertEqual(response.json()["vesPerUsd"], "100")

    def test_home_template_static_paths_and_health(self):
        response = self.client.get("/")
        self.assertEqual(response.status_code, 200)
        self.assertNotContains(response, 'class="experience-deck"')
        self.assertContains(response, "/static/css/styles.css")
        self.assertNotContains(response, 'id="booking"')
        self.assertContains(response, "/static/js/admin-mobile-entry.js")
        self.assertNotContains(response, 'aria-label="Acceso al panel administrativo"')
        self.assertNotContains(response, 'href="/gestion/"')
        self.assertNotContains(response, "Acceso administrativo")
        self.assertContains(response, 'href="/mi-cuenta/"')
        self.assertContains(response, "/static/js/site-intro.js")
        booking = self.client.get("/reservar/")
        self.assertContains(booking, "/static/js/wizard.js")
        self.assertContains(booking, 'id="payment-proof-form"')
        self.assertContains(booking, 'id="send-email-verification"')
        self.assertContains(booking, 'id="email-verification-code"')
        self.assertContains(booking, 'id="email-notifications-consent" type="checkbox" checked')
        self.assertContains(booking, 'id="whatsapp-notifications-consent" type="checkbox" checked')
        self.assertNotContains(response, 'id="google-auth-config"')
        self.assertNotContains(response, "/static/js/google-auth.js")
        self.assertNotContains(response, 'id="admin-view"')
        self.assertNotContains(response, 'id="admin-pin-modal"')
        self.assertNotContains(response, 'id="new-reservation"')
        self.assertNotContains(response, "/static/js/private.js")
        self.assertContains(booking, "0102 - Banco de Venezuela")
        self.assertContains(booking, "0601 - Instituto Municipal de Crédito Popular")
        self.assertContains(booking, 'id="payment-evidence"')
        self.assertContains(booking, 'class="file-upload-zone"')
        health = self.client.get("/api/v1/health")
        self.assertEqual(health.status_code, 200)
        self.assertTrue(health.json()["ok"])

    def test_experience_is_a_separate_presentation_page(self):
        response = self.client.get(reverse("experience"))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'class="experience-deck"')
        self.assertContains(response, 'data-experience-slide="0"')
        self.assertContains(response, 'data-experience-slide="4"')
        self.assertContains(response, "APA 7.ª edición")
        self.assertContains(response, "/static/images/eusnolia.jpg")
        self.assertContains(response, 'href="/experiencia/"')
        self.assertNotContains(response, "Descubre Eusnolia")

    def test_client_account_page_has_otp_login_and_no_admin_access(self):
        with override_settings(GOOGLE_CLIENT_ID=""):
            response = HttpClient().get("/mi-cuenta/")
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'id="client-login-email-form"')
        self.assertContains(response, 'id="client-login-code-form"')
        self.assertNotContains(response, 'id="google-signin-button"')
        self.assertNotContains(response, "/static/js/google-auth.js")
        self.assertContains(response, "/static/js/account.js")
        self.assertNotContains(response, 'aria-label="Acceso al panel administrativo"')
        self.assertNotContains(response, 'href="/gestion/"')
        self.assertContains(response, "/static/js/admin-mobile-entry.js")
        with override_settings(GOOGLE_CLIENT_ID="public-test-client-id"):
            account = HttpClient().get("/mi-cuenta/")
            homepage = HttpClient().get("/")
        self.assertContains(account, 'id="google-signin-button"')
        self.assertContains(account, 'id="google-auth-csrf"')
        self.assertContains(account, 'data-client-id="public-test-client-id"')
        self.assertContains(account, "/static/js/google-auth.js")
        self.assertNotContains(account, 'data-one-tap="true"')
        self.assertNotContains(homepage, 'id="google-signin-button"')
        self.assertContains(homepage, 'data-one-tap="true"')
        self.assertContains(homepage, "/static/js/google-auth.js")

    def test_client_profile_is_authenticated_and_scoped_to_its_client(self):
        anonymous = HttpClient().get("/mi-cuenta/perfil/")
        self.assertRedirects(anonymous, "/mi-cuenta/?next=/mi-cuenta/perfil/", fetch_redirect_response=False)

        client_record = Client.objects.create(
            name="María Perfil",
            email="maria-profile@example.com",
            google_sub="maria-profile-google-sub",
            google_picture_url="https://lh3.googleusercontent.com/profile-photo",
        )
        user = get_user_model().objects.create_user(
            username="maria-profile-client", email=client_record.email, password=None
        )
        client_record.user = user
        client_record.save(update_fields=["user"])
        self.client.force_login(user)

        response = self.client.get("/mi-cuenta/perfil/")
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "María Perfil")
        self.assertContains(response, "maria-profile@example.com")
        self.assertContains(response, "Google")
        self.assertContains(response, 'referrerpolicy="no-referrer"')
        self.assertContains(response, "M")
        self.assertNotContains(response, "admin@example.com")
        self.assertNotContains(response, "Cuenta privada ajena")

        dashboard = self.client.get("/mi-cuenta/")
        self.assertNotContains(dashboard, 'class="client-account-identity"')
        self.assertContains(dashboard, 'href="/mi-cuenta/perfil/"')
        self.assertContains(dashboard, "data-nav-settings")

        self.client.force_login(get_user_model().objects.get(username="admin"))
        self.assertEqual(self.client.get("/mi-cuenta/perfil/").status_code, 404)

    def test_admin_login_and_mutations_require_csrf(self):
        csrf_client = HttpClient(enforce_csrf_checks=True)
        response = csrf_client.get("/gestion/")
        self.assertEqual(response.status_code, 200)
        csrf_token = csrf_client.cookies["csrftoken"].value
        credentials = json.dumps({"username": "admin", "password": "admin-password"})

        missing_token = csrf_client.post(
            "/api/v1/admin/login", data=credentials, content_type="application/json"
        )
        self.assertEqual(missing_token.status_code, 403)
        login = csrf_client.post(
            "/api/v1/admin/login",
            data=credentials,
            content_type="application/json",
            HTTP_X_CSRFTOKEN=csrf_token,
        )
        self.assertEqual(login.status_code, 200)

        missing_mutation_token = csrf_client.patch(
            "/api/v1/admin/appointments/00000000-0000-0000-0000-000000000001/status",
            data=json.dumps({"status": "CANCELLED"}),
            content_type="application/json",
        )
        self.assertEqual(missing_mutation_token.status_code, 403)
        missing_assisted_booking_token = csrf_client.post(
            "/api/v1/admin/appointments/create",
            data=json.dumps({}),
            content_type="application/json",
        )
        self.assertEqual(missing_assisted_booking_token.status_code, 403)
        missing_gallery_upload_token = csrf_client.post(
            "/api/v1/admin/appointments/00000000-0000-0000-0000-000000000001/gallery",
            data={"expirationDays": "30"},
        )
        self.assertEqual(missing_gallery_upload_token.status_code, 403)

    def test_admin_dashboard_is_separate_from_public_booking(self):
        response = self.client.get("/gestion/")
        self.assertRedirects(response, "/gestion/resumen/")

        public = self.client.get("/")
        self.assertContains(public, 'id="site-intro-video"')
        self.assertContains(public, 'id="site-intro-skip"')
        self.assertContains(public, "El portafolio estará aquí cuando se sincronicen publicaciones.")
        self.assertNotContains(public, "photo-1524504388940-b1c1722653e1")
        self.assertNotContains(public, 'id="admin-login-form"')

        self.client.logout()
        login = self.client.get("/gestion/")
        self.assertEqual(login.status_code, 200)
        self.assertContains(login, 'id="admin-login-form"')
        self.assertNotContains(login, 'id="site-intro-video"')
        self.assertNotContains(login, 'id="admin-intro-video"')
        self.assertContains(login, "/static/js/admin-entry.js")
        self.assertContains(login, 'class="admin-login-stage is-visible"')
        self.assertNotContains(login, 'id="admin-view"')
        self.assertNotContains(login, 'id="payment-kanban"')
        self.assertNotContains(login, 'id="appointment-search"')
        self.assertNotContains(login, "/static/js/private.js")
        self.assertNotContains(login, 'id="payment-proof-form"')
        self.assertNotContains(login, 'id="wizard-next"')
        self.assertNotContains(login, 'id="new-reservation"')
        self.assertNotContains(login, "/static/js/app.js")

    def test_catalog_quote_and_validation(self):
        catalog = self.client.get("/api/v1/catalog").json()
        self.assertEqual(len(catalog["services"]), 4)
        self.assertEqual(len(catalog["addons"]), 4)
        self.assertEqual(catalog["copPerUsd"], 3500)
        quote = self.post_json("/api/v1/quote", {"serviceId": "wedding", "selectedHours": 4,
                                                  "addonIds": ["makeup", "drone"]}).json()
        self.assertEqual(quote["total"], 650)
        self.assertEqual(quote["deposit"], 195)
        self.assertEqual(quote["remainingBalance"], 455)
        invalid = self.post_json("/api/v1/quote", {"serviceId": "wedding", "selectedHours": 9})
        self.assertEqual(invalid.status_code, 400)

    def test_calendar_privacy_and_overlapping_slot_reservation(self):
        payload = self.payload()
        self.assertEqual(Appointment.objects.count(), 0)
        created = self.submit_payment_proof(payload, "1111111")
        self.assertEqual(created.status_code, 201)
        day = self.client.get(f"/api/v1/calendar?month={payload['date'][:7]}&hours=2").json()
        selected_day = next(item for item in day["days"] if item["date"] == payload["date"])
        occupied = next(item for item in selected_day["slots"] if item["timeSlot"] == "15:00")
        self.assertEqual(occupied["status"], "Bloqueado")
        self.assertNotIn("client", selected_day)
        self.assertNotIn("name", selected_day["occupiedRanges"][0])
        conflict_payload = self.payload(
            timeSlot="15:00", client={"name": "Otra persona", "email": "other@example.com", "phone": "+584121234568"}
        )
        conflict = self.submit_payment_proof(conflict_payload, "2222222")
        self.assertEqual(conflict.status_code, 409)
        self.assertEqual(Appointment.objects.count(), 1)

    def test_continuous_overlapping_ranges_are_blocked(self):
        payload = self.payload(timeSlot="09:00")
        created = self.submit_payment_proof(payload, "5555555")
        self.assertEqual(created.status_code, 201)
        slots = public_slots(
            date.fromisoformat(payload["date"]),
            requested_hours=2,
        )
        blocked = {item["timeSlot"]: item["available"] for item in slots}
        self.assertFalse(blocked["09:00"])
        self.assertFalse(blocked["10:00"])

    def test_expired_lock_is_released(self):
        payload = self.payload()
        created = self.submit_payment_proof(payload, "3333333")
        appointment_id = created.json()["appointment"]["id"]
        expired = timezone.now() - timedelta(seconds=1)
        Appointment.objects.filter(pk=appointment_id).update(expires_at=expired)
        SlotLock.objects.filter(appointment_id=appointment_id).update(expires_at=expired)
        self.client.get(f"/api/v1/slots?date={payload['date']}&hours=4")
        self.assertEqual(Appointment.objects.get(pk=appointment_id).status, Appointment.Status.CANCELLED)
        retry = self.submit_payment_proof(self.payload(
            client={"name": "Otra persona", "email": "retry@example.com", "phone": "+584121234569"}
        ), "4444444")
        self.assertEqual(retry.status_code, 201)

    def test_admin_authentication_and_metrics(self):
        unauthorized = HttpClient().get("/api/v1/admin/appointments")
        self.assertEqual(unauthorized.status_code, 401)
        appointments = self.client.get("/api/v1/admin/appointments", **self.admin_headers)
        self.assertEqual(appointments.status_code, 200)
        self.assertEqual(appointments.json()["items"], [])
        self.assertEqual(Appointment.objects.count(), 0)
        removed_lock_route = self.post_json("/api/v1/booking/lock-slot", self.payload())
        self.assertEqual(removed_lock_route.status_code, 404)
        self.assertEqual(Appointment.objects.count(), 0)
        metrics = self.client.get("/api/v1/admin/kpis", **self.admin_headers).json()
        self.assertEqual(len(metrics["monthlySeries"]), 6)

    def test_admin_appointments_include_client_booking_details(self):
        from apps.catalog.models import AddOn

        reservation = self.payload(locationDetail="Parque", peopleCount=3, wardrobeChanges=2, creativeNote="Luz natural")
        self.assertEqual(self.submit_payment_proof(reservation, "7654321").status_code, 201)
        result = self.client.get("/api/v1/admin/appointments").json()["items"][0]
        self.assertEqual(result["locationDetail"], "Parque")
        self.assertEqual(result["peopleCount"], 3)
        self.assertEqual(result["wardrobeChanges"], 2)
        self.assertEqual(result["creativeNote"], "Luz natural")
        names = dict(AddOn.objects.filter(pk__in=reservation["pricing"]["addonIds"]).values_list("pk", "name"))
        self.assertCountEqual(result["addonNames"], [names[addon_id] for addon_id in reservation["pricing"]["addonIds"]])
        self.assertTrue(result["payments"][0]["evidenceAvailable"])
        page = self.client.get("/gestion/pagos/")
        self.assertContains(page, 'id="admin-payment-detail"')
        self.assertContains(page, 'id="payment-detail-image"')
        self.assertContains(page, 'id="payment-success-toast"')

    def test_admin_appointment_search_and_status_filters(self):
        service = Service.objects.get(pk="portrait")
        matching_client = Client.objects.create(
            name="Ana Pérez", email="ana-filter@example.com", phone="+584121234567",
            google_picture_url="https://example.com/ana.jpg",
        )
        other_client = Client.objects.create(
            name="Luis Gómez", email="luis-filter@example.com", phone="+584121234568"
        )
        common = {
            "service": service,
            "date": timezone.localdate() + timedelta(days=3),
            "time_slot": "14:00",
            "selected_hours": 1,
            "total_amount": 150,
            "deposit_amount": 45,
            "balance_due": 105,
        }
        Appointment.objects.create(client=matching_client, status=Appointment.Status.CONFIRMED, **common)
        Appointment.objects.create(
            client=other_client,
            status=Appointment.Status.CANCELLED,
            **{**common, "time_slot": "16:30"},
        )

        filtered = self.client.get(
            "/api/v1/admin/appointments?status=CONFIRMED&search=ana-filter@example.com"
        )
        self.assertEqual(filtered.status_code, 200)
        self.assertEqual(len(filtered.json()["items"]), 1)
        self.assertEqual(filtered.json()["items"][0]["client"]["email"], matching_client.email)
        self.assertEqual(filtered.json()["items"][0]["client"]["pictureUrl"], matching_client.google_picture_url)

    def test_photographer_role_cannot_sign_in_to_admin_operations(self):
        photographer = get_user_model().objects.create_user(
            username="photographer",
            email="photographer@example.com",
            password="photo-password",
            is_staff=True,
        )
        StaffAccount.objects.create(user=photographer, role=StaffAccount.Role.PHOTOGRAPHER)
        response = self.post_json("/api/v1/admin/login", {
            "username": "photographer", "password": "photo-password"
        })
        self.assertEqual(response.status_code, 403)

    def test_assisted_booking_modal_keeps_fields_in_columns_and_actions_outside_scroll(self):
        from bs4 import BeautifulSoup

        response = self.client.get("/gestion/agenda/")
        self.assertEqual(response.status_code, 200)
        soup = BeautifulSoup(response.content, "html.parser")
        modal = soup.select_one("#assisted-booking-modal")
        layout = modal.select_one(".assisted-booking-layout")
        self.assertEqual(len(layout.find_all(recursive=False)), 3)
        self.assertEqual({field.get("name") for field in layout.select(".assisted-client-section input")},
                         {"name", "email", "phone", "emailConsent", "whatsappConsent"})
        for field_id in ["assisted-service", "assisted-date", "assisted-time", "assisted-hours", "assisted-location", "assisted-addon-list"]:
            self.assertIsNotNone(layout.select_one(f".assisted-session-section #{field_id}"))
        self.assertIsNotNone(layout.select_one(".assisted-summary-section #assisted-total"))
        self.assertIsNone(modal.select_one(".assisted-booking-actions").find_parent(class_="assisted-booking-layout"))
        self.assertIsNotNone(modal.select_one(".assisted-booking-actions #submit-assisted-booking"))
        self.assertIsNotNone(modal.select_one(".assisted-booking-actions #assisted-booking-error"))
        self.assertIsNotNone(modal.select_one(".modal-heading #close-assisted-booking"))

    def test_private_reservation_modal_is_compact_and_has_operation_actions(self):
        from bs4 import BeautifulSoup

        response = self.client.get("/gestion/agenda/")
        self.assertEqual(response.status_code, 200)
        soup = BeautifulSoup(response.content, "html.parser")
        modal = soup.select_one("#appointment-detail-modal")
        self.assertIsNotNone(modal)
        self.assertIsNotNone(modal.select_one(".appointment-detail-grid"))
        self.assertIsNotNone(modal.select_one(".appointment-detail-body"))
        self.assertIsNotNone(modal.select_one(".appointment-detail-side"))
        self.assertIsNotNone(modal.select_one(".appointment-detail-main"))
        self.assertIsNotNone(modal.select_one(".detail-finance"))
        self.assertIsNotNone(modal.select_one("#detail-payment-review"))
        self.assertIsNotNone(modal.select_one("#detail-status-chip"))
        self.assertIsNotNone(modal.select_one("#detail-photographer"))
        self.assertIsNotNone(modal.select_one("#detail-internal-notes"))
        self.assertIsNotNone(modal.select_one("#detail-gallery-upload-form"))

    def test_admin_can_create_confirmed_assisted_appointment(self):
        appointment_date = (timezone.localdate() + timedelta(days=4)).isoformat()
        payload = {
            "client": {
                "name": "Cliente asistido",
                "email": "assisted@example.com",
                "phone": "+584121234567",
                "notificationConsent": {"email": True, "whatsapp": False},
            },
            "date": appointment_date,
            "timeSlot": "14:00",
            "location": "studio",
            "pricing": {"serviceId": "portrait", "selectedHours": 2, "addonIds": ["makeup"]},
            "internalNotes": "Agendada por teléfono, solicitó maquillaje.",
        }
        unauthorized = HttpClient().post(
            "/api/v1/admin/appointments/create",
            data=json.dumps(payload),
            content_type="application/json",
        )
        self.assertEqual(unauthorized.status_code, 401)

        response = self.post_json("/api/v1/admin/appointments/create", payload)
        self.assertEqual(response.status_code, 201)
        appointment = Appointment.objects.get(pk=response.json()["appointment"]["id"])
        self.assertEqual(appointment.client.email, "assisted@example.com")
        self.assertEqual(appointment.client.phone, "+584121234567")
        self.assertIsNotNone(appointment.client.email_notifications_consented_at)
        self.assertIsNone(appointment.client.whatsapp_notifications_consented_at)
        self.assertTrue(NotificationDelivery.objects.filter(
            appointment=appointment,
            event_type="booking_confirmed",
            channel=NotificationDelivery.Channel.EMAIL,
        ).exists())
        self.assertEqual(appointment.status, Appointment.Status.CONFIRMED)
        self.assertEqual(appointment.booking_source, Appointment.BookingSource.ADMIN)
        self.assertEqual(appointment.created_by, get_user_model().objects.get(username="admin"))
        self.assertEqual(appointment.internal_notes, "Agendada por teléfono, solicitó maquillaje.")
        self.assertEqual(appointment.total_amount, 260)
        self.assertEqual(appointment.deposit_amount, 0)
        self.assertEqual(appointment.balance_due, 260)
        self.assertTrue(appointment.cash_due_at_session)
        self.assertFalse(SlotLock.objects.filter(appointment=appointment).exists())
        self.assertTrue(Payment.objects.filter(
            appointment=appointment,
            status=Payment.Status.CASH_PENDING,
        ).exists())

        assigned = self.post_json(f"/api/v1/admin/appointments/{appointment.id}/assign", {
            "photographer": "Fotógrafa asignada", "assistant": "Asistente 1", "editor": "Editor 1"
        })
        self.assertEqual(assigned.status_code, 200)
        notes = self.client.patch(
            f"/api/v1/admin/appointments/{appointment.id}/notes",
            data=json.dumps({"notes": "Nota interna editada"}),
            content_type="application/json",
        )
        self.assertEqual(notes.status_code, 200)
        status = self.client.patch(
            f"/api/v1/admin/appointments/{appointment.id}/status",
            data=json.dumps({"status": Appointment.Status.IN_SESSION}),
            content_type="application/json",
        )
        self.assertEqual(status.status_code, 200)

        listed = self.client.get("/api/v1/admin/appointments").json()["items"][0]
        self.assertEqual(listed["assignedStaff"]["photographer"], "Fotógrafa asignada")
        self.assertEqual(listed["internalNotes"], "Nota interna editada")
        self.assertEqual(
            [entry["action"] for entry in listed["history"]],
            ["status", "note", "assignment", "note", "created"],
        )
        self.assertTrue(all(entry["actor"] == "admin" for entry in listed["history"]))

    def test_assisted_appointment_rejects_conflicting_slots(self):
        appointment_date = (timezone.localdate() + timedelta(days=4)).isoformat()
        payload = {
            "client": {"name": "Primer cliente", "email": "first-assisted@example.com", "phone": "+584121234567"},
            "date": appointment_date,
            "timeSlot": "14:00",
            "location": "studio",
            "pricing": {"serviceId": "portrait", "selectedHours": 2, "addonIds": []},
        }
        created = self.post_json("/api/v1/admin/appointments/create", payload)
        self.assertEqual(created.status_code, 201)
        payload["client"] = {"name": "Segundo cliente", "email": "second-assisted@example.com", "phone": "+584121234568"}
        payload["timeSlot"] = "15:00"
        conflict = self.post_json("/api/v1/admin/appointments/create", payload)
        self.assertEqual(conflict.status_code, 409)
        self.assertEqual(Appointment.objects.count(), 1)

    def test_admin_availability_block_closes_public_slots_and_can_be_released(self):
        blocked_date = (timezone.localdate() + timedelta(days=8)).isoformat()
        payload = {
            "date": blocked_date,
            "timeSlot": "14:00",
            "durationHours": 2,
            "reason": "Mantenimiento de estudio",
        }
        created = self.post_json("/api/v1/admin/availability-blocks/create", payload)
        self.assertEqual(created.status_code, 201)
        block = AvailabilityBlock.objects.get(pk=created.json()["block"]["id"])

        slots = self.client.get(f"/api/v1/slots?date={blocked_date}&hours=1").json()["slots"]
        self.assertEqual(next(slot for slot in slots if slot["timeSlot"] == "14:00")["status"], "Cerrado")
        calendar = self.client.get(f"/api/v1/calendar?month={blocked_date[:7]}&hours=1").json()
        day = next(item for item in calendar["days"] if item["date"] == blocked_date)
        self.assertEqual(next(slot for slot in day["slots"] if slot["timeSlot"] == "15:00")["status"], "Cerrado")

        reservation = self.payload(date=blocked_date, timeSlot="14:00")
        conflict = self.submit_payment_proof(reservation, "8888888")
        self.assertEqual(conflict.status_code, 409)
        self.assertEqual(Appointment.objects.count(), 0)

        released = self.client.delete(f"/api/v1/admin/availability-blocks/{block.id}")
        self.assertEqual(released.status_code, 200)
        self.assertFalse(AvailabilityBlock.objects.filter(pk=block.id).exists())
        reopened = self.client.get(f"/api/v1/slots?date={blocked_date}&hours=1").json()["slots"]
        self.assertTrue(next(slot for slot in reopened if slot["timeSlot"] == "14:00")["available"])

    def test_all_day_block_marks_calendar_date_closed_and_rejects_booking(self):
        blocked_date = (timezone.localdate() + timedelta(days=9)).isoformat()
        created = self.post_json("/api/v1/admin/availability-blocks/create", {
            "date": blocked_date,
            "allDay": True,
            "reason": "Vacaciones del estudio",
        })
        self.assertEqual(created.status_code, 201)
        self.assertTrue(created.json()["block"]["allDay"])

        public_calendar = self.client.get(f"/api/v1/calendar?month={blocked_date[:7]}&hours=1").json()
        day = next(item for item in public_calendar["days"] if item["date"] == blocked_date)
        self.assertEqual(day["status"], "Cerrado")
        self.assertEqual(day["availableCount"], 0)
        self.assertTrue(all(not slot["available"] for slot in day["slots"]))

        reservation = self.payload(date=blocked_date, timeSlot="09:00")
        rejected = self.submit_payment_proof(reservation, "9999991")
        self.assertEqual(rejected.status_code, 409)
        self.assertEqual(Appointment.objects.count(), 0)

    def test_admin_cannot_block_a_time_with_an_active_appointment(self):
        appointment_date = (timezone.localdate() + timedelta(days=4)).isoformat()
        booked = self.post_json("/api/v1/admin/appointments/create", {
            "client": {"name": "Cliente reservado", "email": "reserved@example.com", "phone": "+584121234567"},
            "date": appointment_date,
            "timeSlot": "14:00",
            "location": "studio",
            "pricing": {"serviceId": "portrait", "selectedHours": 2, "addonIds": []},
        })
        self.assertEqual(booked.status_code, 201)
        block = self.post_json("/api/v1/admin/availability-blocks/create", {
            "date": appointment_date,
            "timeSlot": "15:00",
            "durationHours": 1,
            "reason": "No disponible",
        })
        self.assertEqual(block.status_code, 409)
        self.assertEqual(AvailabilityBlock.objects.count(), 0)
        whole_day = self.post_json("/api/v1/admin/availability-blocks/create", {
            "date": appointment_date,
            "allDay": True,
            "reason": "No disponible",
        })
        self.assertEqual(whole_day.status_code, 409)

    def test_manual_pago_movil_stays_pending_until_admin_approval(self):
        reservation = self.payload()
        self.assertEqual(Appointment.objects.count(), 0)
        available_before_proof = self.client.get(
            f"/api/v1/slots?date={reservation['date']}&hours=4"
        ).json()["slots"]
        self.assertTrue(next(slot for slot in available_before_proof if slot["timeSlot"] == "14:00")["available"])
        incomplete = self.client.post("/api/v1/payments/submit", {
            "reservation": json.dumps(reservation),
            "reference": "987654321",
            "amount": "19.500,50",
            "senderPhone": "+584121234567",
            "senderBank": "0105 - Banco Mercantil",
        })
        self.assertEqual(incomplete.status_code, 400)
        self.assertEqual(Appointment.objects.count(), 0)
        unverified = self.client.post("/api/v1/payments/submit", {
            "reservation": json.dumps(reservation),
            "reference": "987654321",
            "amount": "19.500,50",
            "senderPhone": "+584121234567",
            "senderBank": "0105 - Banco Mercantil",
            "evidence": SimpleUploadedFile(
                "unverified.png", b"\x89PNG\r\n\x1a\nproof", content_type="image/png"
            ),
        })
        self.assertEqual(unverified.status_code, 403)
        self.assertEqual(Appointment.objects.count(), 0)
        verification_token = self.email_verification_token(reservation["client"]["email"])
        invalid_reference = self.submit_payment_proof(
            reservation, "12AB", verification_token=verification_token
        )
        self.assertEqual(invalid_reference.status_code, 400)
        self.assertEqual(Appointment.objects.count(), 0)
        proof = self.submit_payment_proof(
            reservation, "987654321", verification_token=verification_token
        )

        self.assertEqual(proof.status_code, 201)
        appointment_id = proof.json()["appointment"]["id"]
        self.assertEqual(Appointment.objects.count(), 1)
        reused_verification = self.submit_payment_proof(
            self.payload(timeSlot="15:00"), "1122334455", verification_token=verification_token
        )
        self.assertEqual(reused_verification.status_code, 403)
        self.assertEqual(Appointment.objects.count(), 1)
        appointment = Appointment.objects.get(pk=appointment_id)
        payment = Payment.objects.get(pk=proof.json()["paymentId"])
        self.assertEqual(appointment.status, Appointment.Status.PENDING)
        self.assertEqual(payment.status, Payment.Status.REVIEW)
        self.assertEqual(payment.reported_amount, 19500.50)
        self.assertEqual(payment.expected_amount_ves, payment.amount * 100)
        self.assertEqual(payment.ves_rate_applied, 100)
        reused_token = self.submit_payment_proof(
            self.payload(timeSlot="15:00"), "1122334455", verification_token=verification_token
        )
        self.assertEqual(reused_token.status_code, 403)
        self.assertEqual(Appointment.objects.count(), 1)
        public_calendar = self.client.get(f"/api/v1/calendar?month={reservation['date'][:7]}&hours=4").json()
        public_day = next(day for day in public_calendar["days"] if day["date"] == reservation["date"])
        public_slot = next(slot for slot in public_day["slots"] if slot["timeSlot"] == "14:00")
        self.assertEqual(public_slot["status"], "Bloqueado")
        self.assertNotIn("client", public_day)
        listed = self.client.get("/api/v1/admin/appointments", **self.admin_headers).json()["items"][0]
        self.assertEqual(listed["payments"][0]["reportedAmount"], "19500.50")
        self.assertGreater(payment.appointment.expires_at, timezone.now() + timedelta(hours=47))
        bypass = self.client.patch(
            f"/api/v1/admin/appointments/{appointment_id}/status",
            data=json.dumps({"status": Appointment.Status.CONFIRMED}),
            content_type="application/json",
            **self.admin_headers,
        )
        self.assertEqual(bypass.status_code, 409)

        private_evidence = HttpClient().get(f"/api/v1/admin/payments/{payment.id}/evidence")
        self.assertEqual(private_evidence.status_code, 401)
        private_evidence = self.client.get(f"/api/v1/admin/payments/{payment.id}/evidence", **self.admin_headers)
        self.assertEqual(private_evidence.status_code, 200)
        self.assertEqual(private_evidence["Content-Type"], "image/png")
        _close_response_resources(private_evidence)

        approved = self.post_json(f"/api/v1/admin/payments/{payment.id}/review", {"decision": "approve"},
                                  **self.admin_headers)
        self.assertEqual(approved.status_code, 200)
        appointment.refresh_from_db()
        payment.refresh_from_db()
        self.assertEqual(appointment.status, Appointment.Status.CONFIRMED)
        self.assertEqual(payment.status, Payment.Status.SUCCEEDED)
        self.assertEqual(payment.amount, appointment.deposit_amount)
        self.assertFalse(SlotLock.objects.filter(appointment=appointment).exists())
        payment.evidence.storage.delete(payment.evidence.name)

    def test_rejected_proof_keeps_a_short_hold_and_reference_cannot_be_reused(self):
        first = self.submit_payment_proof(self.payload(), "7654321", amount="19500")
        first_id = first.json()["appointment"]["id"]
        submitted = first
        self.assertEqual(submitted.status_code, 201)
        payment = Payment.objects.get(pk=submitted.json()["paymentId"])

        other_date = (timezone.localdate() + timedelta(days=5)).isoformat()
        second_payload = self.payload(
            date=other_date,
            client={"name": "Otra persona", "email": "other@example.com", "phone": "+584121234568"},
        )
        second = self.submit_payment_proof(second_payload, "7654322", amount="19500")
        self.assertEqual(second.status_code, 201)
        duplicate = self.submit_payment_proof(self.payload(
            date=(timezone.localdate() + timedelta(days=6)).isoformat(),
            client={"name": "Una tercera persona", "email": "third@example.com", "phone": "+584121234570"},
        ), "7654321", amount="19500")
        self.assertEqual(duplicate.status_code, 409)
        self.assertEqual(Appointment.objects.count(), 2)

        missing_reason = self.post_json(f"/api/v1/admin/payments/{payment.id}/review", {
            "decision": "reject"
        }, **self.admin_headers)
        self.assertEqual(missing_reason.status_code, 409)
        rejected = self.post_json(f"/api/v1/admin/payments/{payment.id}/review", {
            "decision": "reject", "note": "La referencia no coincide"
        }, **self.admin_headers)
        self.assertEqual(rejected.status_code, 200)
        payment.refresh_from_db()
        first_appointment = Appointment.objects.get(pk=first_id)
        self.assertEqual(payment.status, Payment.Status.FAILED)
        self.assertEqual(first_appointment.status, Appointment.Status.PENDING)
        self.assertGreater(first_appointment.expires_at, timezone.now() + timedelta(minutes=29))

        retry = self.submit_payment_proof(self.payload(
            client={"name": "Persona de prueba", "email": "retry-again@example.com", "phone": "+584121234567"}
        ), "87654321", amount="19500")
        self.assertEqual(retry.status_code, 409)
        self.assertEqual(Appointment.objects.count(), 2)
        for item in Payment.objects.filter(appointment_id=first_id):
            if item.evidence:
                item.evidence.storage.delete(item.evidence.name)

    def test_gallery_pin_is_hashed_and_validates_access(self):
        reservation = self.payload()
        reservation["client"]["notificationConsent"] = {"email": True, "whatsapp": False}
        created = self.submit_payment_proof(reservation, "5555555")
        with override_settings(PUBLIC_SITE_URL="https://studio.example"):
            gallery_response = self.post_json("/api/v1/admin/galleries/create", {
                "appointmentId": created.json()["appointment"]["id"], "imageKeys": ["portrait/one.jpg"]
            }, **self.admin_headers)
        self.assertEqual(gallery_response.status_code, 201)
        gallery_data = gallery_response.json()["gallery"]
        gallery = Gallery.objects.get(pk=gallery_data["id"])
        self.assertNotEqual(gallery.access_pin, gallery_data["pin"])
        notification = NotificationDelivery.objects.get(event_type="gallery_ready")
        self.assertIn("https://studio.example/mi-cuenta/", notification.payload["galleryUrl"])
        self.assertIsNone(gallery.expires_at)
        self.assertFalse(NotificationDelivery.objects.filter(event_type="gallery_expiring").exists())
        access = self.post_json("/api/v1/gallery/access", {
            "galleryId": gallery_data["id"], "pin": gallery_data["pin"]
        })
        self.assertEqual(access.status_code, 200)
        self.assertEqual(len(access.json()["photos"]), 1)

    def test_expired_gallery_rejects_pin_and_image_requests(self):
        appointment = Appointment.objects.create(
            client=Client.objects.create(name="Galería vencida", email="expired-gallery@example.com"),
            service=Service.objects.get(pk="portrait"),
            date=timezone.localdate() - timedelta(days=45),
            time_slot="14:00",
            selected_hours=1,
            status=Appointment.Status.DELIVERED,
            total_amount=150,
            deposit_amount=45,
            balance_due=105,
        )
        gallery = Gallery.objects.create(
            appointment=appointment,
            access_pin=make_password("1234"),
            client_name="Galería vencida",
            expires_at=timezone.now() - timedelta(seconds=1),
        )
        image = GalleryImage.objects.create(gallery=gallery, storage_key="galleries/expired/photo.jpg")

        expired_access = self.post_json("/api/v1/gallery/access", {
            "galleryId": str(gallery.pk), "pin": "1234",
        })
        self.assertEqual(expired_access.status_code, 410)
        expired_photo = self.client.get(f"/api/v1/gallery/photo/{gallery.pk}/{image.pk}")
        self.assertEqual(expired_photo.status_code, 404)

    def test_gallery_uploads_are_private_thumbnailable_downloadable_and_expiring(self):
        client_record = Client.objects.create(name="Dueña de álbum", email="gallery-owner@example.com")
        owner_user = get_user_model().objects.create_user(
            username="gallery-owner",
            email=client_record.email,
            password=None,
        )
        client_record.user = owner_user
        client_record.save(update_fields=["user"])
        appointment = Appointment.objects.create(
            client=client_record,
            service=Service.objects.get(pk="portrait"),
            date=timezone.localdate() + timedelta(days=4),
            time_slot="14:00",
            selected_hours=1,
            status=Appointment.Status.CONFIRMED,
            total_amount=150,
            deposit_amount=45,
            balance_due=105,
        )

        def image_upload(name, color):
            buffer = BytesIO()
            Image.new("RGB", (12, 8), color=color).save(buffer, format="JPEG")
            return SimpleUploadedFile(name, buffer.getvalue(), content_type="image/jpeg")

        unauthorized = HttpClient().post(f"/api/v1/admin/appointments/{appointment.id}/gallery", {
            "expirationDays": "45",
            "images": [image_upload("unauthorized.jpg", (40, 100, 160))],
        })
        self.assertEqual(unauthorized.status_code, 401)
        response = self.client.post(f"/api/v1/admin/appointments/{appointment.id}/gallery", {
            "expirationDays": "45",
            "images": [image_upload("portrait-1.jpg", (40, 100, 160)), image_upload("portrait-2.jpg", (180, 90, 40))],
        })
        self.assertEqual(response.status_code, 201, response.content)
        gallery = Gallery.objects.get(pk=response.json()["gallery"]["id"])
        self.assertRegex(response.json()["gallery"]["pin"], r"^[0-9]{4}$")
        self.assertTrue(AppointmentAuditLog.objects.filter(
            appointment=appointment,
            action="gallery",
            details__galleryId=str(gallery.pk),
        ).exists())
        self.assertIsNone(gallery.expires_at)
        images = list(gallery.images.all())
        self.assertEqual([image.sort_order for image in images], [0, 1])
        self.assertTrue(all(image.thumbnail_key for image in images))
        admin_appointment = self.client.get("/api/v1/admin/appointments").json()["items"][0]
        self.assertEqual(len(admin_appointment["galleries"]), 1)
        self.assertEqual(len(admin_appointment["galleries"][0]["images"]), 2)

        photo_url = f"/api/v1/gallery/photo/{gallery.id}/{images[0].id}"
        self.assertEqual(HttpClient().get(photo_url).status_code, 404)
        thumbnail = self.client.get(f"{photo_url}?variant=thumbnail")
        self.assertEqual(thumbnail.status_code, 200)
        self.assertEqual(thumbnail["Content-Type"], "image/jpeg")
        self.assertIn("inline", thumbnail["Content-Disposition"])
        _close_response_resources(thumbnail)

        owner_http = HttpClient()
        owner_http.force_login(owner_user)
        owner_thumbnail = owner_http.get(f"{photo_url}?variant=thumbnail")
        self.assertEqual(owner_thumbnail.status_code, 200)
        _close_response_resources(owner_thumbnail)
        original = owner_http.get(f"{photo_url}?download=1")
        self.assertEqual(original.status_code, 200)
        self.assertIn("attachment", original["Content-Disposition"])
        self.assertEqual(original["Cache-Control"], "private, no-store")
        _close_response_resources(original)

        other_user = get_user_model().objects.create_user(username="not-gallery-owner", password=None)
        other_http = HttpClient()
        other_http.force_login(other_user)
        self.assertEqual(other_http.get(f"{photo_url}?variant=thumbnail").status_code, 404)

        images[0].thumbnail_key.storage.delete(images[0].thumbnail_key.name)
        GalleryImage.objects.filter(pk=images[0].pk).update(thumbnail_key="")
        owner_thumbnail = owner_http.get(f"{photo_url}?variant=thumbnail")
        self.assertEqual(owner_thumbnail.status_code, 200)
        _close_response_resources(owner_thumbnail)
        images[0].refresh_from_db()
        self.assertTrue(images[0].thumbnail_key)

    def test_gallery_upload_corrects_client_contact_and_delivers_original_to_portal(self):
        client_record = Client.objects.create(
            name="Cliente por corregir",
            email="old-gallery-owner@example.com",
            email_notifications_consented_at=timezone.now(),
        )
        owner_user = get_user_model().objects.create_user(
            username="corrected-gallery-owner",
            email=client_record.email,
            password=None,
        )
        client_record.user = owner_user
        client_record.save(update_fields=["user"])
        appointment = Appointment.objects.create(
            client=client_record,
            service=Service.objects.get(pk="portrait"),
            date=timezone.localdate() + timedelta(days=4),
            time_slot="14:00",
            selected_hours=1,
            status=Appointment.Status.CONFIRMED,
            total_amount=150,
            deposit_amount=45,
            balance_due=105,
        )
        original_bytes = BytesIO()
        Image.new("RGB", (12, 8), color=(41, 103, 167)).save(original_bytes, format="JPEG")
        original_bytes = original_bytes.getvalue()

        response = self.client.post(f"/api/v1/admin/appointments/{appointment.id}/gallery", {
            "recipientEmail": "corrected-gallery-owner@example.com",
            "recipientPhone": "+584121234567",
            "images": [SimpleUploadedFile("original.jpg", original_bytes, content_type="image/jpeg")],
        })

        self.assertEqual(response.status_code, 201, response.content)
        client_record.refresh_from_db()
        owner_user.refresh_from_db()
        self.assertEqual(client_record.email, "corrected-gallery-owner@example.com")
        self.assertEqual(client_record.phone, "+584121234567")
        self.assertEqual(owner_user.email, client_record.email)
        notification = NotificationDelivery.objects.get(event_type="gallery_ready")
        self.assertEqual(notification.recipient, client_record.email)

        self.client.force_login(owner_user)
        dashboard = self.client.get("/api/v1/client/dashboard")
        self.assertEqual(dashboard.status_code, 200)
        photo = dashboard.json()["appointments"][0]["galleries"][0]["photos"][0]
        delivered = self.client.get(f"{photo['url']}?download=1")
        self.assertEqual(delivered.status_code, 200)
        self.assertEqual(b"".join(delivered.streaming_content), original_bytes)
        _close_response_resources(delivered)

    def test_manual_gallery_without_appointment_is_permanent_and_visible_to_client(self):
        original_bytes_buffer = BytesIO()
        Image.new("RGB", (12, 8), color=(61, 124, 184)).save(original_bytes_buffer, format="JPEG")
        original_bytes = original_bytes_buffer.getvalue()
        response = self.client.post("/api/v1/admin/galleries/manual", {
            "recipientName": "Cliente sin reserva",
            "recipientEmail": "manual-album@example.com",
            "recipientPhone": "+584121234567",
            "albumTitle": "Retratos de otoño",
            "images": [SimpleUploadedFile("manual.jpg", original_bytes, content_type="image/jpeg")],
        })

        self.assertEqual(response.status_code, 201, response.content)
        gallery = Gallery.objects.get(pk=response.json()["gallery"]["id"])
        self.assertIsNone(gallery.appointment_id)
        self.assertEqual(gallery.client.email, "manual-album@example.com")
        self.assertEqual(gallery.title, "Retratos de otoño")
        self.assertIsNone(gallery.expires_at)
        catalog = self.client.get("/api/v1/admin/galleries")
        self.assertEqual(catalog.status_code, 200)
        self.assertEqual(catalog.json()["items"][0]["id"], str(gallery.id))

        sent = self.post_json("/api/v1/client/login/send", {"email": gallery.client.email})
        self.assertEqual(sent.status_code, 200)
        code = re.search(r"\b\d{6}\b", mail.outbox[-1].body).group()
        verified = self.post_json("/api/v1/client/login/verify", {"email": gallery.client.email, "code": code})
        self.assertEqual(verified.status_code, 200)
        account_page = self.client.get("/mi-cuenta/")
        self.assertContains(account_page, 'id="client-album-detail"')
        self.assertContains(account_page, 'id="client-photo-preview"')
        self.assertContains(account_page, 'id="client-photo-preview-print"')
        dashboard = self.client.get("/api/v1/client/dashboard")
        self.assertEqual(dashboard.status_code, 200)
        manual_album = dashboard.json()["manualGalleries"][0]
        self.assertEqual(manual_album["title"], "Retratos de otoño")
        self.assertIsNone(manual_album["expiresAt"])
        delivered = self.client.get(f"{manual_album['photos'][0]['url']}?download=1")
        self.assertEqual(delivered.status_code, 200)
        self.assertEqual(b"".join(delivered.streaming_content), original_bytes)
        _close_response_resources(delivered)

    def test_admin_can_append_replace_and_delete_photos_visible_to_client(self):
        client_record = Client.objects.create(
            name="Cliente álbum editable",
            email="editable-album@example.com",
            email_notifications_consented_at=timezone.now(),
        )
        owner_user = get_user_model().objects.create_user(
            username="editable-album-owner",
            email=client_record.email,
            password=None,
        )
        client_record.user = owner_user
        client_record.save(update_fields=["user"])
        appointment = Appointment.objects.create(
            client=client_record,
            service=Service.objects.get(pk="portrait"),
            date=timezone.localdate() + timedelta(days=4),
            time_slot="14:00",
            selected_hours=1,
            status=Appointment.Status.CONFIRMED,
            total_amount=150,
            deposit_amount=45,
            balance_due=105,
        )

        def jpeg_upload(name, color):
            content = BytesIO()
            Image.new("RGB", (12, 8), color=color).save(content, format="JPEG")
            return SimpleUploadedFile(name, content.getvalue(), content_type="image/jpeg")

        published = self.client.post(f"/api/v1/admin/appointments/{appointment.id}/gallery", {
            "images": [jpeg_upload("cover.jpg", (40, 100, 160))],
        })
        self.assertEqual(published.status_code, 201, published.content)
        gallery = Gallery.objects.get(pk=published.json()["gallery"]["id"])
        first_image = gallery.images.get()
        self.assertEqual(HttpClient().get("/api/v1/admin/galleries").status_code, 401)
        catalog = self.client.get("/api/v1/admin/galleries")
        self.assertEqual(catalog.status_code, 200)
        self.assertEqual(catalog.json()["items"][0]["id"], str(gallery.id))

        unauthorized = HttpClient().post(
            f"/api/v1/admin/galleries/{gallery.id}/images",
            {"images": [jpeg_upload("blocked.jpg", (1, 2, 3))]},
        )
        self.assertEqual(unauthorized.status_code, 401)
        appended = self.client.post(f"/api/v1/admin/galleries/{gallery.id}/images", {
            "images": [jpeg_upload("second.jpg", (180, 90, 40))],
        })
        self.assertEqual(appended.status_code, 201, appended.content)
        second_image = GalleryImage.objects.get(gallery=gallery, sort_order=1)
        self.assertEqual(
            NotificationDelivery.objects.filter(appointment=appointment, event_type="gallery_ready").count(),
            2,
        )

        owner_http = HttpClient()
        owner_http.force_login(owner_user)
        dashboard = owner_http.get("/api/v1/client/dashboard").json()
        self.assertEqual(len(dashboard["appointments"][0]["galleries"][0]["photos"]), 2)

        replacement_bytes = BytesIO()
        Image.new("RGB", (12, 8), color=(12, 140, 210)).save(replacement_bytes, format="JPEG")
        replacement_bytes = replacement_bytes.getvalue()
        replaced = self.client.post(
            f"/api/v1/admin/galleries/{gallery.id}/images/{first_image.id}/replace",
            {"image": SimpleUploadedFile("replacement.jpg", replacement_bytes, content_type="image/jpeg")},
        )
        self.assertEqual(replaced.status_code, 200, replaced.content)
        current_photo_url = replaced.json()["image"]["url"]
        delivered = owner_http.get(f"{current_photo_url}?download=1")
        self.assertEqual(delivered.status_code, 200)
        self.assertEqual(b"".join(delivered.streaming_content), replacement_bytes)

        removed = self.client.delete(f"/api/v1/admin/galleries/{gallery.id}/images/{second_image.id}")
        self.assertEqual(removed.status_code, 200, removed.content)
        updated = owner_http.get("/api/v1/client/dashboard").json()
        self.assertEqual(len(updated["appointments"][0]["galleries"][0]["photos"]), 1)

        deleted = self.client.delete(f"/api/v1/admin/galleries/{gallery.id}")
        self.assertEqual(deleted.status_code, 200, deleted.content)
        self.assertFalse(Gallery.objects.filter(pk=gallery.pk).exists())
        self.assertTrue(Appointment.objects.filter(pk=appointment.pk).exists())
        updated = owner_http.get("/api/v1/client/dashboard").json()
        self.assertEqual(updated["appointments"][0]["galleries"], [])

    def test_s3_gallery_storage_requires_credentials_and_keeps_bucket_private(self):
        with override_settings(
            GALLERY_STORAGE_BACKEND="s3",
            GALLERY_S3_BUCKET="private-gallery-test",
            GALLERY_S3_REGION="auto",
            GALLERY_S3_ENDPOINT_URL="https://objects.example.test",
            GALLERY_S3_ACCESS_KEY="access-key",
            GALLERY_S3_SECRET_KEY="secret-key",
            GALLERY_S3_PREFIX="private-galleries",
        ):
            storage = PrivateGalleryStorage()
            self.assertEqual(storage.backend.bucket_name, "private-gallery-test")
            self.assertIsNone(storage.backend.default_acl)
            self.assertTrue(storage.backend.querystring_auth)

        with override_settings(
            GALLERY_STORAGE_BACKEND="s3",
            GALLERY_S3_BUCKET="",
            GALLERY_S3_ACCESS_KEY="",
            GALLERY_S3_SECRET_KEY="",
        ), self.assertRaises(ImproperlyConfigured):
            PrivateGalleryStorage()

    def test_private_data_purge_defaults_to_dry_run_and_keeps_gallery_audit(self):
        appointment = Appointment.objects.create(
            client=Client.objects.create(name="Retención", email="retention@example.com"),
            service=Service.objects.get(pk="portrait"),
            date=timezone.localdate() - timedelta(days=100),
            time_slot="14:00",
            selected_hours=1,
            status=Appointment.Status.DELIVERED,
            total_amount=150,
            deposit_amount=45,
            balance_due=105,
        )
        gallery = Gallery.objects.create(
            appointment=appointment,
            access_pin=make_password("1234"),
            client_name="Retención",
            expires_at=timezone.now() - timedelta(days=100),
        )
        verification = EmailVerification.objects.create(
            email="old-verification@example.com",
            code_hash=make_password("123456"),
            expires_at=timezone.now() - timedelta(days=10),
        )
        bucket = RateLimitBucket.objects.create(
            key_hash="a" * 64,
            window_started_at=timezone.now() - timedelta(days=2),
            request_count=3,
            expires_at=timezone.now() - timedelta(days=1),
        )
        output = StringIO()
        with patch("apps.core.management.commands.purge_private_data.delete_gallery_files") as delete_files:
            call_command("purge_private_data", stdout=output)
            delete_files.assert_not_called()
        gallery.refresh_from_db()
        self.assertEqual(gallery.status, Gallery.Status.ACTIVE)
        self.assertTrue(EmailVerification.objects.filter(pk=verification.pk).exists())
        self.assertTrue(RateLimitBucket.objects.filter(pk=bucket.pk).exists())
        self.assertIn("Simulación solamente", output.getvalue())

        with patch("apps.core.management.commands.purge_private_data.delete_gallery_files") as delete_files:
            call_command("purge_private_data", apply=True, stdout=StringIO())
            delete_files.assert_called_once()
        gallery.refresh_from_db()
        self.assertEqual(gallery.status, Gallery.Status.EXPIRED)
        self.assertEqual(gallery.access_pin, "")
        self.assertFalse(EmailVerification.objects.filter(pk=verification.pk).exists())
        self.assertFalse(RateLimitBucket.objects.filter(pk=bucket.pk).exists())
        self.assertTrue(AppointmentAuditLog.objects.filter(
            appointment=appointment,
            summary="Archivos de galería eliminados por política de retención.",
        ).exists())


class LegacyImportTests(TestCase):
    def test_imports_existing_sqlite_records_idempotently(self):
        sqlite_path = Path(__file__).resolve().parents[2] / "data" / "eusnolia.db"
        source = sqlite3.connect(sqlite_path)
        expected = {
            "clients": source.execute("SELECT COUNT(*) FROM Users").fetchone()[0],
            "appointments": source.execute("SELECT COUNT(*) FROM Appointments").fetchone()[0],
            "payments": source.execute("SELECT COUNT(*) FROM Payments").fetchone()[0],
            "galleries": source.execute("SELECT COUNT(*) FROM Galleries").fetchone()[0],
            "images": source.execute("SELECT COUNT(*) FROM GalleryImages").fetchone()[0],
        }
        source.close()

        output = StringIO()
        call_command("import_legacy_sqlite", sqlite_path=str(sqlite_path), stdout=output)
        call_command("import_legacy_sqlite", sqlite_path=str(sqlite_path), stdout=StringIO())

        self.assertEqual(Client.objects.count(), expected["clients"])
        self.assertEqual(Appointment.objects.count(), expected["appointments"])
        self.assertEqual(Payment.objects.count(), expected["payments"])
        self.assertEqual(Gallery.objects.count(), expected["galleries"])
        self.assertEqual(AddOn.objects.count(), 4)
        self.assertEqual(Service.objects.count(), 4)
        self.assertIn("Importación completada", output.getvalue())