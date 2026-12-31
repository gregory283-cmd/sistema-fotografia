import secrets
import re
import time
import logging
from datetime import timedelta
from hmac import compare_digest
from mimetypes import guess_type
from pathlib import Path
from urllib.parse import quote, urlencode, urljoin, urlparse

import requests
from django.contrib.auth.decorators import login_required
from django.conf import settings
from django.core.paginator import Paginator
from django.core.cache import cache
from django.core.exceptions import ImproperlyConfigured
from django.db import DatabaseError, connection, transaction
from django.db.models import Case, Count, IntegerField, Q, Value, When
from django.http import HttpResponse, JsonResponse, StreamingHttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_GET, require_http_methods
from PIL import Image, UnidentifiedImageError

from apps.accounts.auth import admin_required, has_admin_access
from apps.accounts.models import AdminPasskey, Client, EmailVerification
from apps.bookings.models import Appointment, BCVExchangeRate, NotificationDelivery, Payment
from apps.bookings.bcv import BCVRateError
from apps.bookings.notifications import get_notification_channels_health, get_studio_alert_destinations
from apps.catalog.models import BCVRate
from apps.catalog.services import fetch_bcv_rate as sync_bcv_rate
from apps.galleries.models import Gallery, GalleryImage
from apps.bookings.notifications import process_due_notifications
from apps.catalog.instagram import (
    InstagramSyncError,
    exchange_unified_login_code,
    resolve_instagram_account,
    store_unified_login_token,
    sync_instagram_media,
)
from apps.catalog.forms import (
    AddOnPricingFormSet,
    ExperienceCredentialFormSet,
    ExperienceSlideFormSet,
    PortfolioCategoryForm,
    PortfolioCategoryFormSet,
    PortfolioMediaFormSet,
    PortfolioSettingsForm,
    ServicePricingFormSet,
)
from apps.catalog.models import (
    ExperienceCredential,
    ExperienceSlide,
    InstagramAccessToken,
    InstagramMedia,
    PortfolioCategory,
    PortfolioSettings,
    Service,
    AddOn,
)
from apps.catalog.seasons import SEASON_CATEGORY_SLUGS, active_season
from apps.catalog.services import catalog_payload

logger = logging.getLogger(__name__)


def _instagram_proxy_url(media, item_index=0, thumbnail=False, administrative=False):
    query = {}
    if thumbnail:
        query["thumbnail"] = "1"
    if administrative:
        query["admin"] = "1"
    url = reverse("instagram-media-proxy", args=(media.pk, item_index))
    return f"{url}?{urlencode(query)}" if query else url


def _instagram_preview_url(media):
    items = media.media_items if isinstance(media.media_items, list) else []
    first_item = items[0] if items else {}
    return _instagram_proxy_url(media, thumbnail=first_item.get("type") == "VIDEO")


def _instagram_hero_preview(media, item_index=0):
    items = media.media_items if isinstance(media.media_items, list) else []
    if not items:
        return {"type": "IMAGE", "url": _instagram_proxy_url(media), "poster_url": "", "caption": media.caption}
    if item_index < 0 or item_index >= len(items) or not isinstance(items[item_index], dict):
        item_index = 0
    item = items[item_index]
    media_type = str(item.get("type", "IMAGE")).upper()
    url = _instagram_proxy_url(media, item_index)
    if media_type == "VIDEO":
        return {
            "type": "VIDEO",
            "url": url,
            "poster_url": "" if media.local_file else _instagram_proxy_url(media, item_index, thumbnail=True),
            "caption": media.caption,
        }
    return {"type": "IMAGE", "url": url, "poster_url": "", "caption": media.caption}


def _portfolio_hero_preview(portfolio_settings):
    if portfolio_settings.hero_media:
        return _instagram_hero_preview(portfolio_settings.hero_media, portfolio_settings.hero_media_index)
    if portfolio_settings.hero_video:
        return {"type": "VIDEO", "url": portfolio_settings.hero_video.url, "poster_url": "", "caption": ""}
    if portfolio_settings.hero_image:
        return {"type": "IMAGE", "url": portfolio_settings.hero_image.url, "poster_url": "", "caption": ""}
    return None


def _validate_portfolio_uploads(uploads):
    if not uploads:
        return "Selecciona al menos un archivo multimedia."
    image_extensions = {".jpg", ".jpeg", ".png", ".webp"}
    video_extensions = {".mp4", ".webm"}
    for upload in uploads:
        extension = Path(upload.name).suffix.lower()
        if extension in image_extensions:
            if upload.size <= 0 or upload.size > 10 * 1024 * 1024:
                return "Cada imagen debe pesar como máximo 10 MB."
            try:
                with Image.open(upload) as image:
                    if image.format not in {"JPEG", "PNG", "WEBP"} or image.width * image.height > 40_000_000:
                        return "Una imagen no es válida o supera la resolución permitida."
                    image.verify()
            except (OSError, ValueError, UnidentifiedImageError, Image.DecompressionBombError):
                return "Uno de los archivos no es una imagen válida."
            finally:
                upload.seek(0)
        elif extension in video_extensions:
            if upload.size <= 0 or upload.size > 100 * 1024 * 1024:
                return "Cada video debe pesar como máximo 100 MB."
            header = upload.read(16)
            upload.seek(0)
            if extension == ".mp4" and b"ftyp" not in header[4:12]:
                return "Uno de los archivos MP4 no parece ser un video válido."
            if extension == ".webm" and not header.startswith(b"\x1a\x45\xdf\xa3"):
                return "Uno de los archivos WEBM no parece ser un video válido."
        else:
            return "Usa imágenes JPG, PNG o WEBP, y videos MP4 o WEBM."
    return ""


def _decorate_admin_media(media):
    if media.local_file:
        media_url = _instagram_proxy_url(media, administrative=True)
        media_type = "VIDEO" if media.media_type.upper() == "VIDEO" else "IMAGE"
        media.admin_preview_image_url = media_url
        media.admin_media_items = [{"type": media_type, "url": media_url, "thumbnail_url": media_url if media_type == "IMAGE" else ""}]
        return media
    items = media.media_items if isinstance(media.media_items, list) else []
    admin_items = []
    for item_index, item in enumerate(items):
        if not isinstance(item, dict):
            continue
        admin_items.append({
            "type": item.get("type", "IMAGE"),
            "url": _instagram_proxy_url(media, item_index, administrative=True),
            "thumbnail_url": _instagram_proxy_url(media, item_index, thumbnail=True, administrative=True),
        })
    if not admin_items:
        admin_items = [{
            "type": "IMAGE",
            "url": _instagram_proxy_url(media, administrative=True),
            "thumbnail_url": _instagram_proxy_url(media, thumbnail=True, administrative=True),
        }]
    first_item = items[0] if items and isinstance(items[0], dict) else {}
    preview_url = first_item.get("thumbnail_url") or first_item.get("url") or media.image_url
    media.admin_preview_image_url = preview_url if _is_trusted_instagram_media_url(preview_url) else _instagram_proxy_url(
        media, thumbnail=True, administrative=True
    )
    media.admin_media_items = admin_items
    return media


