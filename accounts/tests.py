import json
from datetime import timedelta

from django.contrib.auth import get_user_model
from django.core import mail
from django.test import Client, TestCase, override_settings
from django.utils import timezone

from .models import AccountProfile, AccountToken
from .tokens import issue_account_token


class UserModelTests(TestCase):
    def test_custom_user_uses_username_and_hashes_password(self):
        user_model = get_user_model()
        user = user_model.objects.create_user(
            username="salon-customer",
            email="customer@example.com",
            password="secure-test-password",
        )

        self.assertEqual(user_model.USERNAME_FIELD, "username")
        self.assertTrue(user.check_password("secure-test-password"))
        self.assertEqual(user.role, user_model.Role.CUSTOMER)
        self.assertFalse(user.is_email_verified)


@override_settings(
    EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend",
    PASSWORD_HASHERS=["django.contrib.auth.hashers.MD5PasswordHasher"],
)
class AuthenticationFlowTests(TestCase):
    registration = {
        "username": "new-customer",
        "email": "new-customer@example.com",
        "mobile_number": "+911234567890",
        "password": "N8!salon-Unique-Customer-304",
        "confirm_password": "N8!salon-Unique-Customer-304",
        "role": "OWNER",
    }

    def setUp(self):
        mail.outbox.clear()

    def post_json(self, path, data, client=None):
        return (client or self.client).post(
            path,
            data=json.dumps(data),
            content_type="application/json",
        )

    def test_registration_creates_unverified_customer_and_verification_is_single_use(self):
        response = self.post_json("/auth/register/", self.registration)

        self.assertEqual(response.status_code, 201)
        user = get_user_model().objects.get(username="new-customer")
        self.assertEqual(user.role, get_user_model().Role.CUSTOMER)
        self.assertFalse(user.is_email_verified)
        self.assertTrue(user.check_password(self.registration["password"]))
        self.assertTrue(AccountProfile.objects.filter(user=user).exists())
        self.assertEqual(len(mail.outbox), 1)

        raw_token = mail.outbox[0].body.rsplit("\n", 1)[-1]
        self.assertEqual(
            self.post_json("/auth/verify-email/", {"token": raw_token}).status_code,
            200,
        )
        user.refresh_from_db()
        self.assertTrue(user.is_email_verified)
        self.assertEqual(
            self.post_json("/auth/verify-email/", {"token": raw_token}).status_code,
            400,
        )

    def test_registration_rejects_duplicate_email_and_mobile_number(self):
        user_model = get_user_model()
        user_model.objects.create_user(
            username="existing-mobile",
            email="existing-mobile@example.com",
            mobile_number=self.registration["mobile_number"],
            password=self.registration["password"],
        )
        response = self.post_json("/auth/register/", self.registration)

        self.assertEqual(response.status_code, 400)
        self.assertFalse(user_model.objects.filter(username="new-customer").exists())

    def test_unverified_and_inactive_accounts_cannot_login(self):
        user = get_user_model().objects.create_user(
            username="unverified",
            email="unverified@example.com",
            password=self.registration["password"],
        )
        response = self.post_json(
            "/auth/login/",
            {"username": user.username, "password": self.registration["password"]},
        )
        self.assertEqual(response.status_code, 400)
        self.assertNotIn("_auth_user_id", self.client.session)

        user.is_email_verified = True
        user.is_active = False
        user.save()
        response = self.post_json(
            "/auth/login/",
            {"username": user.username, "password": self.registration["password"]},
        )
        self.assertEqual(response.status_code, 400)

    def test_login_rotates_session_and_logout_is_post_only(self):
        user = get_user_model().objects.create_user(
            username="verified",
            email="verified@example.com",
            password=self.registration["password"],
            is_email_verified=True,
        )
        before = self.client.session.session_key
        response = self.post_json(
            "/auth/login/",
            {"username": user.username, "password": self.registration["password"]},
        )
        self.assertEqual(response.status_code, 200)
        self.assertNotEqual(self.client.session.session_key, before)
        self.assertEqual(self.client.get("/auth/logout/").status_code, 405)
        self.assertEqual(self.client.post("/auth/logout/").status_code, 200)
        self.assertNotIn("_auth_user_id", self.client.session)

    def test_password_reset_is_private_single_use_and_updates_password_hash(self):
        user = get_user_model().objects.create_user(
            username="reset-user",
            email="reset@example.com",
            password=self.registration["password"],
            is_email_verified=True,
        )
        known = self.post_json("/auth/password/forgot/", {"email": user.email})
        unknown = self.post_json("/auth/password/forgot/", {"email": "missing@example.com"})
        self.assertEqual(known.status_code, unknown.status_code)
        self.assertEqual(known.json(), unknown.json())
        reset_token = mail.outbox[0].body.rsplit("\n", 1)[-1]
        new_password = "Z9!A-new-unique-password-038"
        payload = {
            "token": reset_token,
            "new_password": new_password,
            "confirm_password": new_password,
        }
        self.assertEqual(self.post_json("/auth/password/reset/", payload).status_code, 200)
        user.refresh_from_db()
        self.assertTrue(user.check_password(new_password))
        self.assertEqual(self.post_json("/auth/password/reset/", payload).status_code, 400)

    def test_invalid_new_password_does_not_consume_reset_token(self):
        user = get_user_model().objects.create_user(
            username="retry-reset",
            email="retry@example.com",
            password=self.registration["password"],
        )
        raw_token = issue_account_token(user, AccountToken.Purpose.PASSWORD_RESET)
        invalid = {
            "token": raw_token,
            "new_password": "123",
            "confirm_password": "123",
        }
        self.assertEqual(self.post_json("/auth/password/reset/", invalid).status_code, 400)
        self.assertIsNone(AccountToken.objects.get(token_hash__isnull=False).consumed_at)
        valid_password = "Z9!A-new-unique-password-038"
        valid = {
            "token": raw_token,
            "new_password": valid_password,
            "confirm_password": valid_password,
        }
        self.assertEqual(self.post_json("/auth/password/reset/", valid).status_code, 200)

    def test_expired_password_reset_token_is_rejected(self):
        user = get_user_model().objects.create_user(
            username="expired-reset",
            email="expired@example.com",
            password=self.registration["password"],
        )
        raw_token = issue_account_token(user, AccountToken.Purpose.PASSWORD_RESET)
        AccountToken.objects.filter(user=user).update(
            expires_at=timezone.now() - timedelta(days=1)
        )
        response = self.post_json(
            "/auth/password/reset/",
            {
                "token": raw_token,
                "new_password": "Z9!A-new-unique-password-038",
                "confirm_password": "Z9!A-new-unique-password-038",
            },
        )
        self.assertEqual(response.status_code, 400)

    def test_profile_update_does_not_allow_role_change_and_reverifies_email(self):
        user = get_user_model().objects.create_user(
            username="profile-user",
            email="profile@example.com",
            password=self.registration["password"],
            is_email_verified=True,
        )
        self.client.force_login(user)
        response = self.post_json(
            "/auth/profile/update/",
            {
                "username": "profile-renamed",
                "email": "new-profile@example.com",
                "mobile_number": "+911234567891",
                "full_name": "A Salon Customer",
                "role": "OWNER",
            },
        )
        self.assertEqual(response.status_code, 200)
        user.refresh_from_db()
        self.assertEqual(user.role, get_user_model().Role.CUSTOMER)
        self.assertFalse(user.is_email_verified)
        self.assertEqual(user.email, "new-profile@example.com")
        self.assertEqual(user.profile.full_name, "A Salon Customer")
        self.assertEqual(len(mail.outbox), 1)
        self.assertEqual(self.client.get("/auth/profile/").status_code, 401)

    def test_password_change_checks_current_password_and_invalidates_other_sessions(self):
        user = get_user_model().objects.create_user(
            username="change-password",
            email="change-password@example.com",
            password=self.registration["password"],
            is_email_verified=True,
        )
        other_client = Client()
        other_client.force_login(user)
        self.client.force_login(user)
        new_password = "Z9!A-new-unique-password-038"
        response = self.post_json(
            "/auth/password/change/",
            {
                "current_password": "incorrect",
                "new_password": new_password,
                "confirm_password": new_password,
            },
        )
        self.assertEqual(response.status_code, 400)
        response = self.post_json(
            "/auth/password/change/",
            {
                "current_password": self.registration["password"],
                "new_password": new_password,
                "confirm_password": new_password,
            },
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(self.client.get("/auth/profile/").status_code, 200)
        self.assertEqual(other_client.get("/auth/profile/").status_code, 401)

    def test_csrf_middleware_protects_session_authentication_posts(self):
        csrf_client = Client(enforce_csrf_checks=True)
        response = csrf_client.post(
            "/auth/register/",
            data=json.dumps(self.registration),
            content_type="application/json",
        )
        self.assertEqual(response.status_code, 403)
        token = csrf_client.get("/auth/csrf/").json()["csrf_token"]
        response = csrf_client.post(
            "/auth/register/",
            data=json.dumps(self.registration),
            content_type="application/json",
            HTTP_X_CSRFTOKEN=token,
        )
        self.assertEqual(response.status_code, 201)
