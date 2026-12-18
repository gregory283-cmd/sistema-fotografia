from django.contrib import admin

from .models import Appointment, NotificationDelivery, Payment, SlotLock, StaffAssignment


class PaymentInline(admin.TabularInline):
    model = Payment
    extra = 0
    readonly_fields = ["created_at"]


@admin.register(Appointment)
class AppointmentAdmin(admin.ModelAdmin):
    list_display = ["date", "time_slot", "client", "service", "status", "total_amount"]
    list_filter = ["status", "location", "date"]
    search_fields = ["client__name", "client__email", "service__title"]
    date_hierarchy = "date"
    inlines = [PaymentInline]


@admin.register(SlotLock)
class SlotLockAdmin(admin.ModelAdmin):
    list_display = ["date", "time_slot", "appointment", "expires_at"]
    readonly_fields = ["date", "time_slot", "appointment", "expires_at"]


@admin.register(StaffAssignment)
class StaffAssignmentAdmin(admin.ModelAdmin):
    list_display = ["appointment", "photographer", "assistant", "editor"]


@admin.register(NotificationDelivery)
class NotificationDeliveryAdmin(admin.ModelAdmin):
    list_display = ["created_at", "event_type", "channel", "recipient", "status", "attempt_count", "sent_at"]
    list_filter = ["status", "channel", "event_type"]
    search_fields = ["recipient", "idempotency_key"]
    readonly_fields = [field.name for field in NotificationDelivery._meta.fields]

    def has_add_permission(self, request):
        return False

    def has_delete_permission(self, request, obj=None):
        return False