def _instagram_video_sequence(limit=12):
    sequence = []
    posts = InstagramMedia.objects.filter(is_visible=True).order_by("-published_at").only("pk", "media_items")[:100]
    for media in posts:
        items = media.media_items if isinstance(media.media_items, list) else []
        for item_index, item in enumerate(items):
            if not isinstance(item, dict) or str(item.get("type", "")).upper() != "VIDEO":
                continue
            sequence.append({
                "url": _instagram_proxy_url(media, item_index),
                "poster_url": "" if media.local_file else _instagram_proxy_url(media, item_index, thumbnail=True),
            })
            if len(sequence) >= limit:
                return sequence
    return sequence


def _is_trusted_instagram_media_url(value):
    parsed_url = urlparse(str(value or ""))
    hostname = (parsed_url.hostname or "").lower()
    allowed_host = hostname == "cdninstagram.com" or hostname.endswith((".cdninstagram.com", ".fbcdn.net"))
    return parsed_url.scheme == "https" and allowed_host


def _pagination_numbers(page):
    total = page.paginator.num_pages
    current = page.number
    visible = set(range(1, min(5, total) + 1))
    visible.update(range(max(1, current - 1), min(total, current + 1) + 1))
    visible.update(range(max(1, total - 1), total + 1))
    numbers = []
    previous = 0
    for number in sorted(visible):
        if previous and number - previous > 1:
            numbers.append(None)
        numbers.append(number)
        previous = number
    return numbers


def _client_email_verified(client):
    if not client:
        return False
    return bool(client.google_sub) or EmailVerification.objects.filter(
        email__iexact=client.email,
        purpose=EmailVerification.Purpose.CLIENT_LOGIN,
        consumed_at__isnull=False,
    ).exists()


def _public_site_context(request, portfolio_page_size):
    client = None
    if request.user.is_authenticated:
        client = Client.objects.filter(user=request.user, role=Client.Role.CLIENT).first()
    portfolio_settings = PortfolioSettings.objects.select_related("hero_media").filter(pk=1).first()
    season_mode = active_season(portfolio_settings.season_mode if portfolio_settings else "auto")
    visible_posts = InstagramMedia.objects.filter(is_visible=True).select_related("category")
    priority_category = SEASON_CATEGORY_SLUGS.get(season_mode)
    if priority_category:
        visible_posts = visible_posts.annotate(
            season_priority=Case(
                When(category__slug=priority_category, category__active=True, then=Value(0)),
                default=Value(1),
                output_field=IntegerField(),
            )
        ).order_by("season_priority", "-published_at")
    posts_page = Paginator(visible_posts, portfolio_page_size).get_page(request.GET.get("portfolio_page", "1"))
    instagram_posts = list(posts_page.object_list)
    for post in instagram_posts:
        post.media_json_id = f"instagram-media-{post.pk}"
        post.preview_image_url = _instagram_preview_url(post)
        public_media_items = []
        for item_index, item in enumerate(post.media_items if isinstance(post.media_items, list) else []):
            if not isinstance(item, dict):
                continue
            item_url = _instagram_proxy_url(post, item_index)
            public_media_items.append({
                "type": item.get("type", "IMAGE"),
                "url": item_url,
                "thumbnail_url": "" if post.local_file and item.get("type") == "VIDEO" else _instagram_proxy_url(post, item_index, thumbnail=True),
            })
        if not public_media_items:
            public_media_items = [{"type": "IMAGE", "url": post.preview_image_url,
                                   "thumbnail_url": post.preview_image_url}]
        post.public_media_items = public_media_items
    latest_post = visible_posts.first()
    has_custom_hero = bool(
        portfolio_settings
        and (portfolio_settings.hero_media_id or portfolio_settings.hero_video or portfolio_settings.hero_image)
    )
    use_video_sequence = bool(portfolio_settings and portfolio_settings.hero_video_sequence) or not has_custom_hero
    hero_video_sequence = _instagram_video_sequence() if use_video_sequence else []
    hero_preview = None if hero_video_sequence else (
        _portfolio_hero_preview(portfolio_settings) if portfolio_settings else None
    )
    hero_alt = "Retrato editorial de mujer"
    if portfolio_settings:
        hero_alt = portfolio_settings.hero_alt
        if not hero_video_sequence and not hero_preview and latest_post:
            hero_preview = _instagram_hero_preview(latest_post)
            hero_alt = latest_post.caption[:180] or hero_alt
    elif not hero_video_sequence and latest_post:
        hero_preview = _instagram_hero_preview(latest_post)
        hero_alt = latest_post.caption[:180] or hero_alt
    return {
        "client_account": client,
        "client_email_verified": _client_email_verified(client),
        "google_client_id": settings.GOOGLE_CLIENT_ID,
        "instagram_posts": instagram_posts,
        "has_uncategorized_posts": visible_posts.filter(category__isnull=True).exists(),
        "portfolio_posts_page": posts_page,
        "portfolio_page_numbers": _pagination_numbers(posts_page),
        "portfolio_categories": PortfolioCategory.objects.filter(active=True),
        "hero_image_url": hero_preview["url"] if hero_preview and hero_preview["type"] == "IMAGE" else None,
        "hero_video_url": hero_preview["url"] if hero_preview and hero_preview["type"] == "VIDEO" else None,
        "hero_poster_url": hero_preview["poster_url"] if hero_preview else "",
        "hero_video_sequence": hero_video_sequence,
        "hero_alt": hero_alt,
        "hero_preview": hero_preview,
        "season_mode": season_mode,
        "site_catalog": catalog_payload(),
    }


def index(request):
    return render(request, "index.html", _public_site_context(request, 12))


def portfolio(request):
    context = _public_site_context(request, 24)
    context["is_portfolio_page"] = True
    return render(request, "portfolio_page.html", context)


USE_EXPERIENCIa_DEMO = True

