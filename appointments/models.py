import uuid
from decimal import Decimal

from django.conf import settings
from django.core.validators import FileExtensionValidator
from django.db import models
from django.db.models import F, Q

from accounts.validators import validate_profile_image


class Appointment(models.Model):
    class Status(models.TextChoices):
        PENDING = "PENDING", "Pending"
        CONFIRMED = "CONFIRMED", "Confirmed"
        REJECTED = "REJECTED", "Rejected"
        IN_PROGRESS = "IN_PROGRESS", "In progress"
        COMPLETED = "COMPLETED", "Completed"
        CANCELLED = "CANCELLED", "Cancelled"

    booking_id = models.UUIDField(default=uuid.uuid4, unique=True, editable=False)
    customer = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="appointments",
    )
    appointment_date = models.DateField()
    status = models.CharField(
        max_length=12,
        choices=Status.choices,
        default=Status.PENDING,
    )
    total_amount = models.DecimalField(
        max_digits=10,
        decimal_places=2,
        default=Decimal("0.00"),
    )
    total_duration_minutes = models.PositiveSmallIntegerField(null=True, blank=True)
    cancellation_reason = models.TextField(blank=True)
    rejection_reason = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-appointment_date", "-created_at"]
        indexes = [
            models.Index(fields=["appointment_date", "status"]),
            models.Index(fields=["customer", "appointment_date"]),
        ]
        constraints = [
            models.CheckConstraint(
                condition=Q(total_amount__gte=0),
                name="appointment_total_nonnegative",
            ),
        ]

    def __str__(self):
        return f"{self.booking_id} - {self.appointment_date}"


class AppointmentService(models.Model):
    class Status(models.TextChoices):
        PENDING = "PENDING", "Pending"
        CONFIRMED = "CONFIRMED", "Confirmed"
        IN_PROGRESS = "IN_PROGRESS", "In progress"
        COMPLETED = "COMPLETED", "Completed"
        CANCELLED = "CANCELLED", "Cancelled"

    appointment = models.ForeignKey(
        Appointment,
        on_delete=models.PROTECT,
        related_name="appointment_services",
    )
    service = models.ForeignKey(
        "catalog.Service",
        on_delete=models.PROTECT,
        related_name="appointment_services",
    )
    service_name_snapshot = models.CharField(max_length=150)
    assigned_staff = models.ForeignKey(
        "team.StaffProfile",
        on_delete=models.SET_NULL,
        related_name="appointment_services",
        null=True,
        blank=True,
    )
    staff_name_snapshot = models.CharField(max_length=150, blank=True)
    price_snapshot = models.DecimalField(max_digits=10, decimal_places=2)
    duration_minutes_snapshot = models.PositiveSmallIntegerField()
    scheduled_start = models.DateTimeField()
    scheduled_end = models.DateTimeField()
    status = models.CharField(
        max_length=12,
        choices=Status.choices,
        default=Status.PENDING,
    )
    position = models.PositiveSmallIntegerField()

    class Meta:
        ordering = ["appointment", "position"]
        constraints = [
            models.UniqueConstraint(
                fields=["appointment", "position"],
                name="unique_appointment_service_position",
            ),
            models.CheckConstraint(
                condition=Q(price_snapshot__gte=0),
                name="appointment_service_price_nonnegative",
            ),
            models.CheckConstraint(
                condition=Q(duration_minutes_snapshot__gt=0),
                name="appointment_service_duration_positive",
            ),
            models.CheckConstraint(
                condition=Q(scheduled_end__gt=F("scheduled_start")),
                name="appointment_service_end_after_start",
            ),
        ]

    def __str__(self):
        return f"{self.service_name_snapshot} - {self.appointment.booking_id}"


class AppointmentStatusHistory(models.Model):
    appointment = models.ForeignKey(
        Appointment,
        on_delete=models.CASCADE,
        related_name="status_history",
    )
    previous_status = models.CharField(
        max_length=12,
        choices=Appointment.Status.choices,
        null=True,
        blank=True,
    )
    status = models.CharField(max_length=12, choices=Appointment.Status.choices)
    changed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        related_name="appointment_status_changes",
        null=True,
        blank=True,
    )
    reason = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["created_at", "pk"]
        indexes = [models.Index(fields=["appointment", "created_at"])]
        verbose_name_plural = "appointment status history"

    def __str__(self):
        return f"{self.appointment.booking_id}: {self.get_status_display()}"


class Payment(models.Model):
    class Method(models.TextChoices):
        CASH = "CASH", "Cash"
        UPI = "UPI", "UPI"
        CARD = "CARD", "Card"

    class Status(models.TextChoices):
        UNPAID = "UNPAID", "Unpaid"
        PAID = "PAID", "Paid"

    appointment = models.ForeignKey(
        Appointment,
        on_delete=models.PROTECT,
        related_name="payments",
    )
    amount = models.DecimalField(max_digits=10, decimal_places=2)
    method = models.CharField(max_length=4, choices=Method.choices)
    status = models.CharField(max_length=6, choices=Status.choices, default=Status.UNPAID)
    upi_transaction_reference = models.CharField(max_length=100, blank=True)
    payment_proof = models.ImageField(
        upload_to="payment_proofs/",
        blank=True,
        validators=[
            FileExtensionValidator(allowed_extensions=["jpg", "jpeg", "png", "webp"]),
            validate_profile_image,
        ],
    )
    verified_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        related_name="verified_payments",
        null=True,
        blank=True,
    )
    verified_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-created_at"]
        indexes = [models.Index(fields=["appointment", "status"])]
        constraints = [
            models.CheckConstraint(
                condition=Q(amount__gt=0),
                name="payment_amount_positive",
            ),
            models.UniqueConstraint(
                fields=["appointment"],
                condition=Q(status="UNPAID"),
                name="unique_unpaid_payment_per_appointment",
            ),
            models.UniqueConstraint(
                fields=["appointment"],
                condition=Q(status="PAID"),
                name="unique_paid_payment_per_appointment",
            ),
            models.CheckConstraint(
                condition=(
                    (
                        Q(status="UNPAID")
                        & Q(verified_by__isnull=True)
                        & Q(verified_at__isnull=True)
                    )
                    | (
                        Q(status="PAID")
                        & Q(verified_by__isnull=False)
                        & Q(verified_at__isnull=False)
                    )
                ),
                name="payment_verification_status_consistent",
            ),
        ]

    def __str__(self):
        return f"{self.appointment.booking_id} - {self.amount} ({self.get_status_display()})"


class Refund(models.Model):
    class Status(models.TextChoices):
        REQUESTED = "REQUESTED", "Requested"
        PROCESSED = "PROCESSED", "Processed"
        FAILED = "FAILED", "Failed"

    payment = models.ForeignKey(
        Payment,
        on_delete=models.PROTECT,
        related_name="refunds",
    )
    amount = models.DecimalField(max_digits=10, decimal_places=2)
    status = models.CharField(
        max_length=10,
        choices=Status.choices,
        default=Status.REQUESTED,
    )
    reason = models.TextField(blank=True)
    transaction_reference = models.CharField(max_length=100, blank=True)
    processed_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-created_at"]
        constraints = [
            models.CheckConstraint(
                condition=Q(amount__gt=0),
                name="refund_amount_positive",
            ),
        ]

    def __str__(self):
        return f"Refund {self.amount} for payment {self.payment_id}"
