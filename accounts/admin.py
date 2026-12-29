from django.contrib import admin
from django.contrib.auth.admin import UserAdmin

from .models import User


@admin.register(User)
class SalonUserAdmin(UserAdmin):
    fieldsets = UserAdmin.fieldsets + (
        (
            "Salon account",
            {
                "fields": (
                    "role",
                    "mobile_number",
                    "is_email_verified",
                    "created_at",
                    "updated_at",
                )
            },
        ),
    )
    add_fieldsets = UserAdmin.add_fieldsets + (
        ("Salon account", {"fields": ("email", "role", "mobile_number")}),
    )
    readonly_fields = ("created_at", "updated_at")
    list_display = (
        "username",
        "email",
        "role",
        "is_email_verified",
        "is_active",
        "is_staff",
    )
    list_filter = ("role", "is_email_verified", "is_active", "is_staff")
