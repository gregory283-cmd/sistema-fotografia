import secrets
import re
from datetime import timedelta
import mimetypes

from django.conf import settings
from django.contrib.auth.hashers import check_password, make_password
from django.core.exceptions import SuspiciousFileOperation, ValidationError
from django.core.validators import validate_email
from django.db import transaction
from django.db.models import Max, Q, F
from django.http import FileResponse, Http404, JsonResponse
from django.utils.http import content_disposition_header
from django.utils import timezone
from django.urls import reverse
from django.views.decorators.csrf import csrf_exempt, csrf_protect
from django.views.decorators.http import require_GET, require_http_methods, require_POST
from PIL import Image, UnidentifiedImageError

from apps.accounts.auth import admin_required, has_admin_access
from apps.accounts.models import Client
from apps.bookings.models import Appointment
from apps.bookings.notifications import enqueue_notification, schedule_gallery_expiration
from apps.accounts.security import enforce_rate_limit
from apps.core.http import api_error, json_payload

from .models import Gallery, GalleryImage
from .services import record_gallery_event


def _validate_gallery_upload(upload):
    if upload.size <= 0 or upload.size > settings.GALLERY_MAX_UPLOAD_BYTES:
        return False
    extension = upload.name.rsplit(".", 1)[-1].lower() if "." in upload.name else ""
    if extension not in {"jpg", "jpeg", "png", "webp"}:
        return False
    try:
        with Image.open(upload) as image:
            if image.format not in {"JPEG", "PNG", "WEBP"}:
                return False
            if image.width * image.height > settings.GALLERY_MAX_IMAGE_PIXELS:
                return False
            image.verify()
    except (OSError, ValueError, UnidentifiedImageError, Image.DecompressionBombError):
        return False
    finally:
        upload.seek(0)
    return True


def _gallery_image_payload(gallery, image):
    photo_url = reverse("gallery-photo", kwargs={"gallery_id": gallery.id, "image_id": image.id})
    return {
        "id": str(image.id),
        "sortOrder": image.sort_order,
        "thumbnailUrl": f"{photo_url}?variant=thumbnail",
        "url": photo_url,
        "downloadUrl": f"{photo_url}?download=1",
    }


def _validated_uploads(request):
    uploads = request.FILES.getlist("images")
    if not uploads or len(uploads) > 100:
        return None, api_error("Selecciona entre 1 y 100 imágenes.", 400)
    if sum(upload.size for upload in uploads) > settings.GALLERY_MAX_UPLOAD_BATCH_BYTES:
        return None, api_error("El total de imágenes supera el límite por carga.", 413)
    if any(not _validate_gallery_upload(upload) for upload in uploads):
        return None, api_error("Cada imagen debe ser JPG, PNG o WEBP válida, menor al límite permitido.", 400)
    return uploads, None


def _admin_gallery_payload(gallery):
    appointment = gallery.appointment
    client = gallery.client or (appointment.client if appointment else None)
    return {
        "id": str(gallery.id),
        "title": gallery.title or (appointment.service.title if appointment else "Álbum privado"),
        "client": {
            "name": client.name if client else gallery.client_name,
            "email": client.email if client else "",
            "phone": client.phone if client else "",
        },
        "appointment": {
            "id": str(appointment.id),
            "date": appointment.date.isoformat(),
            "service": appointment.service.title,
        } if appointment else None,
        "status": gallery.status,
        "expiresAt": gallery.expires_at.isoformat() if gallery.expires_at else None,
        "createdAt": gallery.created_at.isoformat(),
        "images": [_gallery_image_payload(gallery, image) for image in gallery.images.all()],
    }


def _record_gallery_image_change(gallery, actor, action, image_count):
    if gallery.appointment_id:
        record_gallery_event(
            gallery.appointment,
            gallery,
            action,
            actor=actor,
            details={"imageCount": image_count, "permanent": True},
        )


