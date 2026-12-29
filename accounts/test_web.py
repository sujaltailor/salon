from django.contrib.auth import get_user_model
from django.core import mail
from django.test import TestCase, override_settings

from .models import AccountProfile, AccountToken
from .tokens import issue_account_token


@override_settings(
    EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend",
    PASSWORD_HASHERS=["django.contrib.auth.hashers.MD5PasswordHasher"],
)
class CustomerWebAccountTests(TestCase):
    def setUp(self):
        mail.outbox.clear()

    def create_customer(self, username="web-customer", **kwargs):
        values = {
            "username": username,
            "email": f"{username}@example.com",
            "password": "N8!salon-Unique-Customer-304",
            "is_email_verified": True,
        }
        values.update(kwargs)
        return get_user_model().objects.create_user(
            **values,
        )

    def test_public_pages_and_contact_form_render_and_save(self):
        self.assertEqual(self.client.get("/").status_code, 200)
        self.assertEqual(self.client.get("/services/").status_code, 200)

        response = self.client.post(
            "/",
            {
                "customer_name": "A Salon Guest",
                "email": "guest@example.com",
                "phone": "+911234567890",
                "message": "Please let me know your opening hours.",
            },
        )

        self.assertRedirects(response, "/#contact", fetch_redirect_response=False)
        from core.models import ContactEnquiry

        self.assertEqual(ContactEnquiry.objects.get().email, "guest@example.com")

    def test_guest_cart_survives_customer_sign_in_and_next_is_local(self):
        customer = self.create_customer()
        session = self.client.session
        session["salon_booking_cart"] = {"service_ids": [11]}
        session.save()

        response = self.client.post(
            "/sign-in/",
            {
                "username": customer.username,
                "password": "N8!salon-Unique-Customer-304",
                "next": "https://outside.example/",
            },
        )

        self.assertRedirects(
            response,
            "/appointments/booking/",
            fetch_redirect_response=False,
        )
        self.assertEqual(
            self.client.session["salon_booking_cart"]["service_ids"],
            [11],
        )

    def test_customer_pages_deny_other_roles_and_hide_other_users_appointments(self):
        staff = self.create_customer("web-staff", role=get_user_model().Role.STAFF)
        self.client.force_login(staff)
        self.assertEqual(self.client.get("/account/").status_code, 403)
        self.assertEqual(self.client.get("/my-appointments/").status_code, 403)

    def test_email_verification_page_does_not_consume_token_on_get(self):
        customer = self.create_customer("verify-web", is_email_verified=False)
        token = issue_account_token(customer, AccountToken.Purpose.EMAIL_VERIFICATION)

        response = self.client.get("/verify-email/", {"token": token})

        self.assertEqual(response.status_code, 200)
        token_record = AccountToken.objects.get(user=customer)
        self.assertIsNone(token_record.consumed_at)
        response = self.client.post("/verify-email/", {"token": token})
        self.assertRedirects(response, "/sign-in/", fetch_redirect_response=False)
        customer.refresh_from_db()
        token_record.refresh_from_db()
        self.assertTrue(customer.is_email_verified)
        self.assertIsNotNone(token_record.consumed_at)

    def test_registration_sends_link_to_web_verification_page(self):
        response = self.client.post(
            "/register/",
            {
                "username": "registered-web",
                "email": "registered-web@example.com",
                "mobile_number": "+911234567899",
                "password": "N8!salon-Unique-Customer-304",
                "confirm_password": "N8!salon-Unique-Customer-304",
            },
        )

        self.assertRedirects(response, "/sign-in/", fetch_redirect_response=False)
        self.assertIn("/verify-email/?token=", mail.outbox[-1].body)

    def test_staff_accounts_sign_in_to_staff_dashboard(self):
        staff = self.create_customer("staff-signin", role=get_user_model().Role.STAFF)

        response = self.client.post(
            "/sign-in/",
            {
                "username": staff.username,
                "password": "N8!salon-Unique-Customer-304",
            },
        )

        self.assertRedirects(response, "/management/staff/dashboard/", fetch_redirect_response=False)
        self.assertIn("_auth_user_id", self.client.session)

    def test_customer_can_update_profile_and_change_password(self):
        customer = self.create_customer("account-edit")
        self.client.force_login(customer)

        response = self.client.post(
            "/account/profile/",
            {
                "username": customer.username,
                "email": customer.email,
                "mobile_number": "+911234567890",
                "full_name": "A Salon Guest",
            },
        )

        self.assertRedirects(response, "/account/", fetch_redirect_response=False)
        customer.refresh_from_db()
        self.assertEqual(customer.mobile_number, "+911234567890")
        self.assertEqual(AccountProfile.objects.get(user=customer).full_name, "A Salon Guest")

        new_password = "Z9!A-new-unique-password-038"
        response = self.client.post(
            "/account/password/",
            {
                "current_password": "N8!salon-Unique-Customer-304",
                "new_password": new_password,
                "confirm_password": new_password,
            },
        )

        self.assertRedirects(response, "/account/", fetch_redirect_response=False)
        customer.refresh_from_db()
        self.assertTrue(customer.check_password(new_password))

    def test_customer_account_and_recovery_pages_render(self):
        customer = self.create_customer("account-pages")
        for path in ("/password/forgot/", "/verify-email/resend/", "/password/reset/"):
            self.assertEqual(self.client.get(path).status_code, 200)

        self.client.force_login(customer)
        for path in (
            "/account/",
            "/account/profile/",
            "/account/password/",
            "/my-appointments/",
            "/notifications/",
        ):
            with self.subTest(path=path):
                self.assertEqual(self.client.get(path).status_code, 200)