EXPERIENCIa_DEMO_CHAPTERS = [
    {"id":"demo-exp-1","number":"01","chapter_label":"APERTURA","kicker":"Eusnolia · Fotografía","title":"Una vida contada con luz","subtitle":"","image_url":"","image_alt":"Eusnolia, fotógrafa","object_position":"50% 15%","caption_title":"Eusnolia","caption_subtitle":"Fotógrafa","blocks":[{"type":"paragraph","lead":True,"text":"Una breve presentación para descubrir a la persona detrás de la cámara y la forma en que transforma instantes en recuerdos."}]},
    {"id":"demo-exp-2","number":"02","chapter_label":"CAPÍTULO I · EL COMIENZO","kicker":"PRIMERA MIRADA","title":"Todo empezó con una mirada","subtitle":"","image_url":"","image_alt":"Eusnolia, fotógrafa","object_position":"50% 15%","caption_title":"Eusnolia","caption_subtitle":"Fotógrafa","blocks":[
        {"type":"paragraph","text":"[Texto de muestra editable] La fotografía llegó como una conversación silenciosa con la luz: primero fue curiosidad, después fue método y finalmente se convirtió en una forma de preservar lo que parecía cotidiano."},
        {"type":"paragraph","text":"En aquellas primeras jornadas, Eusnolia aprendió a observar antes de encuadrar. Las sombras, el clima y el ritmo de las personas ofrecían más información que cualquier ajuste automático de cámara."},
        {"type":"paragraph","text":"Cada error aportó una pregunta nueva. ¿Qué gesto debía quedarse fuera de plano? ¿Qué luz hacía aparecer la textura de una mirada? ¿Cuándo una imagen estaba completa y cuándo todavía necesitaba silencio?"},
        {"type":"paragraph","text":"Con el tiempo, el estudio se volvió un lugar de escucha. La técnica dejó de ser el centro y comenzó a sostener una experiencia más humana: preparar, acompañar y permitir que la persona se reconociera frente al lente."},
        {"type":"paragraph","text":"Los primeros retratos no buscaban perfección. Buscaban verdad. Esa intención, sencilla y exigente al mismo tiempo, terminó definiendo una estética basada en piel natural, luz honesta y gestos espontáneos."},
        {"type":"paragraph","text":"Ese archivo inicial también enseñó la paciencia necesaria para esperar. A veces la fotografía decisiva ocurre después de la pose, cuando alguien respira, ríe o vuelve a ser ella misma."},
        {"type":"quote","text":"Una cámara ayuda a ver, pero escuchar es lo que permite reconocer qué merece quedar registrado.","cite":"Eusnolia · notas de archivo"},
        {"type":"timeline_item","year":"2016","title":"Primer archivo consciente","text":"Primeras sesiones personales y estudio sistemático de luz natural."},
        {"type":"timeline_item","year":"2018","title":"Mirada editorial","text":"Composición, secuencia narrativa y selección cuidadosa de retratos."},
        {"type":"timeline_item","year":"2021","title":"Encuentros y proyectos","text":"Trabajo con familias, parejas y equipos creativos en locaciones diversas."},
        {"type":"timeline_item","year":"2024","title":"Estética propia","text":"Una práctica centrada en memoria, cercanía y dirección natural."},
        {"type":"highlight_grid","items":[{"value":"Luz natural","label":"Sello visual","detail":"Tonos fieles y atmósferas serenas."},{"value":"Paciencia","label":"Método","detail":"Observar antes de encuadrar."},{"value":"Memoria","label":"Propósito","detail":"Imágenes hechas para perdurar."},{"value":"Cercanía","label":"Dirección","detail":"Acompañamiento sin poses rígidas."}]}
    ]},
    {"id":"demo-exp-3","number":"03","chapter_label":"CAPÍTULO II · APRENDIZAJE","kicker":"FORMACIÓN Y OFICIO","title":"Aprender a mirar mejor","subtitle":"","image_url":"","image_alt":"Eusnolia, fotógrafa","object_position":"50% 15%","caption_title":"Eusnolia","caption_subtitle":"Fotógrafa","blocks":[
        {"type":"paragraph","text":"[Texto de muestra editable] La formación continúa combinando teoría, práctica y observación. Cada taller aporta herramientas, pero es el ejercicio repetido frente a situaciones reales el que transforma esas herramientas en criterio."},
        {"type":"paragraph","text":"La iluminación exige leer direcciones, contrastes y reflejos. Una ventana puede ser suave o dramática según la hora, la distancia y los elementos que rodean al retratado."},
        {"type":"paragraph","text":"La dirección fotográfica busca hacer visible lo natural. Una indicación pequeña puede cambiar la postura completa sin convertir el encuentro en una sesión rígida."},
        {"type":"checklist","title":"Formación y práctica","items":["Fundamentos de luz natural","Composición y encuadre","Dirección cercana","Edición cromática","Selección editorial","Archivo e impresión"]},
        {"type":"quote","text":"Dominar la cámara permite olvidarse de ella y prestar atención completa a la persona.","cite":"Cuaderno de estudio"},
        {"type":"timeline_item","year":"Formación","title":"Talleres de retrato","text":"Práctica de luz de ventana, exteriores y hora dorada."},
        {"type":"timeline_item","year":"Mentoría","title":"Narrativa visual","text":"Construcción de secuencias y coherencia editorial."}
    ]},
    {"id":"demo-exp-4","number":"04","chapter_label":"CAPÍTULO III · LA EXPERIENCIA","kicker":"DEL ENCUENTRO A LA IMAGEN","title":"Una sesión también es una historia","subtitle":"","image_url":"","image_alt":"Eusnolia, fotógrafa","object_position":"50% 15%","caption_title":"Eusnolia","caption_subtitle":"Fotógrafa","blocks":[
        {"type":"paragraph","text":"[Texto de muestra editable] Una sesión comienza mucho antes de pulsar el obturador. La conversación previa permite entender qué se quiere recordar, qué atmósfera buscar y qué detalles hacen única la historia."},
        {"type":"paragraph","text":"En el primer tramo, se define el ritmo del encuentro: vestuario, locación, horario y propósito emocional. Esta preparación reduce incertidumbre y deja espacio para la espontaneidad."},
        {"type":"paragraph","text":"Durante la sesión, la dirección se adapta a cada persona. Algunas necesitan indicaciones concretas y otras prefieren sugerencias mínimas. El objetivo siempre es facilitar gestos auténticos."},
        {"type":"paragraph","text":"La observación continúa entre tomas: manos, miradas, sombras y pausas suelen aportar imágenes tan importantes como las poses principales."},
        {"type":"paragraph","text":"Después del encuentro, la selección y el revelado buscan una narrativa completa, no una acumulación de fotografías similares. Se cuidan color, consistencia y posibilidad de impresión."},
        {"type":"highlight_grid","items":[{"value":"1 · Conversación","label":"Preparación","detail":"Objetivos, estilo y contexto."},{"value":"2 · Luz","label":"Encuentro","detail":"Locación y atmósfera."},{"value":"3 · Dirección","label":"Sesión","detail":"Gestos naturales y cercanos."},{"value":"4 · Entrega","label":"Memoria","detail":"Selección y archivo."}]},
        {"type":"checklist","title":"Recomendaciones previas","items":["Llegar con tiempo","Preparar vestuario","Revisar locación","Compartir referencias","Descansar antes","Priorizar comodidad","Confirmar horarios"]},
        {"type":"quote","text":"Las mejores fotografías muchas veces aparecen un segundo después de la pose.","cite":"Eusnolia · experiencia de sesión"}
    ]},
    {"id":"demo-exp-5","number":"05","chapter_label":"CIERRE · FUENTES Y MEMORIA","kicker":"REFERENCIAS","title":"Una historia con fuentes claras","subtitle":"","image_url":"","image_alt":"Eusnolia, fotógrafa","object_position":"50% 15%","caption_title":"Eusnolia","caption_subtitle":"Fotógrafa","blocks":[
        {"type":"paragraph","text":"[Texto de muestra editable] Este cierre reúne referencias genéricas utilizadas para probar la composición editorial. Deben reemplazarse por fuentes reales antes de una publicación definitiva."},
        {"type":"paragraph","text":"El registro de procedencias permite distinguir entre formación propia, ideas de autores y contenido institucional sin presentar como verificable aquello que todavía requiere comprobación."},
        {"type":"reference_apa","text":"[Ejemplo editable] Barthes, R. (1980). La cámara lúcida. Editorial de ejemplo."},
        {"type":"reference_apa","text":"[Ejemplo editable] Sontag, S. (1977). Sobre la fotografía. Editorial de ejemplo."},
        {"type":"reference_apa","text":"[Ejemplo editable] Berger, J. (1972). Modos de ver. Editorial de ejemplo."},
        {"type":"reference_apa","text":"[Ejemplo editable] Archivo Eusnolia Fotografía. (2026). Cuaderno creativo. Colección privada."},
        {"type":"reference_apa","text":"[Ejemplo editable] Instituto de Fotografía. (2024). Luz y retrato. Publicación institucional."},
        {"type":"reference_apa","text":"[Ejemplo editable] Asociación Editorial. (2023). Manual de narrativa visual. Editorial de ejemplo."}
    ]}
]