def _store_gallery(client, uploads, title, appointment=None):
    pin = f"{secrets.randbelow(9000) + 1000}"
    gallery = Gallery.objects.create(
        appointment=appointment,
        client=client,
        access_pin=make_password(pin),
        client_name=client.name,
        title=title[:120],
        expires_at=None,
    )
    images = [
        GalleryImage.objects.create(gallery=gallery, storage_key=upload, sort_order=sort_order)
        for sort_order, upload in enumerate(uploads)
    ]
    return gallery, images, pin


@require_POST
@csrf_protect
@admin_required
@transaction.atomic
def create_gallery(request):
    payload = json_payload(request) or {}
    appointment = Appointment.objects.filter(pk=payload.get("appointmentId")).first()
    if not appointment:
        return api_error("Debes indicar una reserva existente.", 400)
    pin = f"{secrets.randbelow(9000) + 1000}"
    gallery = Gallery.objects.create(
        appointment=appointment,
        client=appointment.client,
        access_pin=make_password(pin),
        client_name=str(payload.get("clientName") or appointment.client.name)[:120],
        title=appointment.service.title,
        expires_at=None,
    )
    keys = payload.get("imageKeys", [])
    if not isinstance(keys, list) or any(not isinstance(key, str) or len(key) > 500 for key in keys):
        gallery.delete()
        return api_error("La lista de imágenes no es válida.", 400)
    for sort_order, key in enumerate(dict.fromkeys(keys)):
        GalleryImage.objects.create(gallery=gallery, storage_key=key, sort_order=sort_order)
    record_gallery_event(
        appointment,
        gallery,
        "Galería publicada desde el panel.",
        actor=request.user,
        details={"imageCount": gallery.images.count(), "permanent": True},
    )
    if gallery.images.exists():
        enqueue_notification(
            appointment,
            "gallery_ready",
            f"gallery-ready:{gallery.pk}",
            extra={
                "galleryId": str(gallery.pk),
                "galleryExpiresAt": None,
                "galleryUrl": f"{settings.PUBLIC_SITE_URL}{reverse('client_account')}" if settings.PUBLIC_SITE_URL else "",
            },
        )
    return JsonResponse({"gallery": {
        "id": str(gallery.id),
        "pin": pin,
        "expiresAt": None,
        "status": gallery.status,
    }}, status=201)


@require_POST
@csrf_protect
@admin_required
@transaction.atomic
def create_gallery_with_uploads(request, appointment_id):
    appointment = Appointment.objects.select_related("client__user", "service").filter(pk=appointment_id).first()
    if not appointment:
        return api_error("La cita no existe.", 404)
    uploads, error = _validated_uploads(request)
    if error:
        return error

    recipient_email = str(request.POST.get("recipientEmail", appointment.client.email)).strip().lower()
    recipient_phone = str(request.POST.get("recipientPhone", appointment.client.phone)).strip()
    try:
        validate_email(recipient_email)
    except ValidationError:
        return api_error("Ingresa un correo válido para el cliente.", 400)
    if len(recipient_email) > 254 or (recipient_phone and not re.fullmatch(r"\+?[0-9][0-9 ()-]{5,18}", recipient_phone)):
        return api_error("Ingresa un teléfono válido con código de país.", 400)
    if Client.objects.filter(email=recipient_email).exclude(pk=appointment.client_id).exists():
        return api_error("Ese correo ya está asociado a otro cliente.", 409)

    client = appointment.client
    client_fields = []
    if client.email != recipient_email:
        client.email = recipient_email
        client_fields.append("email")
        if client.user_id:
            client.user.email = recipient_email
            client.user.save(update_fields=["email"])
    if recipient_phone and client.phone != recipient_phone:
        client.phone = recipient_phone
        client_fields.append("phone")
    if client_fields:
        client.save(update_fields=client_fields)

    title = str(request.POST.get("albumTitle") or appointment.service.title).strip()
    if not title or len(title) > 120:
        return api_error("Ingresa un nombre de álbum de hasta 120 caracteres.", 400)
    gallery, images, pin = _store_gallery(appointment.client, uploads, title, appointment)

    record_gallery_event(
        appointment,
        gallery,
        "Galería publicada desde el panel.",
        actor=request.user,
        details={"imageCount": len(images), "permanent": True},
    )
    deliveries = enqueue_notification(
        appointment,
        "gallery_ready",
        f"gallery-ready:{gallery.pk}",
        extra={
            "galleryId": str(gallery.pk),
            "galleryExpiresAt": None,
            "galleryUrl": f"{settings.PUBLIC_SITE_URL}{reverse('client_account')}" if settings.PUBLIC_SITE_URL else "",
        },
    )
    return JsonResponse({"gallery": {
        "id": str(gallery.id),
        "pin": pin,
        "expiresAt": None,
        "status": gallery.status,
        "notificationChannels": [delivery.channel for delivery in deliveries],
        "images": [_gallery_image_payload(gallery, image) for image in images],
    }}, status=201)


