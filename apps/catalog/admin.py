from django.contrib import admin

from .models import AddOn, InstagramMedia, Service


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