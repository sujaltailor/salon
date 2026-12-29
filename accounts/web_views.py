import logging

from django import forms
from django.contrib import messages
from django.contrib.auth import login, logout
from django.contrib.auth.forms import AuthenticationForm
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.shortcuts import redirect, render
from django.urls import reverse
from django.utils.http import url_has_allowed_host_and_scheme
from django.views.decorators.http import require_http_methods, require_POST

from appointments.models import Appointment

from .forms import (
    CustomerRegistrationForm,
    PasswordChangeForm,
    PasswordResetForm,
    ProfileUpdateForm,
)
from .models import AccountProfile, AccountToken, User
from .services import (
    AccountOperationError,
    change_password,
    register_customer,
    request_password_reset,
    reset_password,
    update_profile,
    verify_customer_email,
)
from .tokens import (
    AccountEmailError,
    find_account_token_user,
    issue_account_token,
    send_account_token_email,
)

logger = logging.getLogger(__name__)


class EmailForm(forms.Form):
    email = forms.EmailField()


def _safe_next(request, fallback):
    candidate = request.POST.get("next") or request.GET.get("next")
    if candidate and url_has_allowed_host_and_scheme(
        candidate,
        allowed_hosts={request.get_host()},
        require_https=request.is_secure(),
    ):
        return candidate
    return fallback


def _customer_only(request):
    if (
        not request.user.is_authenticated
        or not request.user.is_active
        or request.user.role != User.Role.CUSTOMER
        or not request.user.is_email_verified
    ):
        raise PermissionDenied


@require_http_methods(["GET", "POST"])
def sign_in(request):
    next_url = _safe_next(request, "")
    form = AuthenticationForm(request, data=request.POST or None)
    if request.method == "POST" and form.is_valid():
        user = form.get_user()
        if not user.is_email_verified:
            form.add_error(None, "Verify your email address before signing in.")
        else:
            login(request, user)
            if user.role == User.Role.STAFF:
                fallback = reverse("staff-dashboard")
            elif user.role == User.Role.OWNER:
                fallback = reverse("owner-dashboard")
            else:
                fallback = (
                    reverse("booking-preferences")
                    if request.session.get("salon_booking_cart", {}).get("service_ids")
                    or request.session.get("salon_booking_cart", {}).get("combo_id")
                    else reverse("account-home")
                )
            return redirect(_safe_next(request, fallback))
    return render(request, "accounts/sign_in.html", {"form": form, "next": next_url})


@require_http_methods(["GET", "POST"])
def register(request):
    form = CustomerRegistrationForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        try:
            register_customer(request.POST)
        except AccountOperationError as exc:
            for field, errors in exc.errors.items():
                for error in errors:
                    form.add_error(field if field in form.fields else None, error["message"])
            if not exc.errors:
                form.add_error(None, exc.message)
        except AccountEmailError:
            logger.exception("Could not send customer verification email after registration.")
            messages.warning(
                request,
                "Your account was created, but the verification email could not be sent. "
                "Use the resend link to try again.",
            )
            return redirect("account-sign-in")
        else:
            messages.success(
                request,
                "Your account is ready. Check your email for the verification link.",
            )
            return redirect("account-sign-in")
    return render(request, "accounts/register.html", {"form": form})


@require_http_methods(["GET", "POST"])
def email_verification(request):
    token = request.POST.get("token", "") if request.method == "POST" else request.GET.get("token", "")
    if request.method == "POST":
        if verify_customer_email(token):
            messages.success(request, "Your email is verified. You can now sign in.")
            return redirect("account-sign-in")
        messages.error(request, "That verification link is invalid or has expired.")
    return render(request, "accounts/verify_email.html", {"token": token})


@require_http_methods(["GET", "POST"])
def resend_email_verification(request):
    form = EmailForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        user = User.objects.filter(
            email__iexact=form.cleaned_data["email"],
            is_active=True,
            is_email_verified=False,
            role=User.Role.CUSTOMER,
        ).first()
        try:
            if user:
                token = issue_account_token(user, AccountToken.Purpose.EMAIL_VERIFICATION)
                send_account_token_email(user, AccountToken.Purpose.EMAIL_VERIFICATION, token)
        except AccountEmailError:
            logger.exception("Could not send customer email verification message.")
            messages.error(request, "We could not send the message. Please try again later.")
        else:
            messages.success(
                request,
                "If the account needs verification, a new link has been sent.",
            )
            return redirect("account-sign-in")
    return render(request, "accounts/resend_verification.html", {"form": form})