def _ensure_experience_slides():
    defaults = [
        (0, "Eusnolia · Fotografía", "APERTURA", "Una vida contada con luz", "Una presentación para descubrir a la persona detrás de la cámara: sus comienzos, lo que ha aprendido y la forma en que transforma instantes en recuerdos."),
        (1, "Capítulo I · El comienzo", "PRIMERA MIRADA", "Todo empezó con una mirada", "Este es el lugar para contar el primer recuerdo real que marcó el encuentro de Eusnolia con la fotografía."),
        (2, "Capítulo II · Aprendizaje", "FORMACIÓN Y OFICIO", "Aprender a mirar mejor", "Completa este capítulo con estudios, cursos, certificaciones y mentores que Eusnolia quiera destacar."),
        (3, "Capítulo III · La experiencia", "DEL ENCUENTRO A LA IMAGEN", "Una sesión también es una historia", "Describe cómo prepara Eusnolia cada encuentro y cómo acompaña a las personas hasta crear una imagen que perdure."),
        (4, "Cierre · Fuentes y memoria", "REFERENCIAS", "Una historia con fuentes claras", "Registra datos históricos, citas y procedencias siguiendo las normas APA 7.ª edición."),
    ]
    for sort_order, eyebrow, chapter_label, title, body in defaults:
        ExperienceSlide.objects.get_or_create(
            sort_order=sort_order,
            defaults={"eyebrow": eyebrow, "chapter_label": chapter_label, "title": title, "body": body},
        )


def experience(request):
    portfolio_settings = PortfolioSettings.objects.only("season_mode").filter(pk=1).first()
    _ensure_experience_slides()
    slides = ExperienceSlide.objects.all()
    credentials = ExperienceCredential.objects.all()
    chapters = []
    for index, slide in enumerate(slides):
        blocks = [{"type": "paragraph", "lead": True, "text": slide.body}]
        if slide.quote:
            blocks.append({"type": "quote", "text": slide.quote, "cite": "Eusnolia Fotografía"})
        if slide.citation:
            blocks.append({"type": "reference_apa", "text": slide.citation})
        if index == 2 and credentials:
            blocks.append({
                "type": "highlight_grid",
                "items": [{"value": item.title, "label": item.institution or "Certificación", "detail": item.description or item.year} for item in credentials],
            })
        try:
            image_url = slide.photo.url if slide.photo else ""
        except (ValueError, OSError):
            image_url = ""
        chapters.append({
            "id": slide.pk,
            "number": f"{index + 1:02d}",
            "chapter_label": slide.chapter_label,
            "kicker": slide.eyebrow,
            "title": slide.title,
            "subtitle": "",
            "image_url": image_url,
            "image_alt": slide.photo_alt or slide.title,
            "object_position": "50% 15%",
            "caption_title": "Eusnolia",
            "caption_subtitle": "Fotógrafa",
            "blocks": blocks,
        })
    if USE_EXPERIENCIa_DEMO:
        chapters = EXPERIENCIa_DEMO_CHAPTERS
    experiencia_data = {"chapters": chapters}
    client = None
    if request.user.is_authenticated:
        client = Client.objects.filter(user=request.user, role=Client.Role.CLIENT).first()
    return render(request, "experience_page.html", {
        "client_account": client,
        "client_email_verified": _client_email_verified(client),
        "season_mode": active_season(portfolio_settings.season_mode if portfolio_settings else "auto"),
        "experience_slides": slides,
        "experience_credentials": credentials,
        "experiencia_data": experiencia_data,
    })


def booking(request):
    context = _public_site_context(request, 4)
    context["booking_page"] = True
    return render(request, "booking.html", context)


