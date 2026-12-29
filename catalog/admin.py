from django.contrib import admin

from .models import ComboPackage, Offer, Service, Specialty


@admin.register(Service)
class ServiceAdmin(admin.ModelAdmin):
    list_display = ("name", "category", "duration_minutes", "price", "is_active")
    list_filter = ("category", "is_active", "specialties")
    search_fields = ("name", "description")


@admin.register(Specialty)
class SpecialtyAdmin(admin.ModelAdmin):
    list_display = ("name", "is_active")
    list_filter = ("is_active",)
    search_fields = ("name",)


@admin.register(Offer)
class OfferAdmin(admin.ModelAdmin):
    list_display = ("name", "discount_type", "discount_value", "start_date", "end_date", "is_active")
    list_filter = ("discount_type", "is_active")
    search_fields = ("name",)


@admin.register(ComboPackage)
class ComboPackageAdmin(admin.ModelAdmin):
    list_display = ("name", "combo_price", "is_active", "valid_from", "valid_until")
    list_filter = ("is_active",)
    search_fields = ("name", "description")
    filter_horizontal = ("services",)
