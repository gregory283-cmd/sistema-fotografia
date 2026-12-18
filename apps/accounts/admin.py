from django.contrib import admin

from .models import Client, StaffAccount


@admin.register(Client)
class ClientAdmin(admin.ModelAdmin):
    list_display = ["name", "email", "phone", "role", "created_at"]
    list_filter = ["role"]
    search_fields = ["name", "email", "phone"]


@admin.register(StaffAccount)
class StaffAccountAdmin(admin.ModelAdmin):
    list_display = ["user", "role", "created_at"]
    list_filter = ["role"]
    search_fields = ["user__username", "user__email"]