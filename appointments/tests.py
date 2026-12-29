from datetime import date, datetime, time, timedelta, timezone as datetime_timezone
from decimal import Decimal
from django.contrib.auth import get_user_model
from django.db import IntegrityError, transaction
from django.test import TestCase, override_settings
from django.utils import timezone

from catalog.models import Service, Specialty
from team.models import StaffAvailability, StaffProfile, StaffSpecialty
from .models import Appointment, AppointmentService, Payment, Refund
from .services import (
    AppointmentOperationError,
    AppointmentPermissionError,
    PaymentOperationError,
    cancel_appointment,
    create_booking,
    salon_revenue,
    schedule_options,
    submit_payment,
    transition_appointment,
    verify_payment,
)


@override_settings(PASSWORD_HASHERS=["django.contrib.auth.hashers.MD5PasswordHasher"])
class AppointmentModelTests(TestCase):
    def setUp(self):
        self.customer = get_user_model().objects.create_user(
            username="booking-customer",
            email="booking@example.com",
            password="secure-test-password",
            is_email_verified=True,
        )
        self.service = Service.objects.create(
            name="Classic cut",
            category=Service.Category.UNISEX,
            duration_minutes=30,
            price=Decimal("40.00"),
        )
        self.appointment = Appointment.objects.create(
            customer=self.customer,
            appointment_date=date(2026, 12, 30),
        )

    def test_appointment_service_keeps_explicit_historical_snapshots(self):
        appointment_service = AppointmentService.objects.create(
            appointment=self.appointment,
            service=self.service,
            service_name_snapshot="Classic cut",
            price_snapshot=Decimal("40.00"),
            duration_minutes_snapshot=30,
            scheduled_start=datetime(2026, 12, 30, 10, 0, tzinfo=datetime_timezone.utc),
            scheduled_end=datetime(2026, 12, 30, 10, 30, tzinfo=datetime_timezone.utc),
            position=0,
        )

        self.service.name = "Updated cut"
        self.service.price = Decimal("50.00")
        self.service.duration_minutes = 45
        self.service.save()
        appointment_service.refresh_from_db()

        self.assertEqual(appointment_service.service_name_snapshot, "Classic cut")
        self.assertEqual(appointment_service.price_snapshot, Decimal("40.00"))
        self.assertEqual(appointment_service.duration_minutes_snapshot, 30)

    def test_service_schedule_must_end_after_it_starts(self):
        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                AppointmentService.objects.create(
                    appointment=self.appointment,
                    service=self.service,
                    service_name_snapshot="Classic cut",
                    price_snapshot=Decimal("40.00"),
                    duration_minutes_snapshot=30,
                    scheduled_start=datetime(
                        2026, 12, 30, 10, 30, tzinfo=datetime_timezone.utc
                    ),
                    scheduled_end=datetime(
                        2026, 12, 30, 10, 0, tzinfo=datetime_timezone.utc
                    ),
                    position=0,
                )

    def test_refund_is_recorded_separately_from_original_payment(self):
        payment = Payment.objects.create(
            appointment=self.appointment,
            amount=Decimal("40.00"),
            method=Payment.Method.CASH,
            status=Payment.Status.PAID,
            verified_by=self.customer,
            verified_at=timezone.now(),
        )
        refund = Refund.objects.create(
            payment=payment,
            amount=Decimal("10.00"),
            reason="Partial refund record",
        )
        payment.refresh_from_db()

        self.assertEqual(payment.amount, Decimal("40.00"))
        self.assertEqual(payment.status, Payment.Status.PAID)
        self.assertEqual(payment.refunds.get(), refund)