@require_GET
def instagram_media_proxy(request, media_id, item_index):
    administrative = request.GET.get("admin") == "1"
    if administrative and not has_admin_access(request.user):
        return HttpResponse(status=403)
    media_queryset = InstagramMedia.objects.filter(pk=media_id)
    if not administrative:
        media_queryset = media_queryset.filter(Q(is_visible=True) | Q(hero_settings__isnull=False))
    media = media_queryset.first()
    if not media:
        return HttpResponse(status=404)

    if media.local_file:
        try:
            stored_file = media.local_file.open("rb")
        except (OSError, ValueError):
            return HttpResponse(status=404)
        file_size = media.local_file.size
        status_code = 200
        start = 0
        end = file_size - 1
        range_header = request.headers.get("Range", "")
        match = re.fullmatch(r"bytes=(\d*)-(\d*)", range_header)
        if match and (match.group(1) or match.group(2)):
            start = int(match.group(1)) if match.group(1) else max(0, file_size - int(match.group(2)))
            end = int(match.group(2)) if match.group(2) and match.group(1) else file_size - 1
            if start >= file_size or start > end:
                stored_file.close()
                response = HttpResponse(status=416)
                response["Content-Range"] = f"bytes */{file_size}"
                return response
            end = min(end, file_size - 1)
            status_code = 206
        stored_file.seek(start)
        remaining = end - start + 1
        content_type = guess_type(media.local_file.name)[0] or "application/octet-stream"

        def stream_local_file():
            nonlocal remaining
            try:
                while remaining:
                    chunk = stored_file.read(min(64 * 1024, remaining))
                    if not chunk:
                        break
                    remaining -= len(chunk)
                    yield chunk
            finally:
                stored_file.close()

        response = StreamingHttpResponse(stream_local_file(), status=status_code, content_type=content_type)
        response["Accept-Ranges"] = "bytes"
        response["Content-Length"] = str(end - start + 1)
        if status_code == 206:
            response["Content-Range"] = f"bytes {start}-{end}/{file_size}"
        response["Cache-Control"] = "private, no-store" if administrative else "public, max-age=3600"
        response["Cross-Origin-Resource-Policy"] = "same-origin"
        response["X-Content-Type-Options"] = "nosniff"
        return response

    items = media.media_items if isinstance(media.media_items, list) else []
    item = items[item_index] if item_index < len(items) and isinstance(items[item_index], dict) else None
    if item is None and item_index == 0:
        item = {"type": "IMAGE", "url": media.image_url, "thumbnail_url": media.image_url}
    if item is None:
        return HttpResponse(status=404)

    thumbnail = request.GET.get("thumbnail") == "1"
    media_url = item.get("thumbnail_url") if thumbnail else item.get("url")
    media_url = media_url or item.get("url") or media.image_url
    if not _is_trusted_instagram_media_url(media_url):
        return HttpResponse(status=404)

    request_headers = {
        "Accept": "image/avif,image/webp,image/*,video/*,*/*;q=0.8",
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/131.0 Safari/537.36",
        "Referer": "https://www.instagram.com/",
    }
    range_header = request.headers.get("Range", "")
    if range_header and re.fullmatch(r"bytes=\d*-\d*", range_header):
        request_headers["Range"] = range_header
    elif not thumbnail and str(item.get("type", "")).upper() == "VIDEO":
        request_headers["Range"] = "bytes=0-"
    request_url = media_url
    redirect_statuses = {301, 302, 303, 307, 308}
    transient_statuses = {429, 502, 503, 504}

    for redirect_count in range(6):
        upstream = None
        for attempt in range(3):
            try:
                candidate = requests.get(
                    request_url,
                    headers=request_headers,
                    stream=True,
                    timeout=(5, 25),
                    allow_redirects=False,
                )
            except requests.RequestException as exc:
                logger.warning("Instagram media proxy attempt %s failed for %s: %s", attempt + 1, request_url, exc)
                if attempt < 2:
                    time.sleep(min(0.15 * (attempt + 1), 0.3))
                    continue
                return HttpResponse(status=502)

            if candidate.status_code == 403:
                candidate.close()
                refresh_key = f"instagram-media-refresh:{media_id}"
                if cache.add(refresh_key, True, timeout=600):
                    try:
                        sync_instagram_media()
                        refreshed_media = InstagramMedia.objects.filter(pk=media_id).first()
                        refreshed_items = refreshed_media.media_items if refreshed_media and isinstance(refreshed_media.media_items, list) else []
                        refreshed_item = refreshed_items[item_index] if item_index < len(refreshed_items) and isinstance(refreshed_items[item_index], dict) else None
                        if refreshed_item:
                            refreshed_url = refreshed_item.get("thumbnail_url") if thumbnail else refreshed_item.get("url")
                            refreshed_url = refreshed_url or refreshed_item.get("url") or refreshed_media.image_url
                            if _is_trusted_instagram_media_url(refreshed_url):
                                request_url = refreshed_url
                                media_url = refreshed_url
                                continue
                        cache.delete(refresh_key)
                    except Exception:
                        cache.delete(refresh_key)
                        logger.exception("Instagram media refresh failed for media %s", media_id)
                return HttpResponse(status=502)

            if candidate.status_code not in transient_statuses:
                upstream = candidate
                break
            retry_after = candidate.headers.get("Retry-After")
            candidate.close()
            logger.warning("Instagram CDN transient status %s for %s (attempt %s)", candidate.status_code, request_url, attempt + 1)
            if attempt < 2:
                try:
                    delay = min(max(float(retry_after or 0), 0.15 * (attempt + 1)), 1.0)
                except (TypeError, ValueError):
                    delay = 0.15 * (attempt + 1)
                time.sleep(delay)
                continue
            return HttpResponse(status=502)

        if upstream is None:
            return HttpResponse(status=502)
        if upstream.status_code not in redirect_statuses:
            break
        location = upstream.headers.get("Location")
        redirect_url = urljoin(request_url, location) if location else ""
        upstream.close()
        if redirect_count == 5 or not _is_trusted_instagram_media_url(redirect_url):
            return HttpResponse(status=502)
        request_url = redirect_url

    if upstream.status_code not in {200, 206, 416}:
        upstream.close()
        return HttpResponse(status=502)
    content_type = upstream.headers.get("Content-Type", "").split(";", 1)[0].lower()
    if not (content_type.startswith("image/") or content_type.startswith("video/")):
        upstream.close()
        return HttpResponse(status=415)

    def stream_content():
        try:
            yield from upstream.iter_content(chunk_size=64 * 1024)
        finally:
            upstream.close()

    response = StreamingHttpResponse(stream_content(), status=upstream.status_code, content_type=content_type)
    for header in ("Content-Length", "Content-Range", "Accept-Ranges"):
        if header in upstream.headers:
            response[header] = upstream.headers[header]
    response["Cache-Control"] = "public, max-age=3600, stale-while-revalidate=3600"
    response["Cross-Origin-Resource-Policy"] = "same-origin"
    return response


def admin_dashboard(request):
    admin_authenticated = has_admin_access(request.user)
    if admin_authenticated:
        return redirect("admin-summary")
    portfolio_settings = PortfolioSettings.objects.filter(pk=1).first()
    return render(request, "dashboard/admin_login.html", {
        "passkey_available": AdminPasskey.objects.exists(),
        "season_mode": active_season(portfolio_settings.season_mode if portfolio_settings else "auto"),
    })


def _admin_module(request, module, template):
    if not has_admin_access(request.user):
        appointment_id = request.GET.get("appointment", "")
        if module == "agenda" and re.fullmatch(r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}", appointment_id):
            return redirect(f"{reverse('admin_dashboard')}?{urlencode({'appointment': appointment_id})}")
        return redirect("admin_dashboard")
    portfolio_settings = PortfolioSettings.objects.filter(pk=1).first()
    context = {
        "module": module,
        "season_mode": active_season(portfolio_settings.season_mode if portfolio_settings else "auto"),
    }
    if module == "summary":
        from apps.dashboard.views import get_operational_counts

        context.update(get_operational_counts())
        context["summary_bcv_rate"] = BCVRate.get_latest_record()
        if not context["summary_bcv_rate"]:
            try:
                from apps.catalog.services import fetch_bcv_rate

                fetch_bcv_rate()
                context["summary_bcv_rate"] = BCVRate.get_latest_record()
            except Exception:
                context["summary_bcv_rate"] = None
    elif module == "agenda":
        context.update({
            "admin_authenticated": True,
            "instagram_connected": InstagramAccessToken.objects.filter(pk=1).exists(),
        })
    elif module == "settings":
        context["admin_passkeys"] = AdminPasskey.objects.filter(user=request.user)
    return render(request, template, context)


def admin_summary(request):
    return _admin_module(request, "summary", "dashboard/admin_summary.html")


def admin_payments(request):
    return _admin_module(request, "payments", "dashboard/admin_payments.html")


def admin_agenda(request):
    return _admin_module(request, "agenda", "dashboard/admin.html")


def admin_albums(request):
    return _admin_module(request, "albums", "dashboard/admin_albums.html")


def admin_notifications_page(request):
    if not has_admin_access(request.user):
        return redirect("admin_dashboard")

    deliveries = NotificationDelivery.objects.all()
    return render(request, "dashboard/admin_notifications.html", {
        "module": "notifications",
        "studio_notification_destinations": get_studio_alert_destinations(request.user),
        "notification_channels_health": get_notification_channels_health(),
        "notifications_sent": deliveries.filter(status=NotificationDelivery.Status.SENT).count(),
        "notifications_queued": deliveries.filter(
            status__in=[NotificationDelivery.Status.QUEUED, NotificationDelivery.Status.SENDING],
        ).count(),
        "notifications_attention": deliveries.filter(status=NotificationDelivery.Status.FAILED).count(),
        "notifications_overdue": deliveries.filter(
            status=NotificationDelivery.Status.QUEUED,
            next_attempt_at__lte=timezone.now() - timedelta(minutes=10),
        ).count(),
    })


