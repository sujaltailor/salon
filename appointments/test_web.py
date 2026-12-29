from datetime import timedelta, time
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings
from django.utils import timezone

from catalog.models import ComboPackage, Service
from team.models import StaffAvailability, StaffProfile

from .models import Appointment
from .services import create_booking, schedule_options, transition_appointment


@override_settings(PASSWORD_HASHERS=["django.contrib.auth.hashers.MD5PasswordHasher"])
class CustomerBookingWebTests(TestCase):
    def setUp(self):
        user_model = get_user_model()
        self.customer = user_model.objects.create_user(
            username="booking-web-customer",
            email="booking-web@example.com",
            password="N8!salon-Unique-Customer-304",
            role=user_model.Role.CUSTOMER,
            is_email_verified=True,
        )
        self.staff_user = user_model.objects.create_user(
            username="booking-web-staff",
            email="booking-web-staff@example.com",
            password="N8!salon-Unique-Customer-304",
            role=user_model.Role.STAFF,
            is_email_verified=True,
        )
        self.staff = StaffProfile.objects.create(
            user=self.staff_user,
            full_name="Avery Artist",
            date_joined=timezone.localdate(),
        )
        self.service = Service.objects.create(
            name="The signature cut",
            category=Service.Category.UNISEX,
            duration_minutes=30,
            price=Decimal("45.00"),
        )
        self.appointment_date = timezone.localdate() + timedelta(days=2)
        StaffAvailability.objects.create(
            staff=self.staff,
            weekday=self.appointment_date.weekday(),
            start_time=time(9, 0),
            end_time=time(17, 0),
        )
        self.client.force_login(self.customer)
        session = self.client.session
        session["salon_booking_cart"] = {"service_ids": [self.service.pk]}
        session.save()

    def test_customer_can_book_from_session_cart_and_see_status_history(self):
        response = self.client.post(
            "/appointments/booking/times/",
            {"appointment_date": self.appointment_date.isoformat()},
        )

        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.context["schedule_options"])
        response = self.client.post(
            "/appointments/booking/review/",
            {"option_index": "0"},
        )
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "The signature cut")

        response = self.client.post(
            "/appointments/booking/review/",
            {"confirm": "1"},
        )

        appointment = Appointment.objects.get(customer=self.customer)
        self.assertRedirects(
            response,
            f"/appointments/booking/complete/{appointment.booking_id}/",
            fetch_redirect_response=False,
        )
        self.assertEqual(appointment.status, Appointment.Status.PENDING)
        self.assertEqual(
            list(appointment.status_history.values_list("status", flat=True)),
            [Appointment.Status.PENDING],
        )
        appointment = transition_appointment(
            self.staff_user,
            appointment.pk,
            Appointment.Status.CONFIRMED,
        )
        self.assertEqual(
            list(appointment.status_history.values_list("status", flat=True)),
            [Appointment.Status.PENDING, Appointment.Status.CONFIRMED],
        )
        self.assertEqual(self.client.session["salon_booking_cart"], {"service_ids": []})
        self.assertEqual(self.client.get("/my-appointments/").status_code, 200)
        response = self.client.get("/my-appointments/")
        self.assertContains(response, "Confirmed")
        self.assertContains(response, "STATUS HISTORY")

    def test_other_customer_cannot_open_an_appointment_success_page(self):
        option = schedule_options(
            [self.service.pk],
            self.appointment_date,
        )[0]
        appointment = create_booking(
            self.customer,
            [self.service.pk],
            self.appointment_date,
            schedule=option["services"],
        )
        other = get_user_model().objects.create_user(
            username="other-booking-customer",
            email="other-booking@example.com",
            password="N8!salon-Unique-Customer-304",
            role=get_user_model().Role.CUSTOMER,
            is_email_verified=True,
        )
        self.client.force_login(other)

        response = self.client.get(
            f"/appointments/booking/complete/{appointment.booking_id}/"
        )

        self.assertEqual(response.status_code, 404)

    def test_customer_can_submit_payment_and_read_appointment_notifications(self):
        option = schedule_options([self.service.pk], self.appointment_date)[0]
        appointment = create_booking(
            self.customer,
            [self.service.pk],
            self.appointment_date,
            schedule=option["services"],
        )
        transition_appointment(
            self.staff_user,
            appointment.pk,
            Appointment.Status.CONFIRMED,
        )

        response = self.client.post(
            f"/my-appointments/{appointment.pk}/payment/",
            {
                "method": "UPI",
                "upi_transaction_reference": "TEST-UPI-REFERENCE",
            },
        )

        self.assertRedirects(
            response,
            "/my-appointments/",
            fetch_redirect_response=False,
        )
        payment = appointment.payments.get()
        self.assertEqual(payment.upi_transaction_reference, "TEST-UPI-REFERENCE")
        notification_response = self.client.get("/notifications/")
        self.assertContains(notification_response, "Appointment confirmed")

    def test_guest_can_add_service_and_remove_it_without_account(self):
        self.client.logout()

        response = self.client.post(f"/appointments/cart/add/{self.service.pk}/")

        self.assertRedirects(response, "/appointments/cart/", fetch_redirect_response=False)
        self.assertEqual(self.client.get("/appointments/cart/").context["booking_cart_count"], 1)
        self.assertEqual(
            self.client.session["salon_booking_cart"]["service_ids"],
            [self.service.pk],
        )
        self.client.post(f"/appointments/cart/remove/{self.service.pk}/")
        self.assertEqual(
            self.client.session["salon_booking_cart"]["service_ids"],
            [],
        )

    def test_navigation_cart_count_includes_combo_packages(self):
        combo = ComboPackage.objects.create(
            name="The signature set",
            combo_price=Decimal("70.00"),
        )
        combo.services.add(self.service)
        session = self.client.session
        session["salon_booking_cart"] = {"service_ids": [], "combo_id": combo.pk}
        session.save()

        response = self.client.get("/appointments/cart/")

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context["booking_cart_count"], 1)