@override_settings(PASSWORD_HASHERS=["django.contrib.auth.hashers.MD5PasswordHasher"])
class AppointmentBusinessServiceTests(TestCase):
    def setUp(self):
        user_model = get_user_model()
        self.customer = user_model.objects.create_user(
            username="booking-owner",
            email="booking-owner@example.com",
            password="secure-test-password",
            role=user_model.Role.CUSTOMER,
            is_email_verified=True,
        )
        self.other_customer = user_model.objects.create_user(
            username="other-customer",
            email="other@example.com",
            password="secure-test-password",
            role=user_model.Role.CUSTOMER,
            is_email_verified=True,
        )
        self.owner = user_model.objects.create_user(
            username="appointment-owner",
            email="appointment-owner@example.com",
            password="secure-test-password",
            role=user_model.Role.OWNER,
            is_email_verified=True,
        )
        self.staff_one_user = user_model.objects.create_user(
            username="staff-one",
            email="staff-one@example.com",
            password="secure-test-password",
            role=user_model.Role.STAFF,
            is_email_verified=True,
        )
        self.staff_two_user = user_model.objects.create_user(
            username="staff-two",
            email="staff-two@example.com",
            password="secure-test-password",
            role=user_model.Role.STAFF,
            is_email_verified=True,
        )
        self.staff_one = StaffProfile.objects.create(
            user=self.staff_one_user,
            full_name="Staff One",
            date_joined=date(2026, 1, 1),
        )
        self.staff_two = StaffProfile.objects.create(
            user=self.staff_two_user,
            full_name="Staff Two",
            date_joined=date(2026, 1, 1),
        )
        self.specialty_one = Specialty.objects.create(name="Hair service")
        self.specialty_two = Specialty.objects.create(name="Nail service")
        StaffSpecialty.objects.create(staff=self.staff_one, specialty=self.specialty_one)
        StaffSpecialty.objects.create(staff=self.staff_two, specialty=self.specialty_two)
        self.service_one = Service.objects.create(
            name="Hair cut",
            category=Service.Category.UNISEX,
            duration_minutes=30,
            price=Decimal("40.00"),
        )
        self.service_one.specialties.add(self.specialty_one)
        self.service_two = Service.objects.create(
            name="Nail care",
            category=Service.Category.UNISEX,
            duration_minutes=45,
            price=Decimal("30.00"),
        )
        self.service_two.specialties.add(self.specialty_two)
        self.appointment_date = timezone.localdate() + timedelta(days=1)
        for staff in (self.staff_one, self.staff_two):
            StaffAvailability.objects.create(
                staff=staff,
                weekday=self.appointment_date.weekday(),
                start_time=time(9, 0),
                end_time=time(17, 0),
                break_start=time(12, 0),
                break_end=time(12, 30),
            )

    def test_multi_service_scheduling_is_complete_ordered_and_uses_qualified_staff(self):
        options = schedule_options(
            [self.service_one.pk, self.service_two.pk],
            self.appointment_date,
        )

        self.assertTrue(options)
        option = options[0]
        self.assertEqual(len(option["services"]), 2)
        self.assertEqual(
            [item["service_id"] for item in option["services"]],
            [self.service_one.pk, self.service_two.pk],
        )
        self.assertEqual(
            [item["staff_id"] for item in option["services"]],
            [self.staff_one.pk, self.staff_two.pk],
        )
        self.assertGreaterEqual(
            option["services"][1]["start"],
            option["services"][0]["end"],
        )
        self.assertGreaterEqual(option["waiting_minutes"], 0)

    def test_customer_cannot_select_an_unqualified_specialist(self):
        options = schedule_options(
            [self.service_one.pk],
            self.appointment_date,
            preferred_staff={0: self.staff_two.pk},
        )

        self.assertEqual(options, [])

    def test_booking_prices_trusted_services_and_rejects_reused_time_slots(self):
        option = schedule_options([self.service_one.pk], self.appointment_date)[0]
        appointment = create_booking(
            self.customer,
            [self.service_one.pk],
            self.appointment_date,
            schedule=option["services"],
        )

        self.assertEqual(appointment.total_amount, Decimal("40.00"))
        self.assertEqual(appointment.total_duration_minutes, 30)
        self.assertEqual(
            appointment.appointment_services.get().price_snapshot,
            Decimal("40.00"),
        )
        with self.assertRaises(AppointmentOperationError):
            create_booking(
                self.customer,
                [self.service_one.pk],
                self.appointment_date,
                schedule=option["services"],
            )

    def test_confirmation_rechecks_availability_after_pending_reservation(self):
        option = schedule_options([self.service_one.pk], self.appointment_date)[0]
        appointment = create_booking(
            self.customer,
            [self.service_one.pk],
            self.appointment_date,
            schedule=option["services"],
        )
        StaffAvailability.objects.filter(staff=self.staff_one).update(is_active=False)

        with self.assertRaises(AppointmentOperationError):
            transition_appointment(
                self.staff_one_user,
                appointment.pk,
                Appointment.Status.CONFIRMED,
            )

    def test_only_verified_customers_can_create_bookings(self):
        self.owner.is_email_verified = True
        self.owner.save()
        with self.assertRaises(AppointmentPermissionError):
            create_booking(
                self.owner,
                [self.service_one.pk],
                self.appointment_date,
                schedule=[],
            )
        self.customer.is_email_verified = False
        with self.assertRaises(AppointmentPermissionError):
            create_booking(
                self.customer,
                [self.service_one.pk],
                self.appointment_date,
                schedule=[],
            )

    def test_status_transitions_are_sequential_and_staff_scope_is_enforced(self):
        option = schedule_options([self.service_one.pk], self.appointment_date)[0]
        appointment = create_booking(
            self.customer,
            [self.service_one.pk],
            self.appointment_date,
            schedule=option["services"],
        )
        with self.assertRaises(AppointmentPermissionError):
            transition_appointment(
                self.staff_two_user,
                appointment.pk,
                Appointment.Status.CONFIRMED,
            )
        with self.assertRaises(AppointmentOperationError):
            transition_appointment(
                self.staff_one_user,
                appointment.pk,
                Appointment.Status.REJECTED,
            )
        appointment = transition_appointment(
            self.staff_one_user,
            appointment.pk,
            Appointment.Status.CONFIRMED,
        )
        with self.assertRaises(AppointmentOperationError):
            transition_appointment(
                self.owner,
                appointment.pk,
                Appointment.Status.REJECTED,
                "Conflicting action",
            )
        transition_appointment(
            self.staff_one_user,
            appointment.pk,
            Appointment.Status.IN_PROGRESS,
        )
        appointment = transition_appointment(
            self.staff_one_user,
            appointment.pk,
            Appointment.Status.COMPLETED,
        )
        self.assertEqual(appointment.status, Appointment.Status.COMPLETED)

    def test_rejection_requires_reason_and_is_final(self):
        option = schedule_options([self.service_one.pk], self.appointment_date)[0]
        appointment = create_booking(
            self.customer,
            [self.service_one.pk],
            self.appointment_date,
            schedule=option["services"],
        )
        with self.assertRaises(AppointmentOperationError):
            transition_appointment(
                self.staff_one_user,
                appointment.pk,
                Appointment.Status.REJECTED,
            )
        appointment = transition_appointment(
            self.staff_one_user,
            appointment.pk,
            Appointment.Status.REJECTED,
            "Specialist unavailable",
        )
        self.assertEqual(appointment.rejection_reason, "Specialist unavailable")
        with self.assertRaises(AppointmentOperationError):
            transition_appointment(
                self.staff_one_user,
                appointment.pk,
                Appointment.Status.CONFIRMED,
            )

    def test_customer_cancellation_checks_ownership_and_two_hour_limit(self):
        option = schedule_options([self.service_one.pk], self.appointment_date)[0]
        appointment = create_booking(
            self.customer,
            [self.service_one.pk],
            self.appointment_date,
            schedule=option["services"],
        )
        with self.assertRaises(AppointmentPermissionError):
            cancel_appointment(self.other_customer, appointment.pk)
        service_booking = appointment.appointment_services.get()
        service_booking.scheduled_start = timezone.now() + timedelta(hours=1)
        service_booking.scheduled_end = service_booking.scheduled_start + timedelta(minutes=30)
        service_booking.save(update_fields=["scheduled_start", "scheduled_end"])
        with self.assertRaises(AppointmentOperationError):
            cancel_appointment(self.customer, appointment.pk)

    def test_payment_requires_confirmed_appointment_and_revenue_requires_paid_completion(self):
        option = schedule_options([self.service_one.pk], self.appointment_date)[0]
        appointment = create_booking(
            self.customer,
            [self.service_one.pk],
            self.appointment_date,
            schedule=option["services"],
        )
        with self.assertRaises(PaymentOperationError):
            submit_payment(self.customer, appointment.pk, Payment.Method.CASH)
        transition_appointment(
            self.staff_one_user,
            appointment.pk,
            Appointment.Status.CONFIRMED,
        )
        payment = submit_payment(
            self.customer,
            appointment.pk,
            Payment.Method.UPI,
            utr="TEST-UTR",
        )
        self.assertEqual(payment.status, Payment.Status.UNPAID)
        with self.assertRaises(PaymentOperationError):
            submit_payment(self.customer, appointment.pk, Payment.Method.CASH)
        with self.assertRaises(AppointmentPermissionError):
            verify_payment(self.staff_two_user, payment.pk)
        payment = verify_payment(self.staff_one_user, payment.pk)
        self.assertEqual(payment.verified_by, self.staff_one_user)
        self.assertEqual(salon_revenue(self.owner), Decimal("0.00"))

        transition_appointment(
            self.staff_one_user,
            appointment.pk,
            Appointment.Status.IN_PROGRESS,
        )
        transition_appointment(
            self.staff_one_user,
            appointment.pk,
            Appointment.Status.COMPLETED,
        )
        self.assertEqual(salon_revenue(self.owner), Decimal("40.00"))
        with self.assertRaises(AppointmentPermissionError):
            salon_revenue(self.staff_one_user)
