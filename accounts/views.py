import json
import logging

from django.contrib.auth import authenticate, login, logout
from django.contrib.auth import get_user_model
from django.http import JsonResponse
from django.middleware.csrf import get_token
from django.utils.http import url_has_allowed_host_and_scheme
from django.views.decorators.http import require_GET, require_POST

from .models import AccountProfile, AccountToken
from .services import (
    AccountOperationError,
    change_password,
    register_customer,
    request_password_reset,
    reset_password,
    update_profile,
    verify_customer_email,
)
from .tokens import AccountEmailError, issue_account_token, send_account_token_email

User = get_user_model()

logger = logging.getLogger(__name__)


def _request_data(request):
    if request.content_type and request.content_type.startswith("multipart/form-data"):
        return request.POST.dict()
    if request.content_type and request.content_type.startswith(
        "application/x-www-form-urlencoded"
    ):
        return request.POST.dict()
    try:
        return json.loads(request.body or b"{}")
    except (json.JSONDecodeError, UnicodeDecodeError):
        return None


def _operation_error(exc):
    response = {"error": exc.message}
    if exc.errors:
        response["fields"] = exc.errors
    return JsonResponse(response, status=400)


@require_GET
def csrf_token(request):
    return JsonResponse({"csrf_token": get_token(request)})


@require_POST
def register(request):
    data = _request_data(request)
    if not isinstance(data, dict):
        return JsonResponse({"error": "A valid JSON or form body is required."}, status=400)
    try:
        user = register_customer(data)
    except AccountOperationError as exc:
        return _operation_error(exc)
    except AccountEmailError:
        logger.exception("Could not send account verification email.")
        return JsonResponse(
            {
                "error": (
                    "The account was created but the verification email could not be sent. "
                    "Please contact support."
                )
            },
            status=503,
        )
    return JsonResponse(
        {
            "message": "Registration successful. Check your email to verify the account.",
            "username": user.username,
        },
        status=201,
    )


@require_POST
def verify_email(request):
    data = _request_data(request)
    if (
        not isinstance(data, dict)
        or not isinstance(data.get("token"), str)
        or not data["token"]
    ):
        return JsonResponse({"error": "A verification token is required."}, status=400)
    if not verify_customer_email(data["token"]):
        return JsonResponse({"error": "The verification token is invalid or expired."}, status=400)
    return JsonResponse({"message": "Email verified. You can now sign in."})


@require_POST
def login_view(request):
    data = _request_data(request)
    if not isinstance(data, dict):
        return JsonResponse({"error": "A valid request body is required."}, status=400)
    if not all(
        isinstance(data.get(field), str) and data[field]
        for field in ("username", "password")
    ):
        return JsonResponse({"error": "Invalid username or password."}, status=400)
    user = authenticate(
        request,
        username=data.get("username", ""),
        password=data.get("password", ""),
    )
    if user is None:
        return JsonResponse({"error": "Invalid username or password."}, status=400)
    if not user.is_active or not user.is_email_verified:
        return JsonResponse({"error": "Invalid username or password."}, status=400)

    login(request, user)
    if user.role == user.Role.STAFF:
        destination = "/staff/dashboard/"
    elif user.role == user.Role.OWNER:
        destination = "/owner/dashboard/"
    else:
        requested = data.get("next", "")
        destination = (
            requested
            if requested
            and url_has_allowed_host_and_scheme(
                requested,
                allowed_hosts={request.get_host()},
                require_https=request.is_secure(),
            )
            else "/"
        )
    return JsonResponse({"message": "Signed in.", "redirect_to": destination})


@require_POST
def logout_view(request):
    if not request.user.is_authenticated:
        return JsonResponse({"error": "Authentication required."}, status=401)
    logout(request)
    return JsonResponse({"message": "Signed out."})


@require_POST
def forgot_password(request):
    data = _request_data(request)
    if not isinstance(data, dict) or not isinstance(data.get("email"), str) or not data["email"]:
        return JsonResponse({"error": "An email address is required."}, status=400)
    try:
        request_password_reset(data["email"])
    except AccountEmailError:
        logger.exception("Could not send password reset email.")
    return JsonResponse(
        {"message": "If an active account uses that email, reset instructions were sent."}
    )


@require_POST
def reset_password_view(request):
    data = _request_data(request)
    if (
        not isinstance(data, dict)
        or not isinstance(data.get("token"), str)
        or not data["token"]
    ):
        return JsonResponse({"error": "A valid request body is required."}, status=400)
    try:
        reset_password(data.get("token", ""), data)
    except AccountOperationError as exc:
        return _operation_error(exc)
    return JsonResponse({"message": "Password reset successfully. Sign in again."})


@require_POST
def password_change(request):
    if not request.user.is_authenticated:
        return JsonResponse({"error": "Authentication required."}, status=401)
    data = _request_data(request)
    if not isinstance(data, dict):
        return JsonResponse({"error": "A valid request body is required."}, status=400)
    try:
        change_password(request, data)
    except AccountOperationError as exc:
        return _operation_error(exc)
    return JsonResponse({"message": "Password changed successfully."})


@require_GET
def profile_view(request):
    if not request.user.is_authenticated:
        return JsonResponse({"error": "Authentication required."}, status=401)
    profile, _ = AccountProfile.objects.get_or_create(user=request.user)
    full_name = profile.full_name
    if request.user.role == User.Role.STAFF:
        staff_profile = getattr(request.user, "staff_profile", None)
        if staff_profile and staff_profile.full_name:
            full_name = staff_profile.full_name
    return JsonResponse(
        {
            "username": request.user.username,
            "email": request.user.email,
            "email_verified": request.user.is_email_verified,
            "mobile_number": request.user.mobile_number,
            "role": request.user.role,
            "full_name": full_name,
            "profile_image": profile.profile_image.url if profile.profile_image else None,
        }
    )


@require_POST
def profile_update_view(request):
    if not request.user.is_authenticated:
        return JsonResponse({"error": "Authentication required."}, status=401)
    data = _request_data(request)
    if not isinstance(data, dict):
        return JsonResponse({"error": "A valid request body is required."}, status=400)
    try:
        user = update_profile(request.user, data, request.FILES)
    except AccountOperationError as exc:
        return _operation_error(exc)
    except AccountEmailError:
        logger.exception("Could not send email verification after profile update.")
        return JsonResponse(
            {
                "error": (
                    "The email address was changed but verification could not be sent. "
                    "Use the verification resend endpoint."
                )
            },
            status=503,
        )
    return JsonResponse({"message": "Profile updated.", "email_verified": user.is_email_verified})


@require_POST
def resend_verification(request):
    data = _request_data(request)
    if not isinstance(data, dict) or not isinstance(data.get("email"), str) or not data["email"]:
        return JsonResponse({"error": "An email address is required."}, status=400)
    try:
        user = User.objects.filter(
            email__iexact=data["email"],
            is_active=True,
            is_email_verified=False,
        ).first()
        if user:
            raw_token = issue_account_token(user, AccountToken.Purpose.EMAIL_VERIFICATION)
            send_account_token_email(user, AccountToken.Purpose.EMAIL_VERIFICATION, raw_token)
    except AccountEmailError:
        logger.exception("Could not send account verification email.")
    return JsonResponse(
        {"message": "If that account needs verification, instructions were sent."}
    )
