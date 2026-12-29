from django.conf import settings
from django.db import models
from django.db.models import F, Q


class StaffProfile(models.Model):
    user = models.OneToOneField(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="staff_profile",
    )
    profile_image = models.ImageField(upload_to="staff/", blank=True)
    full_name = models.CharField(max_length=150, blank=True)
    phone_number = models.CharField(max_length=20, blank=True)
    is_active = models.BooleanField(default=True)
    date_joined = models.DateField()
    is_on_leave = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["full_name", "user__username"]

    def __str__(self):
        return self.full_name or self.user.get_full_name() or self.user.username


class StaffSpecialty(models.Model):
    staff = models.ForeignKey(
        StaffProfile,
        on_delete=models.CASCADE,
        related_name="staff_specialties",
    )
    specialty = models.ForeignKey(
        "catalog.Specialty",
        on_delete=models.PROTECT,
        related_name="staff_specialties",
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["staff", "specialty"]
        constraints = [
            models.UniqueConstraint(
                fields=["staff", "specialty"],
                name="unique_staff_specialty",
            )
        ]

    def __str__(self):
        return f"{self.staff} - {self.specialty}"


class StaffAvailability(models.Model):
    class Weekday(models.IntegerChoices):
        MONDAY = 0, "Monday"
        TUESDAY = 1, "Tuesday"
        WEDNESDAY = 2, "Wednesday"
        THURSDAY = 3, "Thursday"
        FRIDAY = 4, "Friday"
        SATURDAY = 5, "Saturday"
        SUNDAY = 6, "Sunday"

    staff = models.ForeignKey(
        StaffProfile,
        on_delete=models.CASCADE,
        related_name="availability",
    )
    weekday = models.PositiveSmallIntegerField(choices=Weekday.choices)
    start_time = models.TimeField()
    end_time = models.TimeField()
    break_start = models.TimeField(null=True, blank=True)
    break_end = models.TimeField(null=True, blank=True)
    is_active = models.BooleanField(default=True)

    class Meta:
        ordering = ["staff", "weekday", "start_time"]
        constraints = [
            models.UniqueConstraint(
                fields=["staff", "weekday"],
                name="unique_staff_availability_day",
            ),
            models.CheckConstraint(
                condition=Q(end_time__gt=F("start_time")),
                name="availability_end_after_start",
            ),
            models.CheckConstraint(
                condition=(
                    (Q(break_start__isnull=True) & Q(break_end__isnull=True))
                    | (
                        Q(break_start__isnull=False)
                        & Q(break_end__isnull=False)
                        & Q(break_start__gte=F("start_time"))
                        & Q(break_end__gt=F("break_start"))
                        & Q(break_end__lte=F("end_time"))
                    )
                ),
                name="availability_break_within_working_hours",
            ),
        ]

    def __str__(self):
        return f"{self.staff} - {self.get_weekday_display()}"
