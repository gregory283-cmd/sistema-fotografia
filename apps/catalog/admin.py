from django.contrib import admin, messages
from django.http import HttpResponseRedirect
from django.urls import path, reverse
from django.views.decorators.http import require_POST

from .models import AddOn, BCVRate, InstagramMedia, Service


@admin.register(BCVRate)
class BCVRateAdmin(admin.ModelAdmin):
    list_display = ["rate", "date", "value_date", "updated_at", "is_manual", "source"]
    readonly_fields = ["date", "updated_at"]
    change_list_template = "admin/catalog/bcvrate/change_list.html"

    def get_urls(self):
        return [path("sync/", self.admin_site.admin_view(require_POST(self.sync_now)), name="catalog_bcvrate_sync")] + super().get_urls()

    def sync_now(self, request):
        if not self.has_change_permission(request):
            from django.core.exceptions import PermissionDenied
            raise PermissionDenied
        from .services import fetch_bcv_rate
        try:
            record = fetch_bcv_rate()
            self.message_user(request, f"Tasa disponible: {record.rate} VES/USD. Fuente: {record.source}")
        except ValueError as error:
            self.message_user(request, str(error), level=messages.ERROR)
        return HttpResponseRedirect(reverse("admin:catalog_bcvrate_changelist"))


@admin.register(Service)
class ServiceAdmin(admin.ModelAdmin):
    list_display = ["id", "title", "base_price", "base_hours", "hourly_rate", "active"]
    list_filter = ["active"]


@admin.register(AddOn)
class AddOnAdmin(admin.ModelAdmin):
    list_display = ["id", "name", "price", "active"]
    list_filter = ["active"]


@admin.register(InstagramMedia)
class InstagramMediaAdmin(admin.ModelAdmin):
    list_display = ["published_at", "instagram_id", "media_type", "is_visible", "synced_at"]
    list_filter = ["is_visible", "media_type"]
    list_editable = ["is_visible"]
    search_fields = ["instagram_id", "caption"]
    readonly_fields = ["instagram_id", "media_type", "caption", "image_url", "permalink", "published_at", "synced_at"]