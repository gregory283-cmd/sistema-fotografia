from django.contrib import admin
from django.utils.html import format_html
from django.urls import reverse

from .models import Gallery, GalleryImage
from .services import delete_gallery_files, record_gallery_event


class GalleryImageInline(admin.TabularInline):
    model = GalleryImage
    extra = 0
    fields = ["sort_order", "storage_key", "thumbnail_preview"]
    readonly_fields = ["thumbnail_preview"]

    @admin.display(description="Miniatura")
    def thumbnail_preview(self, image):
        if image.pk and image.storage_key and not image.thumbnail_key:
            image._create_thumbnail()
            image.refresh_from_db(fields=["thumbnail_key"])
        if not image.pk or not image.thumbnail_key:
            return "Aparecerá después de guardar"
        url = f"{reverse('gallery-photo', kwargs={'gallery_id': image.gallery_id, 'image_id': image.pk})}?variant=thumbnail"
        return format_html('<img src="{}" width="96" height="72" style="object-fit:cover" alt="Miniatura privada">', url)


@admin.register(Gallery)
class GalleryAdmin(admin.ModelAdmin):
    list_display = ["id", "client_name", "appointment", "status", "expires_at"]
    list_filter = ["status"]
    search_fields = ["client_name", "appointment__client__name", "appointment__client__email"]
    readonly_fields = ["created_at", "expires_at"]
    inlines = [GalleryImageInline]

    def save_model(self, request, obj, form, change):
        previous = None
        if change:
            previous = Gallery.objects.filter(pk=obj.pk).values("expires_at", "status").first()
        super().save_model(request, obj, form, change)
        if obj.appointment_id and previous and previous["status"] != obj.status:
            record_gallery_event(
                obj.appointment,
                obj,
                "Vigencia o estado de galería actualizado desde Django Admin.",
                actor=request.user,
                details={
                    "previousStatus": previous["status"],
                    "status": obj.status,
                },
            )

    def save_related(self, request, form, formsets, change):
        related_changed = any(formset.has_changed() for formset in formsets)
        super().save_related(request, form, formsets, change)
        if change and related_changed and form.instance.appointment_id:
            record_gallery_event(
                form.instance.appointment,
                form.instance,
                "Imágenes u orden de galería actualizados desde Django Admin.",
                actor=request.user,
                details={"imageCount": form.instance.images.count()},
            )

    def delete_model(self, request, obj):
        if obj.appointment_id:
            record_gallery_event(
                obj.appointment,
                obj,
                "Galería eliminada desde Django Admin.",
                actor=request.user,
                details={"imageCount": obj.images.count()},
            )
        delete_gallery_files(obj)
        super().delete_model(request, obj)

    def delete_queryset(self, request, queryset):
        for gallery in queryset.select_related("appointment"):
            if gallery.appointment_id:
                record_gallery_event(
                    gallery.appointment,
                    gallery,
                    "Galería eliminada desde Django Admin.",
                    actor=request.user,
                    details={"imageCount": gallery.images.count()},
                )
            delete_gallery_files(gallery)
        super().delete_queryset(request, queryset)