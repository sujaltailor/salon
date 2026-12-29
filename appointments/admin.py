from django.contrib import admin

from .models import Appointment, AppointmentService, Payment, Refund


class AppointmentServiceInline(admin.TabularInline):
    model = AppointmentService
    extra = 0
    readonly_fields = (
        "appointment",
        "service",
        "service_name_snapshot",
        "staff_name_snapshot",
        "assigned_staff",
        "price_snapshot",
        "duration_minutes_snapshot",
        "scheduled_start",
        "scheduled_end",
        "status",
        "position",
    )
    can_delete = False

    def has_add_permission(self, request, obj=None):
        return False


@admin.register(Appointment)
class AppointmentAdmin(admin.ModelAdmin):
    list_display = ("booking_id", "customer", "appointment_date", "status", "total_amount")
    list_filter = ("status", "appointment_date")
    search_fields = ("booking_id", "customer__username", "customer__email")
    readonly_fields = tuple(field.name for field in Appointment._meta.fields)
    inlines = (AppointmentServiceInline,)

    def has_add_permission(self, request):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(Payment)
class PaymentAdmin(admin.ModelAdmin):
    list_display = ("appointment", "amount", "method", "status", "verified_by", "created_at")
    list_filter = ("method", "status")
    search_fields = ("appointment__booking_id", "upi_transaction_reference")
    readonly_fields = tuple(field.name for field in Payment._meta.fields)

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return request.method in {"GET", "HEAD"} and super().has_change_permission(request, obj)

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(Refund)
class RefundAdmin(admin.ModelAdmin):
    list_display = ("payment", "amount", "status", "processed_at", "created_at")
    list_filter = ("status",)
    search_fields = ("payment__appointment__booking_id", "transaction_reference")
    readonly_fields = ("created_at", "updated_at")