def admin_experience(request):
    if not has_admin_access(request.user):
        return redirect("admin_dashboard")

    _ensure_experience_slides()
    portfolio_settings = PortfolioSettings.objects.filter(pk=1).first()
    is_bound = request.method == "POST"
    slide_formset = ExperienceSlideFormSet(
        request.POST if is_bound else None,
        request.FILES if is_bound else None,
        queryset=ExperienceSlide.objects.order_by("sort_order"),
        prefix="slides",
    )
    credential_formset = ExperienceCredentialFormSet(
        request.POST if is_bound else None,
        request.FILES if is_bound else None,
        queryset=ExperienceCredential.objects.all(),
        prefix="credentials",
    )
    if is_bound and "save_experience" in request.POST:
        if slide_formset.is_valid() and credential_formset.is_valid():
            with transaction.atomic():
                slide_formset.save()
                credential_formset.save()
            return redirect(f"{reverse('admin-experience')}?saved=1")

    return render(request, "dashboard/admin_experience.html", {
        "module": "experience",
        "season_mode": active_season(portfolio_settings.season_mode if portfolio_settings else "auto"),
        "slide_formset": slide_formset,
        "credential_formset": credential_formset,
        "saved": request.GET.get("saved") == "1",
    })


def admin_settings(request):
    try:
        return _admin_settings_impl(request)
    except Exception as error:
        logger.exception("ADMIN_SETTINGS_EXCEPTION %s", type(error).__name__)
        return HttpResponse(
            f"ADMIN_SETTINGS_EXCEPTION: {type(error).__name__}: {error}",
            status=500,
            content_type="text/plain; charset=utf-8",
        )


def _admin_settings_impl(request):
    if not has_admin_access(request.user):
        return redirect("admin_dashboard")

    try:
        portfolio_settings, _ = PortfolioSettings.objects.get_or_create(pk=1)
        category_queryset = PortfolioCategory.objects.order_by("sort_order", "name").annotate(media_count=Count("media"))
    except Exception:
        logger.exception("ADMIN_SETTINGS_DB_SETUP_ERROR")
        raise
    if request.method == "POST" and request.POST.get("category_action"):
        action = request.POST["category_action"]
        category_id = request.POST.get("category_id", "")
        category = category_queryset.filter(pk=category_id).first() if category_id.isdecimal() else None
        if action == "create":
            category_form = PortfolioCategoryForm(request.POST)
            if category_form.is_valid():
                category_form.save()
                return redirect(f"{reverse('admin-settings')}?category_saved=created")
            return redirect(f"{reverse('admin-settings')}?category_error=name")
        if action == "save" and category:
            category_form = PortfolioCategoryForm(request.POST, instance=category)
            if category_form.is_valid():
                category_form.save()
                return redirect(f"{reverse('admin-settings')}?category_saved=updated")
            return redirect(f"{reverse('admin-settings')}?category_error=name")
        if action == "delete" and category:
            category.delete()
            return redirect(f"{reverse('admin-settings')}?category_saved=deleted")
        if action == "upload" and category:
            uploads = request.FILES.getlist("media_files")
            error = _validate_portfolio_uploads(uploads)
            if error:
                return redirect(f"{reverse('admin-settings')}?category_error=upload")
            first_published_at = timezone.now()
            with transaction.atomic():
                for index, upload in enumerate(uploads):
                    media_type = "VIDEO" if Path(upload.name).suffix.lower() in {".mp4", ".webm"} else "IMAGE"
                    media = InstagramMedia.objects.create(
                        instagram_id=f"local-{secrets.token_urlsafe(24)}",
                        media_type=media_type,
                        caption=Path(upload.name).stem[:500],
                        published_at=first_published_at - timedelta(microseconds=index),
                        category=category,
                        is_visible=True,
                    )
                    media.local_file.save(upload.name, upload, save=False)
                    media.media_items = [{
                        "type": media_type,
                        "url": media.local_file.url,
                        "thumbnail_url": media.local_file.url if media_type == "IMAGE" else "",
                    }]
                    media.save(update_fields=["local_file", "media_items"])
            return redirect(f"{reverse('admin-settings')}?category_saved={len(uploads)}")
        return redirect(f"{reverse('admin-settings')}?category_error=missing")

    if request.method == "POST" and request.POST.get("delete_category_id"):
        category_id = request.POST.get("delete_category_id", "")
        category = category_queryset.filter(pk=category_id).first() if category_id.isdecimal() else None
        if category:
            category.delete()
        return redirect("admin-settings")

    data = request.POST if request.method == "POST" else None
    files = request.FILES if request.method == "POST" else None
    try:
        settings_form = PortfolioSettingsForm(data, files, instance=portfolio_settings, prefix="settings")
        category_data = data if data and "categories-TOTAL_FORMS" in data else None
        category_formset = PortfolioCategoryFormSet(category_data, queryset=category_queryset, prefix="categories")
        category_create_form = PortfolioCategoryForm()
        category_create_form.initial["active"] = True
    except Exception:
        logger.exception("ADMIN_SETTINGS_FORM_SETUP_ERROR")
        raise
    if request.method == "POST" and settings_form.is_valid() and (
        not category_formset.is_bound or category_formset.is_valid()
    ):
        with transaction.atomic():
            settings_form.save()
            if category_formset.is_bound:
                category_formset.save()
        return redirect(f"{reverse('admin-settings')}?saved=1")

    try:
        hero_page = Paginator(InstagramMedia.objects.order_by("-published_at"), 36).get_page(
            request.GET.get("hero_page", "1")
        )
    except Exception:
        logger.exception("ADMIN_SETTINGS_HERO_PAGE_ERROR")
        raise
    for media in hero_page.object_list:
        try:
            _decorate_admin_media(media)
        except Exception:
            logger.exception("ADMIN_SETTINGS_HERO_DECORATION_ERROR media_id=%s", media.pk)
    try:
        hero_preview = _portfolio_hero_preview(portfolio_settings)
    except Exception:
        logger.exception("ADMIN_SETTINGS_HERO_PREVIEW_ERROR")
        hero_preview = None
    try:
        return render(request, "dashboard/admin_settings.html", {
        "module": "settings",
        "season_mode": active_season(portfolio_settings.season_mode),
        "configured_season_mode": portfolio_settings.season_mode,
        "portfolio_settings_form": settings_form,
        "category_formset": category_formset,
        "category_forms": [PortfolioCategoryForm(instance=category) for category in category_queryset],
        "category_create_form": category_create_form,
        "category_saved": request.GET.get("category_saved", ""),
        "category_error": request.GET.get("category_error", ""),
        "portfolio_categories": category_queryset,
        "hero_preview": hero_preview,
        "hero_page": hero_page,
        "hero_page_numbers": _pagination_numbers(hero_page),
        "hero_picker_open": "hero_page" in request.GET,
        "hero_picker_open": "hero_page" in request.GET,
        "admin_passkeys": AdminPasskey.objects.filter(user=request.user),
        "saved": request.GET.get("saved") == "1",
        "instagram_connected": InstagramAccessToken.objects.filter(pk=1).exists(),
        "bcv_current_rate": BCVRate.get_latest_record(),
        "bcv_future_rate": BCVExchangeRate.objects.filter(value_date__gt=timezone.localdate()).order_by("value_date").first() if BCVExchangeRate.objects.filter(value_date__gt=timezone.localdate()).exists() else None,
        "bcv_oldest_accepted_date": timezone.localdate() - timedelta(days=10),
    })
    except Exception:
        logger.exception("ADMIN_SETTINGS_RENDER_ERROR")
        raise


