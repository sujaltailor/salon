from datetime import datetime, timedelta, time
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings
from django.utils import timezone

from appointments.models import Appointment, AppointmentService, Payment
from catalog.models import ComboPackage, Offer, Service, Specialty
from core.models import ContactEnquiry, SalonSettings
from team.models import StaffAvailability, StaffProfile, StaffSpecialty


@override_settings(PASSWORD_HASHERS=["django.contrib.auth.hashers.MD5PasswordHasher"])
class StaffOwnerDashboardTests(TestCase):
    def setUp(self):
        User = get_user_model()
        self.owner = User.objects.create_user(
            username="owner-dashboard",
            email="owner-dashboard@example.com",
            password="N8!Owner-Unique-304",
            role=User.Role.OWNER,
            is_email_verified=True,
        )
        self.staff_user = User.objects.create_user(
            username="staff-dashboard",
            email="staff-dashboard@example.com",
            password="N8!Staff-Unique-304",
            role=User.Role.STAFF,
            is_email_verified=True,
        )
        self.other_staff_user = User.objects.create_user(
            username="other-staff-dashboard",
            email="other-staff-dashboard@example.com",
            password="N8!Staff-Unique-305",
            role=User.Role.STAFF,
            is_email_verified=True,
        )
        self.customer = User.objects.create_user(
            username="dashboard-customer",
            email="dashboard-customer@example.com",
            password="N8!Customer-Unique-304",
            role=User.Role.CUSTOMER,
            is_email_verified=True,
        )
        self.staff = StaffProfile.objects.create(
            user=self.staff_user,
            full_name="Avery Artist",
            date_joined=timezone.localdate(),
        )
        self.other_staff = StaffProfile.objects.create(
            user=self.other_staff_user,
            full_name="Blake Artist",
            date_joined=timezone.localdate(),
        )
        self.specialty = Specialty.objects.create(name="Hair")
        StaffSpecialty.objects.create(staff=self.staff, specialty=self.specialty)
        appointment_date = timezone.localdate() + timedelta(days=1)
        StaffAvailability.objects.create(
            staff=self.staff,
            weekday=appointment_date.weekday(),
            start_time=time(9, 0),
            end_time=time(17, 0),
        )
        self.service = Service.objects.create(
            name="Dashboard Cut",
            category=Service.Category.UNISEX,
            duration_minutes=30,
            price=Decimal("45.00"),
        )
        self.appointment = Appointment.objects.create(
            customer=self.customer,
            appointment_date=appointment_date,
            status=Appointment.Status.PENDING,
            total_amount=Decimal("45.00"),
        )
        AppointmentService.objects.create(
            appointment=self.appointment,
            service=self.service,
            service_name_snapshot=self.service.name,
            assigned_staff=self.staff,
            staff_name_snapshot=str(self.staff),
            price_snapshot=Decimal("45.00"),
            duration_minutes_snapshot=30,
            scheduled_start=timezone.make_aware(datetime.combine(appointment_date, time(9, 0))),
            scheduled_end=timezone.make_aware(datetime.combine(appointment_date, time(9, 30))),
            position=0,
        )

    def test_staff_dashboard_isolated_and_owner_dashboard_salon_wide(self):
        other = Appointment.objects.create(
            customer=self.customer,
            appointment_date=timezone.localdate(),
            status=Appointment.Status.PENDING,
            total_amount=Decimal("90.00"),
        )
        AppointmentService.objects.create(
            appointment=other,
            service=self.service,
            service_name_snapshot=self.service.name,
            assigned_staff=self.other_staff,
            staff_name_snapshot=str(self.other_staff),
            price_snapshot=Decimal("90.00"),
            duration_minutes_snapshot=30,
            scheduled_start=timezone.now(),
            scheduled_end=timezone.now(),
            position=0,
        )

        self.client.force_login(self.staff_user)
        response = self.client.get("/management/staff/dashboard/")
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Dashboard Cut")
        self.assertNotContains(response, str(other.booking_id))

        self.client.force_login(self.owner)
        response = self.client.get("/management/owner/dashboard/")
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, str(self.appointment.booking_id)[-8:].upper())
        self.assertEqual(response.context["stats"][0]["value"], 2)

    def test_customer_and_owner_cannot_cross_role_dashboards(self):
        self.client.force_login(self.customer)
        self.assertEqual(self.client.get("/management/staff/dashboard/").status_code, 403)
        self.assertEqual(self.client.get("/management/owner/dashboard/").status_code, 403)
        self.client.force_login(self.staff_user)
        self.assertEqual(self.client.get("/management/owner/dashboard/").status_code, 403)

    def test_staff_cannot_manage_unassigned_appointment(self):
        other = Appointment.objects.create(
            customer=self.customer,
            appointment_date=timezone.localdate(),
            status=Appointment.Status.PENDING,
            total_amount=Decimal("45.00"),
        )
        AppointmentService.objects.create(
            appointment=other,
            service=self.service,
            service_name_snapshot=self.service.name,
            assigned_staff=self.other_staff,
            staff_name_snapshot=str(self.other_staff),
            price_snapshot=Decimal("45.00"),
            duration_minutes_snapshot=30,
            scheduled_start=timezone.now(),
            scheduled_end=timezone.now(),
            position=0,
        )
        self.client.force_login(self.staff_user)
        response = self.client.post(
            f"/management/staff/appointments/{other.pk}/action/",
            {"status": "CONFIRMED"},
        )
        self.assertEqual(response.status_code, 302)
        other.refresh_from_db()
        self.assertEqual(other.status, Appointment.Status.PENDING)

    def test_owner_management_routes_and_owner_actions_work(self):
        self.client.force_login(self.owner)
        routes = [
            "/management/owner/appointments/",
            "/management/staffs/",
            "/management/services/",
            "/management/specialists/",
            "/management/offers-combos/",
            "/management/customers/",
            "/management/payments/",
            "/management/enquiries/",
            "/management/settings/",
            "/management/notifications/",
            "/management/profile/",
            "/management/password/",
        ]
        for route in routes:
            self.assertEqual(self.client.get(route).status_code, 200, route)

        response = self.client.post(
            f"/management/owner/appointments/{self.appointment.pk}/action/",
            {"status": "CONFIRMED"},
        )
        self.assertEqual(response.status_code, 302)
        self.appointment.refresh_from_db()
        self.assertEqual(self.appointment.status, Appointment.Status.CONFIRMED)

    def test_service_offer_combo_and_enquiry_management_create_records(self):
        self.client.force_login(self.owner)
        response = self.client.post(
            "/management/services/add/",
            {
                "name": "New Dashboard Service",
                "description": "Test service",
                "category": "WOMEN",
                "duration_minutes": 40,
                "price": "65.00",
                "specialties": [self.specialty.pk],
                "is_active": "on",
            },
        )
        self.assertEqual(response.status_code, 302)
        service = Service.objects.get(name="New Dashboard Service")

        response = self.client.post(
            "/management/offers-combos/",
            {
                "form_type": "offer",
                "name": "Dashboard Offer",
                "description": "Test offer",
                "discount_type": "PERCENTAGE",
                "discount_value": "10",
                "minimum_booking_amount": "0",
                "start_date": timezone.localdate(),
                "end_date": timezone.localdate(),
                "is_active": "on",
            },
        )
        self.assertEqual(response.status_code, 302)
        self.assertTrue(Offer.objects.filter(name="Dashboard Offer").exists())

        response = self.client.post(
            "/management/offers-combos/",
            {
                "form_type": "combo",
                "name": "Dashboard Combo",
                "description": "Test combo",
                "services": [service.pk],
                "combo_price": "55.00",
                "valid_from": "",
                "valid_until": "",
                "is_active": "on",
            },
        )
        self.assertEqual(response.status_code, 302)
        combo = ComboPackage.objects.get(name="Dashboard Combo")
        self.assertEqual(combo.savings_amount, Decimal("10.00"))

        enquiry = ContactEnquiry.objects.create(
            customer_name="Dashboard Enquiry",
            email="enquiry@example.com",
            phone="+911234567890",
            message="Hello",
        )
        response = self.client.post(
            "/management/enquiries/",
            {"enquiry_id": enquiry.pk, "status": "RESOLVED"},
        )
        self.assertEqual(response.status_code, 302)
        enquiry.refresh_from_db()
        self.assertEqual(enquiry.status, ContactEnquiry.Status.RESOLVED)

    def test_salon_settings_update_and_customer_privacy(self):
        self.client.force_login(self.owner)
        response = self.client.post(
            "/management/settings/",
            {
                "salon_name": "THE SALON Updated",
                "contact_phone": "+911111111111",
                "contact_email": "owner@example.com",
                "address": "1 Updated Street",
                "business_hours": "{}",
                "social_links": "{}",
            },
        )
        self.assertEqual(response.status_code, 302)
        self.assertTrue(SalonSettings.objects.filter(salon_name="THE SALON Updated").exists())
        self.assertEqual(self.client.get(f"/management/customers/{self.customer.pk}/").status_code, 200)
        self.assertNotContains(
            self.client.get(f"/management/customers/{self.customer.pk}/"),
            "Change password",
        )

    def test_payment_verification_and_notification_permission(self):
        self.appointment.status = Appointment.Status.COMPLETED
        self.appointment.save(update_fields=["status"])
        payment = Payment.objects.create(
            appointment=self.appointment,
            amount=Decimal("45.00"),
            method=Payment.Method.UPI,
            status=Payment.Status.UNPAID,
        )
        self.client.force_login(self.owner)
        response = self.client.post(
            "/management/payments/",
            {"payment_id": payment.pk},
        )
        self.assertEqual(response.status_code, 302)
        payment.refresh_from_db()
        self.assertEqual(payment.status, Payment.Status.PAID)
        self.assertEqual(payment.verified_by, self.owner)

        self.client.force_login(self.customer)
        self.assertEqual(self.client.get("/management/notifications/").status_code, 403)
