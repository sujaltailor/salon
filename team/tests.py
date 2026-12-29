from datetime import date, time

from django.contrib.auth import get_user_model
from django.db import IntegrityError, transaction
from django.test import Client, TestCase, override_settings

from accounts.models import AccountProfile
from appointments.models import Appointment
from catalog.models import Specialty
from .models import StaffAvailability, StaffProfile, StaffSpecialty
from .services import (
    StaffOperationError,
    convert_customer_to_staff,
    create_staff,
    set_staff_active,
)


@override_settings(
    PASSWORD_HASHERS=["django.contrib.auth.hashers.MD5PasswordHasher"],
    EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend",
)
class StaffModelTests(TestCase):
    def setUp(self):
        user = get_user_model().objects.create_user(
            username="salon-stylist",
            email="stylist@example.com",
            password="secure-test-password",
            role=get_user_model().Role.STAFF,
            is_email_verified=True,
        )
        self.staff = StaffProfile.objects.create(user=user, date_joined=date(2026, 1, 1))

    def test_availability_rejects_break_outside_working_hours(self):
        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                StaffAvailability.objects.create(
                    staff=self.staff,
                    weekday=StaffAvailability.Weekday.MONDAY,
                    start_time=time(9, 0),
                    end_time=time(17, 0),
                    break_start=time(16, 0),
                    break_end=time(17, 30),
                )

    def test_staff_specialty_assignment_cannot_be_duplicated(self):
        specialty = Specialty.objects.create(name="Hair styling")
        StaffSpecialty.objects.create(staff=self.staff, specialty=specialty)
        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                StaffSpecialty.objects.create(staff=self.staff, specialty=specialty)

    def test_only_owner_can_create_staff(self):
        customer = get_user_model().objects.create_user(
            username="regular-customer",
            email="regular@example.com",
            password="secure-test-password",
        )
        with self.assertRaises(StaffOperationError):
            create_staff(
                customer,
                {
                    "username": "new-staff",
                    "email": "newstaff@example.com",
                    "password": "N8!salon-Unique-Staff-304",
                },
            )
        self.assertFalse(get_user_model().objects.filter(username="new-staff").exists())

    def test_owner_converts_customer_without_creating_duplicate_or_losing_history(self):
        owner = get_user_model().objects.create_user(
            username="salon-owner",
            email="owner@example.com",
            password="secure-test-password",
            role=get_user_model().Role.OWNER,
            is_email_verified=True,
        )
        customer = get_user_model().objects.create_user(
            username="existing-customer",
            email="existing@example.com",
            mobile_number="+911111111111",
            password="secure-test-password",
            is_email_verified=True,
        )
        account_profile = AccountProfile.objects.create(
            user=customer,
            full_name="Existing Customer",
        )
        appointment = Appointment.objects.create(
            customer=customer,
            appointment_date=date(2026, 12, 31),
        )
        specialty = Specialty.objects.create(name="Hair coloring")
        converted = convert_customer_to_staff(
            owner,
            customer.pk,
            {
                "full_name": "Existing Customer",
                "mobile_number": "+911111111111",
                "specialty_ids": [specialty.pk],
            },
        )

        customer.refresh_from_db()
        self.assertEqual(customer.role, get_user_model().Role.STAFF)
        self.assertTrue(customer.check_password("secure-test-password"))
        self.assertTrue(customer.is_email_verified)
        self.assertEqual(get_user_model().objects.filter(pk=customer.pk).count(), 1)
        self.assertEqual(customer.profile.pk, account_profile.pk)
        self.assertEqual(converted.staff_specialties.get().specialty, specialty)
        appointment.refresh_from_db()
        self.assertEqual(appointment.customer_id, customer.pk)

    def test_owner_can_create_staff_with_specialties(self):
        owner = get_user_model().objects.create_user(
            username="create-staff-owner",
            email="create-staff-owner@example.com",
            password="secure-test-password",
            role=get_user_model().Role.OWNER,
            is_email_verified=True,
        )
        specialty = Specialty.objects.create(name="Skin care")
        profile = create_staff(
            owner,
            {
                "username": "new-salon-staff",
                "email": "new-salon-staff@example.com",
                "password": "N8!salon-Unique-Staff-304",
                "full_name": "New Staff",
                "specialty_ids": [specialty.pk],
            },
        )

        self.assertEqual(profile.user.role, get_user_model().Role.STAFF)
        self.assertFalse(profile.user.is_email_verified)
        self.assertEqual(profile.staff_specialties.get().specialty, specialty)

    def test_owner_cannot_deactivate_last_active_owner(self):
        owner = get_user_model().objects.create_user(
            username="only-owner",
            email="only-owner@example.com",
            password="secure-test-password",
            role=get_user_model().Role.OWNER,
            is_email_verified=True,
        )
        with self.assertRaises(StaffOperationError):
            set_staff_active(owner, owner.pk, False)

    def test_staff_profile_endpoint_is_limited_to_staff_self(self):
        client = Client()
        client.force_login(self.staff.user)
        response = client.get("/management/staff/me/")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["staff_id"], self.staff.pk)

        customer = get_user_model().objects.create_user(
            username="profile-customer",
            email="profile-customer@example.com",
            password="secure-test-password",
            is_email_verified=True,
        )
        client.force_login(customer)
        self.assertEqual(client.get("/management/staff/me/").status_code, 403)