@require_http_methods(["GET", "POST"])
def forgot_password(request):
    form = EmailForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        try:
            request_password_reset(form.cleaned_data["email"])
        except AccountEmailError:
            logger.exception("Could not send customer password reset email.")
            messages.error(request, "We could not send the message. Please try again later.")
        else:
            messages.success(
                request,
                "If an account matches that email, password reset instructions have been sent.",
            )
            return redirect("account-sign-in")
    return render(request, "accounts/forgot_password.html", {"form": form})


@require_http_methods(["GET", "POST"])
def password_reset(request):
    token = request.POST.get("token", "") if request.method == "POST" else request.GET.get("token", "")
    user_id = find_account_token_user(token, AccountToken.Purpose.PASSWORD_RESET)
    user = User.objects.filter(pk=user_id).first() if user_id else None
    form = PasswordResetForm(request.POST or None, user=user) if user else None
    if request.method == "POST":
        if not user or not form or not form.is_valid():
            messages.error(request, "That reset link is invalid or expired, or the password is invalid.")
        else:
            try:
                reset_password(token, request.POST)
            except AccountOperationError as exc:
                for errors in exc.errors.values():
                    for error in errors:
                        form.add_error(None, error["message"])
                if not exc.errors:
                    messages.error(request, exc.message)
            else:
                messages.success(request, "Your password has been updated. Sign in to continue.")
                return redirect("account-sign-in")
    return render(
        request,
        "accounts/password_reset.html",
        {"form": form, "token": token, "valid_token": user is not None},
    )


@require_POST
def sign_out(request):
    cart = request.session.get("salon_booking_cart")
    logout(request)
    if cart:
        request.session["salon_booking_cart"] = cart
    messages.success(request, "You have signed out.")
    return redirect("home")


@login_required(login_url="account-sign-in")
@require_http_methods(["GET"])
def account_home(request):
    _customer_only(request)
    appointments = (
        Appointment.objects.filter(customer=request.user)
        .order_by("-appointment_date", "-created_at")[:3]
    )
    return render(
        request,
        "accounts/account.html",
        {"recent_appointments": appointments},
    )


@login_required(login_url="account-sign-in")
@require_http_methods(["GET", "POST"])
def profile_edit(request):
    _customer_only(request)
    profile, _ = AccountProfile.objects.get_or_create(user=request.user)
    form = ProfileUpdateForm(
        request.POST or None,
        request.FILES or None,
        user=request.user,
        initial={
            "username": request.user.username,
            "email": request.user.email,
            "mobile_number": request.user.mobile_number,
            "full_name": profile.full_name,
        },
    )
    if request.method == "POST" and form.is_valid():
        try:
            user = update_profile(request.user, request.POST, request.FILES)
        except AccountOperationError as exc:
            for errors in exc.errors.values():
                for error in errors:
                    form.add_error(None, error["message"])
            if not exc.errors:
                messages.error(request, exc.message)
        except AccountEmailError:
            logger.exception("Could not send verification email after customer profile update.")
            messages.error(
                request,
                "Your profile was updated, but we could not send the email verification link.",
            )
            if not request.user.is_email_verified:
                cart = request.session.get("salon_booking_cart")
                logout(request)
                if cart:
                    request.session["salon_booking_cart"] = cart
                return redirect("account-sign-in")
        else:
            if not user.is_email_verified:
                messages.success(
                    request,
                    "Profile updated. Verify the new email address before signing in again.",
                )
                cart = request.session.get("salon_booking_cart")
                logout(request)
                if cart:
                    request.session["salon_booking_cart"] = cart
                return redirect("account-sign-in")
            messages.success(request, "Your profile has been updated.")
            return redirect("account-home")
    return render(request, "accounts/profile_edit.html", {"form": form, "profile": profile})


@login_required(login_url="account-sign-in")
@require_http_methods(["GET", "POST"])
def password_change(request):
    _customer_only(request)
    form = PasswordChangeForm(request.POST or None, user=request.user)
    if request.method == "POST" and form.is_valid():
        try:
            change_password(request, request.POST)
        except AccountOperationError as exc:
            for errors in exc.errors.values():
                for error in errors:
                    form.add_error(None, error["message"])
            if not exc.errors:
                messages.error(request, exc.message)
        else:
            messages.success(request, "Your password has been changed.")
            return redirect("account-home")
    return render(request, "accounts/password_change.html", {"form": form})
