from decimal import Decimal

from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import models
from django.db.models import Q, Sum


class Specialty(models.Model):
    name = models.CharField(max_length=100, unique=True)
    description = models.TextField(blank=True)
    is_active = models.BooleanField(default=True)

    class Meta:
        ordering = ["name"]
        verbose_name_plural = "specialties"

    def __str__(self):
        return self.name


class Service(models.Model):
    class Category(models.TextChoices):
        MEN = "MEN", "Men"
        WOMEN = "WOMEN", "Women"
        UNISEX = "UNISEX", "Unisex"

    name = models.CharField(max_length=150)
    description = models.TextField(blank=True)
    image = models.ImageField(upload_to="services/", blank=True)
    category = models.CharField(max_length=10, choices=Category.choices)
    duration_minutes = models.PositiveSmallIntegerField()
    price = models.DecimalField(max_digits=10, decimal_places=2)
    specialties = models.ManyToManyField(
        Specialty,
        blank=True,
        related_name="services",
    )
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["name"]
        constraints = [
            models.CheckConstraint(condition=Q(price__gte=0), name="service_price_nonnegative"),
            models.CheckConstraint(
                condition=Q(duration_minutes__gt=0),
                name="service_duration_positive",
            ),
        ]

    def __str__(self):
        return self.name


class Offer(models.Model):
    class DiscountType(models.TextChoices):
        PERCENTAGE = "PERCENTAGE", "Percentage"
        FIXED = "FIXED", "Fixed amount"

    name = models.CharField(max_length=150)
    description = models.TextField(blank=True)
    discount_type = models.CharField(max_length=10, choices=DiscountType.choices)
    discount_value = models.DecimalField(max_digits=10, decimal_places=2)
    minimum_booking_amount = models.DecimalField(
        max_digits=10,
        decimal_places=2,
        default=Decimal("0.00"),
    )
    start_date = models.DateField()
    end_date = models.DateField()
    is_active = models.BooleanField(default=True)

    class Meta:
        ordering = ["-start_date", "name"]
        constraints = [
            models.CheckConstraint(
                condition=Q(discount_value__gt=0),
                name="offer_discount_positive",
            ),
            models.CheckConstraint(
                condition=Q(minimum_booking_amount__gte=0),
                name="offer_min_booking_nonnegative",
            ),
            models.CheckConstraint(
                condition=Q(end_date__gte=models.F("start_date")),
                name="offer_end_on_or_after_start",
            ),
            models.CheckConstraint(
                condition=(
                    ~Q(discount_type="PERCENTAGE")
                    | Q(discount_value__lte=100)
                ),
                name="offer_percentage_at_most_100",
            ),
        ]

    def __str__(self):
        return self.name


class ComboPackage(models.Model):
    name = models.CharField(max_length=150)
    description = models.TextField(blank=True)
    services = models.ManyToManyField(Service, related_name="combo_packages")
    combo_price = models.DecimalField(max_digits=10, decimal_places=2)
    is_active = models.BooleanField(default=True)
    valid_from = models.DateField(null=True, blank=True)
    valid_until = models.DateField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["name"]
        constraints = [
            models.CheckConstraint(
                condition=Q(combo_price__gte=0),
                name="combo_price_nonnegative",
            ),
            models.CheckConstraint(
                condition=(
                    Q(valid_from__isnull=True)
                    | Q(valid_until__isnull=True)
                    | Q(valid_until__gte=models.F("valid_from"))
                ),
                name="combo_valid_until_on_or_after_from",
            ),
        ]

    def __str__(self):
        return self.name

    @property
    def current_service_total(self):
        total = self.services.aggregate(total=Sum("price"))["total"]
        return total if total is not None else Decimal("0.00")

    @property
    def savings_amount(self):
        return max(self.current_service_total - self.combo_price, Decimal("0.00"))

    @property
    def savings_percentage(self):
        service_total = self.current_service_total
        if service_total == 0:
            return Decimal("0.00")
        return (self.savings_amount / service_total * Decimal("100")).quantize(
            Decimal("0.01")
        )