@require_POST
@csrf_protect
@admin_required
@transaction.atomic
def create_manual_gallery(request):
    name = str(request.POST.get("recipientName", "")).strip()
    email = str(request.POST.get("recipientEmail", "")).strip().lower()
    phone = str(request.POST.get("recipientPhone", "")).strip()
    title = str(request.POST.get("albumTitle", "")).strip()
    if not 2 <= len(name) <= 120:
        return api_error("Ingresa el nombre del cliente (2 a 120 caracteres).", 400)
    if not 1 <= len(title) <= 120:
        return api_error("Ingresa un nombre de álbum de hasta 120 caracteres.", 400)
    try:
        validate_email(email)
    except ValidationError:
        return api_error("Ingresa un correo válido para el cliente.", 400)
    if not re.fullmatch(r"\+?[0-9][0-9 ()-]{5,18}", phone):
        return api_error("Ingresa un teléfono válido con código de país.", 400)
    uploads, error = _validated_uploads(request)
    if error:
        return error

    client = Client.objects.select_for_update().filter(email=email).first()
    if client and client.role != Client.Role.CLIENT:
        return api_error("Ese correo pertenece a una cuenta que no es de cliente.", 409)
    if not client:
        client = Client.objects.create(name=name, email=email, phone=phone)
    else:
        client.name = name
        client.phone = phone
        client.save(update_fields=["name", "phone"])

    gallery, images, _pin = _store_gallery(client, uploads, title)
    return JsonResponse({"gallery": {
        "id": str(gallery.id),
        "expiresAt": None,
        "status": gallery.status,
        "notificationChannels": [],
        "images": [_gallery_image_payload(gallery, image) for image in images],
    }}, status=201)


@require_GET
@admin_required
def admin_galleries(request):
    galleries = Gallery.objects.select_related(
        "client", "appointment__client", "appointment__service"
    ).prefetch_related("images").filter(
        Q(appointment__isnull=True) | Q(appointment__is_demo=False)
    )
    query = request.GET.get("search", "").strip()
    if query:
        galleries = galleries.filter(
            Q(title__icontains=query)
            | Q(client_name__icontains=query)
            | Q(client__name__icontains=query)
            | Q(client__email__icontains=query)
            | Q(appointment__service__title__icontains=query)
        )
    return JsonResponse({"items": [_admin_gallery_payload(gallery) for gallery in galleries]})


@require_POST
@csrf_protect
@admin_required
@transaction.atomic
def add_gallery_images(request, gallery_id):
    gallery = Gallery.objects.select_for_update().filter(pk=gallery_id).first()
    if not gallery:
        return api_error("El álbum no existe.", 404)
    if gallery.status != Gallery.Status.ACTIVE:
        return api_error("No se pueden editar las fotos de un álbum inactivo.", 409)
    uploads, error = _validated_uploads(request)
    if error:
        return error
    if gallery.images.count() + len(uploads) > 100:
        return api_error("Un álbum puede contener como máximo 100 imágenes.", 413)
    last_order = gallery.images.aggregate(last_order=Max("sort_order"))["last_order"]
    next_order = (last_order if last_order is not None else -1) + 1
    images = [
        GalleryImage.objects.create(gallery=gallery, storage_key=upload, sort_order=next_order + index)
        for index, upload in enumerate(uploads)
    ]
    _record_gallery_image_change(
        gallery, request.user, "Fotografías agregadas a un álbum desde el panel.", gallery.images.count()
    )
    if gallery.appointment_id:
        enqueue_notification(
            gallery.appointment,
            "gallery_ready",
            f"gallery-ready:{gallery.pk}:images:{images[0].pk}",
            extra={
                "galleryId": str(gallery.pk),
                "galleryExpiresAt": gallery.expires_at.isoformat() if gallery.expires_at else None,
                "galleryUrl": f"{settings.PUBLIC_SITE_URL}{reverse('client_account')}" if settings.PUBLIC_SITE_URL else "",
            },
        )
    return JsonResponse({"images": [_gallery_image_payload(gallery, image) for image in images]}, status=201)


