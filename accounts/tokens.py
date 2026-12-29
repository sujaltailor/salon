import hashlib
import secrets
import smtplib
from datetime import timedelta

from django.conf import settings
from django.core.mail import send_mail
from django.urls import reverse
from django.utils import timezone
from urllib.parse import urlencode

from .models import AccountToken


TOKEN_LIFETIMES = {
    AccountToken.Purpose.EMAIL_VERIFICATION: timedelta(hours=24),
    AccountToken.Purpose.PASSWORD_RESET: timedelta(hours=1),
}


class AccountEmailError(Exception):
    pass


def _digest(raw_token):
    return hashlib.sha256(raw_token.encode("utf-8")).hexdigest()


def issue_account_token(user, purpose):
    raw_token = secrets.token_urlsafe(32)
    now = timezone.now()
    AccountToken.objects.filter(
        user=user,
        purpose=purpose,
        consumed_at__isnull=True,
    ).update(consumed_at=now)
    AccountToken.objects.create(
        user=user,
        purpose=purpose,
        token_hash=_digest(raw_token),
        expires_at=now + TOKEN_LIFETIMES[purpose],
    )
    return raw_token


def consume_account_token(raw_token, purpose):
    if not raw_token:
        return None
    token_digest = _digest(raw_token)
    now = timezone.now()
    token = (
        AccountToken.objects.select_for_update()
        .select_related("user")
        .filter(
            token_hash=token_digest,
            purpose=purpose,
            consumed_at__isnull=True,
            expires_at__gt=now,
        )
        .first()
    )
    if token is None:
        return None
    updated = AccountToken.objects.filter(
        pk=token.pk,
        consumed_at__isnull=True,
    ).update(consumed_at=now)
    if updated != 1:
        return None
    return token.user


def find_account_token_user(raw_token, purpose):
    if not raw_token:
        return None
    return (
        AccountToken.objects.select_related("user")
        .filter(
            token_hash=_digest(raw_token),
            purpose=purpose,
            consumed_at__isnull=True,
            expires_at__gt=timezone.now(),
        )
        .values_list("user", flat=True)
        .first()
    )


def send_account_token_email(user, purpose, raw_token):
    if purpose == AccountToken.Purpose.EMAIL_VERIFICATION:
        subject = "Verify your THE SALON account"
        path = reverse("web-email-verification")
        instructions = "Complete email verification"
    else:
        subject = "Reset your THE SALON password"
        path = reverse("web-password-reset")
        instructions = "Choose a new password"
    url = f"{settings.SITE_URL}{path}?{urlencode({'token': raw_token})}"
    message = (
        f"{instructions} using this secure link:\n\n{url}\n\n"
        f"The token expires soon. If the link cannot be opened, use this token:\n\n{raw_token}"
    )

    try:
        return send_mail(
            subject,
            message,
            settings.DEFAULT_FROM_EMAIL,
            [user.email],
            fail_silently=False,
        )
    except (OSError, smtplib.SMTPException, ValueError) as exc:
        raise AccountEmailError("Could not send account email.") from exc