def admin_portfolio(request):
    if not has_admin_access(request.user):
        return redirect("admin_dashboard")

    requested_page = request.POST.get("posts_page", "1") if request.method == "POST" else request.GET.get("posts_page", "1")
    category_queryset = PortfolioCategory.objects.order_by("sort_order", "name")
    portfolio_categories = list(category_queryset.annotate(post_count=Count("media")))
    category_filter = request.POST.get("category_id", "unassigned") if request.method == "POST" else request.GET.get("category_id", "unassigned")
    selected_category = None
    post_queryset = InstagramMedia.objects.order_by("-published_at")
    if category_filter == "unassigned":
        post_queryset = post_queryset.filter(category__isnull=True)
    elif category_filter != "all":
        selected_category = category_queryset.filter(pk=category_filter).first()
        if selected_category:
            post_queryset = post_queryset.filter(category=selected_category)
        else:
            category_filter = "unassigned"
            post_queryset = post_queryset.filter(category__isnull=True)
    bulk_posts_queryset = post_queryset
    posts_page = Paginator(bulk_posts_queryset, 24).get_page(requested_page)
    post_queryset = posts_page.object_list
    data = request.POST if request.method == "POST" else None
    media_formset = PortfolioMediaFormSet(data, queryset=post_queryset, prefix="posts")
    category_choices = [("", "---------"), *((str(category.pk), category.name) for category in portfolio_categories)]
    for form in media_formset.forms:
        form.fields["category"].choices = category_choices
        _decorate_admin_media(form.instance)

    if request.method == "POST":
        if request.POST.get("portfolio_action") == "sync_instagram":
            try:
                synced_count = sync_instagram_media()
            except Exception:
                logger.exception("Error al sincronizar Instagram desde el panel")
                return redirect(
                    f"{reverse('admin-portfolio')}?sync_error=1&category_id={category_filter}&posts_page={posts_page.number}"
                )
            return redirect(
                f"{reverse('admin-portfolio')}?sync_count={synced_count}&category_id={category_filter}&posts_page={posts_page.number}"
            )
        if request.POST.get("portfolio_action") == "assign_selected":
            page_post_ids = {str(post_id) for post_id in posts_page.object_list.values_list("pk", flat=True)}
            selected_ids = page_post_ids.intersection(request.POST.getlist("selected_posts"))
            target_category_id = request.POST.get("target_category_id", "")
            if target_category_id == "__unassigned__":
                target_category = None
                target_filter = "unassigned"
            else:
                target_category = category_queryset.filter(pk=target_category_id).first()
                if target_category is None:
                    return redirect(f"{reverse('admin-portfolio')}?category_id={category_filter}&bulk_error=category")
                target_filter = str(target_category.pk)
            updated_count = bulk_posts_queryset.filter(pk__in=selected_ids).update(category=target_category)
            if not updated_count:
                return redirect(f"{reverse('admin-portfolio')}?category_id={category_filter}&bulk_error=selection")
            return redirect(
                f"{reverse('admin-portfolio')}?category_id={target_filter}&posts_page={posts_page.number}&assigned={updated_count}#portfolio-admin-posts"
            )

        if media_formset.is_valid():
            with transaction.atomic():
                media_formset.save()
            return redirect(f"{reverse('admin-portfolio')}?saved=1&category_id={category_filter}&posts_page={posts_page.number}")

    return render(request, "dashboard/admin_portfolio.html", {
        "module": "portfolio",
        "season_mode": active_season(
            PortfolioSettings.objects.filter(pk=1).values_list("season_mode", flat=True).first() or "auto"
        ),
        "instagram_connected": InstagramAccessToken.objects.filter(pk=1).exists(),
        "admin_instagram_posts": media_formset,
        "posts_page": posts_page,
        "posts_page_numbers": _pagination_numbers(posts_page),
        "portfolio_categories": portfolio_categories,
        "selected_category": selected_category,
        "category_filter": category_filter,
        "unassigned_count": InstagramMedia.objects.filter(category__isnull=True).count(),
        "bulk_error": request.GET.get("bulk_error", ""),
        "assigned_count": request.GET.get("assigned", ""),
        "saved": request.GET.get("saved") == "1",
        "sync_count": request.GET.get("sync_count", ""),
        "sync_error": request.GET.get("sync_error") == "1",
    })


@require_http_methods(["GET", "POST"])
def admin_pricing(request):
    if not has_admin_access(request.user):
        return redirect("admin_dashboard")

    services = Service.objects.order_by("title")
    addons = AddOn.objects.order_by("name")
    data = request.POST if request.method == "POST" else None
    service_formset = ServicePricingFormSet(data, queryset=services, prefix="services")
    addon_formset = AddOnPricingFormSet(data, queryset=addons, prefix="addons")

    if request.method == "POST":
        valid = [service_formset.is_valid(), addon_formset.is_valid()]
        if all(valid):
            with transaction.atomic():
                service_formset.save()
                addon_formset.save()
            return redirect(f"{reverse('admin-pricing')}?saved=1")

    return render(request, "dashboard/admin_pricing.html", {
        "module": "pricing",
        "season_mode": active_season(
            PortfolioSettings.objects.filter(pk=1).values_list("season_mode", flat=True).first() or "auto"
        ),
        "service_formset": service_formset,
        "addon_formset": addon_formset,
        "saved": request.GET.get("saved") == "1",
    })


def client_account(request):
    client = None
    if request.user.is_authenticated:
        client = Client.objects.filter(user=request.user, role=Client.Role.CLIENT).first()
        if not client and has_admin_access(request.user):
            return redirect("admin_dashboard")
    return render(request, "accounts/client_access.html", {
        "client_account": client,
        "client_email_verified": _client_email_verified(client),
        "google_client_id": settings.GOOGLE_CLIENT_ID,
        "season_mode": active_season(
            PortfolioSettings.objects.filter(pk=1).values_list("season_mode", flat=True).first() or "auto"
        ),
    })


@login_required(login_url="client_account")
def client_profile(request):
    client = get_object_or_404(
        Client.objects.select_related("user"),
        user=request.user,
        role=Client.Role.CLIENT,
    )
    email_verified = _client_email_verified(client)
    name_parts = [part for part in client.name.split() if part]
    initials = "".join(part[0] for part in name_parts[:2]).upper() or "C"
    now = timezone.now()
    client_galleries = Gallery.objects.filter(
        Q(client_id=client.pk) | Q(appointment__client_id=client.pk)
    ).distinct()
    active_galleries = client_galleries.filter(status=Gallery.Status.ACTIVE).filter(
        Q(expires_at__isnull=True) | Q(expires_at__gt=now)
    )
    upcoming_statuses = [
        Appointment.Status.CONFIRMED,
        Appointment.Status.CONFIRMED_FEMININE,
    ]
    context = {
        "client_account": client,
        "client_profile": {
            "email_verified": email_verified,
            "login_provider": "Google" if client.google_sub else "Código por correo",
            "account_status": "Activa" if client.user.is_active else "Desactivada",
            "created_at": client.user.date_joined or client.created_at,
            "last_login": client.user.last_login,
            "initials": initials,
            "completed_sessions": Appointment.objects.filter(
                client=client, status=Appointment.Status.DELIVERED
            ).count(),
            "upcoming_sessions": Appointment.objects.filter(
                client=client,
                date__gte=timezone.localdate(),
                status__in=upcoming_statuses,
            ).count(),
            "albums": client_galleries.count(),
            "photos": GalleryImage.objects.filter(gallery__in=active_galleries).count(),
        },
        "client_email_verified": email_verified,
        "season_mode": active_season(
            PortfolioSettings.objects.filter(pk=1).values_list("season_mode", flat=True).first() or "auto"
        ),
    }
    return render(request, "accounts/client_profile.html", context)