@require_POST
@csrf_protect
@admin_required
@transaction.atomic
def replace_gallery_image(request, gallery_id, image_id):
    gallery = Gallery.objects.select_for_update().filter(pk=gallery_id, status=Gallery.Status.ACTIVE).first()
    if not gallery:
        return api_error("El álbum no existe o está inactivo.", 404)
    image = GalleryImage.objects.select_for_update().filter(gallery=gallery, pk=image_id).first()
    upload = request.FILES.get("image")
    if not image or not upload:
        return api_error("Selecciona la foto que quieres reemplazar y una imagen nueva.", 400)
    if not _validate_gallery_upload(upload):
        return api_error("La imagen debe ser JPG, PNG o WEBP válida y menor al límite permitido.", 400)

    old_storage = image.storage_key.storage
    old_key = image.storage_key.name
    old_thumbnail_key = image.thumbnail_key.name if image.thumbnail_key else ""
    image.storage_key.save(upload.name, upload, save=False)
    image.thumbnail_key = ""
    image.save()
    if old_key and old_key != image.storage_key.name:
        transaction.on_commit(lambda: old_storage.delete(old_key))
    if old_thumbnail_key:
        thumbnail_storage = image.thumbnail_key.storage
        transaction.on_commit(lambda: thumbnail_storage.delete(old_thumbnail_key))
    _record_gallery_image_change(
        gallery, request.user, "Fotografía reemplazada en un álbum desde el panel.", gallery.images.count()
    )
    image.refresh_from_db()
    return JsonResponse({"image": _gallery_image_payload(gallery, image)})


@require_http_methods(["DELETE"])
@csrf_protect
@admin_required
@transaction.atomic
def delete_gallery_image(request, gallery_id, image_id):
    gallery = Gallery.objects.select_for_update().filter(pk=gallery_id, status=Gallery.Status.ACTIVE).first()
    if not gallery:
        return api_error("El álbum no existe o está inactivo.", 404)
    image = GalleryImage.objects.select_for_update().filter(gallery=gallery, pk=image_id).first()
    if not image:
        return api_error("La fotografía no existe en este álbum.", 404)
    stored_files = [
        (field.storage, field.name)
        for field in (image.storage_key, image.thumbnail_key)
        if field
    ]
    image.delete()
    for sort_order, remaining in enumerate(gallery.images.order_by("sort_order", "id")):
        if remaining.sort_order != sort_order:
            GalleryImage.objects.filter(pk=remaining.pk).update(sort_order=sort_order)
    _record_gallery_image_change(
        gallery, request.user, "Fotografía eliminada de un álbum desde el panel.", gallery.images.count()
    )
    transaction.on_commit(lambda: [storage.delete(name) for storage, name in stored_files])
    return JsonResponse({"success": True, "imageCount": gallery.images.count()})


@require_http_methods(["DELETE"])
@csrf_protect
@admin_required
@transaction.atomic
def delete_gallery(request, gallery_id):
    gallery = Gallery.objects.select_for_update().filter(pk=gallery_id).first()
    if not gallery:
        return api_error("El álbum no existe o ya fue eliminado.", 404)

    image_count = gallery.images.count()
    stored_files = [
        (field.storage, field.name)
        for image in gallery.images.all()
        for field in (image.storage_key, image.thumbnail_key)
        if field
    ]
    if gallery.appointment_id:
        record_gallery_event(
            gallery.appointment,
            gallery,
            "Álbum completo eliminado desde el panel.",
            actor=request.user,
            details={"imageCount": image_count},
        )
    gallery.delete()
    transaction.on_commit(lambda: [storage.delete(name) for storage, name in stored_files])
    return JsonResponse({"success": True})


