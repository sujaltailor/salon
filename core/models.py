from django.conf import settings
from django.core.validators import FileExtensionValidator
from django.db import models

from accounts.validators import validate_profile_image


class Notification(models.Model):
    class Type(models.TextChoices):
        GENERAL = "GENERAL", "General"
        APPOINTMENT = "APPOINTMENT", "Appointment"
        PAYMENT = "PAYMENT", "Payment"
        OFFER = "OFFER", "Offer"

    recipient = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="notifications",
    )
    title = models.CharField(max_length=200)
    message = models.TextField()
    notification_type = models.CharField(
        max_length=12,
        choices=Type.choices,
        default=Type.GENERAL,
    )
    appointment = models.ForeignKey(
        "appointments.Appointment",
        on_delete=models.SET_NULL,
        related_name="notifications",
        null=True,
        blank=True,
    )
    is_read = models.BooleanField(default=False)
    deduplication_key = models.CharField(max_length=160, unique=True, null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]
        indexes = [
            models.Index(fields=["recipient", "is_read", "created_at"]),
        ]

    def __str__(self):
        return f"{self.title} - {self.recipient}"


class ContactEnquiry(models.Model):
    class Status(models.TextChoices):
        NEW = "NEW", "New"
        IN_PROGRESS = "IN_PROGRESS", "In progress"
        RESOLVED = "RESOLVED", "Resolved"
        CLOSED = "CLOSED", "Closed"

    customer_name = models.CharField(max_length=150)
    email = models.EmailField()
    phone = models.CharField(max_length=20)
    message = models.TextField()
    status = models.CharField(max_length=12, choices=Status.choices, default=Status.NEW)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]
        indexes = [models.Index(fields=["status", "created_at"])]
        verbose_name_plural = "contact enquiries"

    def __str__(self):
        return f"{self.customer_name} - {self.get_status_display()}"


class SalonSettings(models.Model):
    salon_name = models.CharField(max_length=150)
    contact_email = models.EmailField(blank=True)
    contact_phone = models.CharField(max_length=20, blank=True)
    address = models.TextField(blank=True)
    business_hours = models.JSONField(default=dict, blank=True)
    payment_qr_image = models.ImageField(
        upload_to="salon/payment/",
        blank=True,
        validators=[
            FileExtensionValidator(allowed_extensions=["jpg", "jpeg", "png", "webp"]),
            validate_profile_image,
        ],
    )
    social_links = models.JSONField(default=dict, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["salon_name"]
        verbose_name = "salon settings"
        verbose_name_plural = "salon settings"

    def __str__(self):
        return self.salon_name