@require_GET
@admin_required
def instagram_connect(request):
    redirect_uri = settings.INSTAGRAM_REDIRECT_URI
    redirect_parts = urlparse(redirect_uri)
    if not settings.INSTAGRAM_APP_ID or not settings.INSTAGRAM_CONFIG_ID or not settings.INSTAGRAM_APP_SECRET:
        return HttpResponse(
            "Configura INSTAGRAM_APP_ID, INSTAGRAM_APP_SECRET e INSTAGRAM_CONFIG_ID en el entorno.",
            status=503,
            content_type="text/plain",
        )
    if redirect_parts.scheme != "https" or not redirect_parts.netloc:
        return HttpResponse(
            "INSTAGRAM_REDIRECT_URI debe ser una URL HTTPS pública registrada en Meta.",
            status=503,
            content_type="text/plain",
        )

    state = secrets.token_urlsafe(32)
    request.session["instagram_oauth_state"] = {"value": state, "issued_at": time.time()}
    query = urlencode({
        "client_id": settings.INSTAGRAM_APP_ID,
        "config_id": settings.INSTAGRAM_CONFIG_ID,
        "redirect_uri": redirect_uri,
        "response_type": "code",
        "state": state,
        "prompt": "login",
    })
    return redirect(f"https://www.facebook.com/dialog/oauth?{query}")


@require_GET
def instagram_oauth_callback(request):
    expected = request.session.pop("instagram_oauth_state", None)
    state = request.GET.get("state", "")
    if (
        not isinstance(expected, dict)
        or not state
        or not compare_digest(str(expected.get("value", "")), state)
        or time.time() - float(expected.get("issued_at", 0)) > 600
    ):
        return HttpResponse("La autorización expiró o no coincide. Inicia la conexión de nuevo.", status=400, content_type="text/plain")
    if request.GET.get("error"):
        return HttpResponse("La autorización de Instagram fue cancelada.", status=400, content_type="text/plain")
    code = request.GET.get("code", "").strip()
    if not code:
        return HttpResponse("Meta no devolvió un código de autorización.", status=400, content_type="text/plain")

    try:
        token, expires_in, client_business_id = exchange_unified_login_code(code)
        instagram_account_id = resolve_instagram_account(token, settings.INSTAGRAM_ACCOUNT_ID)
        store_unified_login_token(token, expires_in, instagram_account_id, client_business_id)
    except (ImproperlyConfigured, InstagramSyncError) as error:
        return HttpResponse(str(error), status=400, content_type="text/plain")
    return redirect("admin_dashboard")


@require_GET
def health(request):
    return JsonResponse({
        "ok": True,
        "service": "Eusnolia Fotografía API",
        "timestamp": timezone.now().isoformat(),
    })


@require_GET
def readiness(request):
    try:
        with connection.cursor() as cursor:
            cursor.execute("SELECT 1")
            cursor.fetchone()
    except DatabaseError:
        logger.exception("La base de datos no está disponible")
        return JsonResponse({"ok": False}, status=503)
    return JsonResponse({"ok": True})


def _cron_authorized(request):
    expected_token = settings.CRON_SECRET_TOKEN
    authorization = request.headers.get("Authorization", "")
    bearer_token = authorization[7:].strip() if authorization.lower().startswith("bearer ") else ""
    supplied_token = bearer_token or request.GET.get("token", "") or request.POST.get("token", "")
    return bool(expected_token and supplied_token and compare_digest(supplied_token, expected_token))


@csrf_exempt
@require_http_methods(["POST"])
def dispatch_notifications_task(request):
    if not request.headers.get("Authorization", "").lower().startswith("bearer ") or not _cron_authorized(request):
        return JsonResponse({"ok": False, "error": "Forbidden"}, status=403)
    return JsonResponse({"ok": True, "notifications_processed": process_due_notifications()})


@require_GET
@admin_required
def bcv_status(request):
    catalog = BCVRate.objects.first()
    legacy = BCVExchangeRate.objects.first()
    return JsonResponse({
        "available": bool(catalog or legacy),
        "catalog": {"rate": str(catalog.rate), "value_date": catalog.value_date.isoformat(), "source": catalog.source,
                     "is_manual": catalog.is_manual} if catalog else None,
        "legacy": {"rate": str(legacy.rate), "value_date": legacy.value_date.isoformat(), "source": legacy.source}
                   if legacy else None,
        "automatic_sync": getattr(settings, "BCV_AUTO_SYNC", False),
    })


@csrf_exempt
@require_http_methods(["POST"])
def sync_bcv_task(request):
    if not request.headers.get("Authorization", "").lower().startswith("bearer ") or not _cron_authorized(request):
        return JsonResponse({"ok": False, "error": "Forbidden"}, status=403)
    try:
        rate = sync_bcv_rate()
    except BCVRateError:
        logger.exception("No se pudo actualizar la tasa BCV")
        return JsonResponse({"ok": False, "error": "No se pudo actualizar la tasa BCV."}, status=502)
    return JsonResponse({"ok": True, "rate": str(rate.rate), "value_date": rate.value_date.isoformat(),
                         "catalog_saved": BCVRate.objects.filter(value_date=rate.value_date).exists()})


@csrf_exempt
@require_http_methods(["GET", "POST"])
def sync_instagram_task(request):
    if not _cron_authorized(request):
        return JsonResponse({"ok": False, "error": "Forbidden"}, status=403)

    try:
        notifications_processed = process_due_notifications()
    except Exception:
        logger.exception("Error al procesar notificaciones vencidas durante el cron")
        notifications_processed = 0
    try:
        synced_count = sync_instagram_media()
    except Exception:
        logger.exception("Error al ejecutar la sincronización de Instagram por cron")
        return JsonResponse({"ok": False, "error": "No se pudo sincronizar Instagram."}, status=502)
    return JsonResponse({
        "ok": True,
        "synced": synced_count,
        "notifications_processed": notifications_processed,
    }, status=200)


@require_GET
def public_season(request):
    portfolio_settings = PortfolioSettings.objects.filter(pk=1).first()
    response = JsonResponse({
        "season": active_season(portfolio_settings.season_mode if portfolio_settings else "auto")
    })
    response.headers["Cache-Control"] = "no-store"
    return response


@require_GET
def whatsapp_link(request):
    message = quote(request.GET.get("text", "Hola desde Eusnolia Fotografía."))
    return JsonResponse({"url": f"https://wa.me/{settings.WA_PHONE}?text={message}"})