@csrf_exempt
@require_POST
def gallery_access(request):
    payload = json_payload(request) or {}
    gallery_id = str(payload.get("galleryId", "missing"))[:64]
    blocked = enforce_rate_limit(request, "gallery-pin-ip", "all", settings.GALLERY_PIN_MAX_PER_IP)
    if blocked:
        return blocked
    blocked = enforce_rate_limit(
        request,
        "gallery-pin-gallery",
        gallery_id,
        settings.GALLERY_PIN_MAX_PER_GALLERY,
    )
    if blocked:
        return blocked
    gallery = Gallery.objects.filter(pk=payload.get("galleryId")).prefetch_related("images").first()
    if not gallery or not check_password(str(payload.get("pin", "")), gallery.access_pin):
        return api_error("PIN de acceso inválido.", 403)
    if gallery.status != Gallery.Status.ACTIVE or (gallery.expires_at and gallery.expires_at < timezone.now()):
        return api_error("La galería ha expirado.", 410)
    access_until = min(gallery.expires_at, timezone.now() + timedelta(hours=1)) if gallery.expires_at else timezone.now() + timedelta(hours=1)
    request.session[f"gallery-access-{gallery.id}"] = access_until.timestamp()
    photos = [{
        "id": str(image.id),
        "url": reverse("gallery-photo", kwargs={"gallery_id": gallery.id, "image_id": image.id}),
    } for image in gallery.images.all()]
    return JsonResponse({"clientName": gallery.client_name, "expiresAt": gallery.expires_at.isoformat() if gallery.expires_at else None, "photos": photos})


@require_GET
def gallery_photo(request, gallery_id, image_id):
    gallery = Gallery.objects.select_related("client__user", "appointment__client").filter(
        pk=gallery_id,
        status=Gallery.Status.ACTIVE,
    ).first()
    if not gallery or (gallery.expires_at and gallery.expires_at <= timezone.now()):
        raise Http404
    image = gallery.images.filter(pk=image_id).first()
    if not image:
        raise Http404

    client_owns_gallery = (
        request.user.is_authenticated
        and request.user.is_active
        and (
            gallery.client_id and gallery.client.user_id == request.user.id
            or gallery.appointment_id and gallery.appointment.client.user_id == request.user.id
        )
    )
    staff_access = has_admin_access(request.user)
    pin_access_expires = request.session.get(f"gallery-access-{gallery.id}", 0)
    if not client_owns_gallery and not staff_access and pin_access_expires <= timezone.now().timestamp():
        raise Http404

    variant = request.GET.get("variant", "original")
    if variant not in {"original", "thumbnail"}:
        raise Http404
    if variant == "thumbnail" and not image.thumbnail_key:
        image._create_thumbnail()
        image.refresh_from_db(fields=["thumbnail_key"])
    image_file = image.thumbnail_key if variant == "thumbnail" and image.thumbnail_key else image.storage_key
    extension = image_file.name.rsplit(".", 1)[-1].lower() if "." in image_file.name else ""
    if extension not in {"jpg", "jpeg", "png", "webp"}:
        return api_error("Formato de imagen no permitido.", 415)
    try:
        photo = image_file.open("rb")
    except (OSError, ValueError, SuspiciousFileOperation):
        raise Http404 from None

    content_type = mimetypes.guess_type(image_file.name)[0] or "application/octet-stream"
    response = FileResponse(photo, content_type=content_type)
    response["Cache-Control"] = "private, no-store"
    response["X-Content-Type-Options"] = "nosniff"
    response["Content-Disposition"] = content_disposition_header(
        request.GET.get("download") == "1",
        image.storage_key.name.rsplit("/", 1)[-1],
    )
    return response