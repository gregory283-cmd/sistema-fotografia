import logging
import re
import ssl
from datetime import datetime, timedelta
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from html.parser import HTMLParser
from pathlib import Path

import requests
import truststore
from bs4 import BeautifulSoup
from django.conf import settings
from django.utils import timezone
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

from .models import BCVExchangeRate

logger = logging.getLogger(__name__)
_BCV_CA_BUNDLE = Path(__file__).resolve().parent / "certs" / "sectigo-public-server-authentication-ca-ov-r36.pem"


class BCVRateError(ValueError):
    pass


class _BCVTLSAdapter(HTTPAdapter):
    def init_poolmanager(self, *args, **kwargs):
        context = truststore.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        context.minimum_version = ssl.TLSVersion.TLSv1_2
        kwargs["ssl_context"] = context
        return super().init_poolmanager(*args, **kwargs)


def _official_response():
    url = "https://www.bcv.org.ve/"
    options = {
        "timeout": (5, 15), "allow_redirects": False,
        "headers": {"User-Agent": "Mozilla/5.0 (compatible; Eusnolia/1.0)", "Accept": "text/html,application/xhtml+xml", "Accept-Language": "es-VE,es;q=0.9"},
        "verify": getattr(settings, "BCV_CA_BUNDLE", "") or str(_BCV_CA_BUNDLE),
    }
    try:
        response = requests.get(url, **options)
        if response.status_code not in {429, 500, 502, 503, 504}:
            return response
    except requests.exceptions.SSLError:
        if not getattr(settings, "BCV_USE_SYSTEM_CA", True):
            raise
    with requests.Session() as session:
        session.mount(url, _BCVTLSAdapter(max_retries=Retry(
            total=2, connect=1, read=1, status=2, backoff_factor=0.2,
            status_forcelist=[429, 500, 502, 503, 504], allowed_methods=frozenset({"GET"}),
        )))
        return session.get(url, **options)


class _BCVRateParser(HTMLParser):
    def __init__(self):
        super().__init__()
        self.depth = 0
        self.in_value = False
        self.value = ""
        self.value_date = None

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if not self.depth and attrs.get("id") == "dolar":
            self.depth = 1
        elif self.depth and tag not in {"area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "param", "source", "track", "wbr"}:
            self.depth += 1
        if self.depth and tag == "strong":
            self.in_value = True
        if self.value and not self.depth and not self.value_date and attrs.get("property") == "dc:date" and attrs.get("content"):
            self.value_date = attrs["content"]

    def handle_endtag(self, tag):
        if tag == "strong":
            self.in_value = False
        if self.depth:
            self.depth -= 1

    def handle_data(self, data):
        if self.in_value:
            self.value += data


def parse_bcv_rate(html):
    parser = _BCVRateParser()
    parser.feed(html)
    soup = BeautifulSoup(html, "html.parser")
    dollar = soup.select_one("#dolar strong")
    if dollar:
        raw_rate = dollar.get_text(strip=True)
    else:
        dollar = soup.select_one("#dolar .field-content")
        raw_rate = re.sub(r"\b(?:USD|D[óo]lar)\b", "", dollar.get_text(" ", strip=True), flags=re.IGNORECASE).strip() if dollar else parser.value.strip()
    value_date_node = soup.select_one('[property="dc:date"][content]')
    raw_date = value_date_node.get("content") if value_date_node else parser.value_date
    if not re.fullmatch(r"(?:\d{1,3}(?:\.\d{3})+|\d+),\d{1,8}|\d+\.\d{1,8}", raw_rate) or not raw_date:
        raise BCVRateError("El BCV no devolvió una tasa USD y fecha de valor válidas.")
    try:
        rate = Decimal(raw_rate.replace(".", "").replace(",", ".") if "," in raw_rate else raw_rate).quantize(
            Decimal("0.0001"), rounding=ROUND_HALF_UP
        )
        value_date = datetime.fromisoformat(str(raw_date)).date()
    except (InvalidOperation, ValueError) as error:
        raise BCVRateError("El BCV devolvió una tasa USD o fecha de valor inválida.") from error
    if rate <= 0 or rate >= Decimal("1000000"):
        raise BCVRateError("La tasa USD publicada por el BCV está fuera de los límites admitidos.")
    return rate, value_date


def sync_bcv_rate():
    try:
        response = _official_response()
        response.raise_for_status()
        if response.status_code != 200 or len(response.content) > 2_000_000:
            raise BCVRateError("La respuesta del BCV no es válida.")
    except requests.RequestException as error:
        raise BCVRateError("No se pudo consultar el BCV mediante HTTPS.") from error
    rate, value_date = parse_bcv_rate(response.text)
    today = timezone.localdate()
    if not today - timedelta(days=10) <= value_date <= today + timedelta(days=14):
        raise BCVRateError("La fecha de valor del BCV está fuera del intervalo esperado.")
    return BCVExchangeRate.objects.update_or_create(value_date=value_date, defaults={"rate": rate, "source": "bcv.org.ve"})[0]


def fetch_bcv_rate():
    try:
        return sync_bcv_rate()
    except (requests.RequestException, BCVRateError):
        logger.warning("No se pudo sincronizar la tasa oficial BCV.", exc_info=True)
    try:
        response = requests.get(
            "https://ve.dolarapi.com/v1/dolares/oficial",
            timeout=(5, 15),
            headers={"User-Agent": "Mozilla/5.0 (compatible; Eusnolia/1.0)", "Accept": "application/json"},
        )
        response.raise_for_status()
        payload = response.json()
        rate = Decimal(str(payload["promedio"]))
        value_date = datetime.fromisoformat(payload["fechaActualizacion"].replace("Z", "+00:00")).date()
        today = timezone.localdate()
        if not rate.is_finite() or not 0 < rate < Decimal("1000000"):
            raise BCVRateError("Tasa alternativa no valida.")
        if not today - timedelta(days=10) <= value_date <= today:
            raise BCVRateError("Fecha alternativa no valida.")
        latest_official = BCVExchangeRate.objects.filter(source__icontains="bcv.org.ve").order_by("-value_date", "-fetched_at").first()
        if latest_official and latest_official.value_date > value_date:
            return latest_official
        record, _ = BCVExchangeRate.objects.get_or_create(
            value_date=value_date,
            defaults={"rate": rate.quantize(Decimal("0.0001"), rounding=ROUND_HALF_UP), "source": "ve.dolarapi.com"},
        )
        return BCVExchangeRate.objects.first() or record
    except (requests.RequestException, ValueError, KeyError, TypeError, InvalidOperation):
        logger.error("BCV y fuente alternativa no disponibles; se conserva la ultima tasa.", exc_info=True)
        record = BCVExchangeRate.objects.first()
        if record:
            return record
        raise BCVRateError("No existe una tasa BCV disponible. Configure una tasa manual.")