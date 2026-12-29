from django.contrib import admin

from .models import StaffAvailability, StaffProfile, StaffSpecialty


class StaffSpecialtyInline(admin.TabularInline):
    model = StaffSpecialty
    extra = 0


class StaffAvailabilityInline(admin.TabularInline):
    model = StaffAvailability
    extra = 0


@admin.register(StaffProfile)
class StaffProfileAdmin(admin.ModelAdmin):
    list_display = ("full_name", "user", "is_active", "is_on_leave", "date_joined")
    list_filter = ("is_active", "is_on_leave")
    search_fields = ("full_name", "user__username", "user__email")
    inlines = (StaffSpecialtyInline, StaffAvailabilityInline)


@admin.register(StaffSpecialty)
class StaffSpecialtyAdmin(admin.ModelAdmin):
    list_display = ("staff", "specialty", "created_at")
    list_filter = ("specialty",)
    search_fields = ("staff__full_name", "specialty__name")


@admin.register(StaffAvailability)
class StaffAvailabilityAdmin(admin.ModelAdmin):
    list_display = ("staff", "weekday", "start_time", "end_time", "is_active")
    list_filter = ("weekday", "is_active")
    search_fields = ("staff__full_name", "staff__user__username")
