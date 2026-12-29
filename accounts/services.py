import logging

from django.contrib.auth import get_user_model, update_session_auth_hash
from django.db import IntegrityError, transaction
from django.utils import timezone

from .forms import (
    CustomerRegistrationForm,
    PasswordChangeForm,
    PasswordResetForm,
    ProfileUpdateForm,
)
from .models import AccountProfile, AccountToken
from .tokens import (
    AccountEmailError,
    consume_account_token,
    find_account_token_user,
    issue_account_token,
    send_account_token_email,
)

logger = logging.getLogger(__name__)
User = get_user_model()


class AccountOperationError(Exception):
    def __init__(self, message, errors=None):
        self.message = message
        self.errors = errors or {}
        super().__init__(message)


def register_customer(data):
    form = CustomerRegistrationForm(data)
    if not form.is_valid():
        raise AccountOperationError("Registration details are invalid.", form.errors.get_json_data())
    cleaned = form.cleaned_data

    try:
        with transaction.atomic():
            user = User.objects.create_user(
                username=cleaned["username"],
                email=cleaned["email"],
                mobile_number=cleaned["mobile_number"],
                password=cleaned["password"],
                role=User.Role.CUSTOMER,
                is_active=True,
                is_email_verified=False,
            )
            AccountProfile.objects.create(user=user)
            raw_token = issue_account_token(
                user,
                AccountToken.Purpose.EMAIL_VERIFICATION,
            )
    except IntegrityError as exc:
        logger.info("Customer registration encountered a uniqueness conflict.")
        raise AccountOperationError(
            "Registration details conflict with an existing account."
        ) from exc

    send_account_token_email(user, AccountToken.Purpose.EMAIL_VERIFICATION, raw_token)
    return user


def verify_customer_email(raw_token):
    with transaction.atomic():
        user = consume_account_token(
            raw_token,
            AccountToken.Purpose.EMAIL_VERIFICATION,
        )
        if user is None or not user.is_active:
            return False
        User.objects.filter(pk=user.pk).update(is_email_verified=True)
        return True


def request_password_reset(email):
    user = User.objects.filter(email__iexact=email, is_active=True).first()
    if user is None:
        return
    with transaction.atomic():
        raw_token = issue_account_token(user, AccountToken.Purpose.PASSWORD_RESET)
    send_account_token_email(user, AccountToken.Purpose.PASSWORD_RESET, raw_token)


def reset_password(raw_token, data):
    user_id = find_account_token_user(raw_token, AccountToken.Purpose.PASSWORD_RESET)
    if user_id is None:
        raise AccountOperationError("The password reset token is invalid or expired.")
    user = User.objects.get(pk=user_id)
    form = PasswordResetForm(data, user=user)
    if not form.is_valid():
        raise AccountOperationError("Password details are invalid.", form.errors.get_json_data())

    with transaction.atomic():
        consumed_user = consume_account_token(raw_token, AccountToken.Purpose.PASSWORD_RESET)
        if consumed_user is None or not consumed_user.is_active or consumed_user.pk != user.pk:
            raise AccountOperationError("The password reset token is invalid or expired.")
        user.set_password(form.cleaned_data["new_password"])
        user.save(update_fields=["password", "updated_at"])
        AccountToken.objects.filter(
            user=user,
            purpose=AccountToken.Purpose.PASSWORD_RESET,
            consumed_at__isnull=True,
        ).update(consumed_at=timezone.now())
    return user


def change_password(request, data):
    form = PasswordChangeForm(data, user=request.user)
    if not form.is_valid():
        raise AccountOperationError("Password details are invalid.", form.errors.get_json_data())

    request.user.set_password(form.cleaned_data["new_password"])
    request.user.save(update_fields=["password", "updated_at"])
    AccountToken.objects.filter(
        user=request.user,
        purpose=AccountToken.Purpose.PASSWORD_RESET,
        consumed_at__isnull=True,
    ).update(consumed_at=timezone.now())
    update_session_auth_hash(request, request.user)
    return request.user


def update_profile(user, data, files):
    form = ProfileUpdateForm(data, user=user, files=files)
    if not form.is_valid():
        raise AccountOperationError("Profile details are invalid.", form.errors.get_json_data())

    cleaned = form.cleaned_data
    changed_email = bool(cleaned.get("email") and cleaned["email"] != user.email)
    try:
        with transaction.atomic():
            if "username" in data and cleaned.get("username"):
                user.username = cleaned["username"]
            if "mobile_number" in data:
                user.mobile_number = cleaned.get("mobile_number", "")
            if changed_email:
                user.email = cleaned["email"]
                user.is_email_verified = False
            user.save()

            profile, _ = AccountProfile.objects.get_or_create(user=user)
            if "full_name" in data:
                profile.full_name = cleaned["full_name"]
            if cleaned.get("profile_image"):
                profile.profile_image = cleaned["profile_image"]
            profile.save()
            if user.role == User.Role.STAFF and "full_name" in data:
                from team.models import StaffProfile

                StaffProfile.objects.filter(user=user).update(
                    full_name=cleaned["full_name"],
                    updated_at=timezone.now(),
                )
            raw_token = None
            if changed_email:
                raw_token = issue_account_token(
                    user,
                    AccountToken.Purpose.EMAIL_VERIFICATION,
                )
    except IntegrityError as exc:
        raise AccountOperationError(
            "Profile details conflict with an existing account."
        ) from exc

    if raw_token:
        send_account_token_email(user, AccountToken.Purpose.EMAIL_VERIFICATION, raw_token)
    return user
