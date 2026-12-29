from django.db import transaction
from django.core import mail
from django.test import TestCase, override_settings

from accounts.models import User
from .models import ContactEnquiry, Notification
from .services import create_notification


class ContactEnquiryTests(TestCase):
    def test_enquiry_defaults_to_new(self):
        enquiry = ContactEnquiry.objects.create(
            customer_name="A Salon Guest",
            email="guest@example.com",
            phone="+911234567890",
            message="Please share your opening hours.",
        )

        self.assertEqual(enquiry.status, ContactEnquiry.Status.NEW)


@override_settings(PASSWORD_HASHERS=["django.contrib.auth.hashers.MD5PasswordHasher"])
class NotificationServiceTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(
            username="notification-user",
            email="notification@example.com",
            password="secure-test-password",
            is_email_verified=True,
        )

    def test_notification_deduplication_returns_one_record(self):
        first = create_notification(
            self.user,
            "Appointment confirmed",
            "Confirmed.",
            "appt:1:confirmed:user:1",
            email=False,
        )
        second = create_notification(
            self.user,
            "Duplicate title",
            "Duplicate message.",
            "appt:1:confirmed:user:1",
            email=False,
        )

        self.assertEqual(first.pk, second.pk)
        self.assertEqual(Notification.objects.count(), 1)

    def test_notification_row_rolls_back_with_parent_operation(self):
        with self.assertRaises(RuntimeError):
            with transaction.atomic():
                create_notification(
                    self.user,
                    "Appointment submitted",
                    "Submitted.",
                    "appt:rollback:submitted",
                    email=False,
                )
                raise RuntimeError("Roll back the appointment operation.")

        self.assertFalse(Notification.objects.exists())

    def test_notification_email_is_sent_after_commit_only_once(self):
        with self.captureOnCommitCallbacks(execute=True):
            create_notification(
                self.user,
                "Appointment confirmed",
                "Your appointment is confirmed.",
                "appt:mail:confirmed",
            )
        self.assertEqual(len(mail.outbox), 1)

        with self.captureOnCommitCallbacks(execute=True):
            create_notification(
                self.user,
                "Duplicate",
                "Do not send twice.",
                "appt:mail:confirmed",
            )
        self.assertEqual(len(mail.outbox), 1)
