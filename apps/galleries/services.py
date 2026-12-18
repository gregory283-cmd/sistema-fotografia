from apps.bookings.models import AppointmentAuditLog


def record_gallery_event(appointment, gallery, summary, actor=None, details=None):
    return AppointmentAuditLog.objects.create(
        appointment=appointment,
        actor=actor,
        action="gallery",
        summary=summary[:240],
        details={
            "galleryId": str(gallery.pk),
            **(details or {}),
        },
    )


def delete_gallery_files(gallery):
    for image in gallery.images.all():
        for field in (image.storage_key, image.thumbnail_key):
            if field:
                field.storage.delete(field.name)