import json

from django.http import JsonResponse
from django.views.decorators.http import require_GET, require_POST

from accounts.permissions import is_owner, is_staff_member

from .services import (
    StaffOperationError,
    convert_customer_to_staff,
    create_staff,
    set_staff_active,
    set_staff_leave,
)
from .models import StaffProfile


def _data(request):
    try:
        return json.loads(request.body or b"{}")
    except (json.JSONDecodeError, UnicodeDecodeError):
        return None


def _owner_or_forbidden(request):
    if not request.user.is_authenticated:
        return JsonResponse({"error": "Authentication required."}, status=401)
    if not is_owner(request.user):
        return JsonResponse({"error": "Owner permission is required."}, status=403)
    return None


def _error(exc):
    return JsonResponse({"error": str(exc)}, status=400)


@require_GET
def staff_me(request):
    if not request.user.is_authenticated:
        return JsonResponse({"error": "Authentication required."}, status=401)
    if not is_staff_member(request.user):
        return JsonResponse({"error": "Staff permission is required."}, status=403)
    try:
        profile = (
            StaffProfile.objects.select_related("user")
            .prefetch_related("staff_specialties__specialty", "availability")
            .get(user=request.user)
        )
    except StaffProfile.DoesNotExist:
        return JsonResponse({"error": "Staff profile not found."}, status=404)
    return JsonResponse(
        {
            "staff_id": profile.pk,
            "full_name": profile.full_name,
            "phone_number": profile.phone_number or profile.user.mobile_number,
            "is_active": profile.is_active,
            "is_on_leave": profile.is_on_leave,
            "date_joined": profile.date_joined.isoformat(),
            "specialties": [
                assignment.specialty.name for assignment in profile.staff_specialties.all()
            ],
            "availability": [
                {
                    "weekday": availability.get_weekday_display(),
                    "start_time": availability.start_time.isoformat(),
                    "end_time": availability.end_time.isoformat(),
                    "break_start": (
                        availability.break_start.isoformat()
                        if availability.break_start
                        else None
                    ),
                    "break_end": (
                        availability.break_end.isoformat()
                        if availability.break_end
                        else None
                    ),
                    "is_active": availability.is_active,
                }
                for availability in profile.availability.all()
            ],
        }
    )


@require_POST
def staff_collection(request):
    denied = _owner_or_forbidden(request)
    if denied:
        return denied
    data = _data(request)
    if not isinstance(data, dict):
        return JsonResponse({"error": "A valid JSON request body is required."}, status=400)
    try:
        profile = create_staff(request.user, data)
    except StaffOperationError as exc:
        return _error(exc)
    return JsonResponse({"staff_id": profile.pk, "username": profile.user.username}, status=201)


@require_POST
def staff_conversion(request, user_id):
    denied = _owner_or_forbidden(request)
    if denied:
        return denied
    data = _data(request)
    if not isinstance(data, dict):
        return JsonResponse({"error": "A valid JSON request body is required."}, status=400)
    try:
        profile = convert_customer_to_staff(request.user, user_id, data)
    except StaffOperationError as exc:
        return _error(exc)
    return JsonResponse({"staff_id": profile.pk, "username": profile.user.username})


@require_POST
def staff_active(request, user_id):
    denied = _owner_or_forbidden(request)
    if denied:
        return denied
    data = _data(request)
    if not isinstance(data, dict) or not isinstance(data.get("is_active"), bool):
        return JsonResponse({"error": "is_active must be a boolean."}, status=400)
    try:
        profile = set_staff_active(request.user, user_id, data["is_active"])
    except StaffOperationError as exc:
        return _error(exc)
    return JsonResponse({"staff_id": profile.pk, "is_active": profile.is_active})


@require_POST
def staff_leave(request, user_id):
    if not request.user.is_authenticated:
        return JsonResponse({"error": "Authentication required."}, status=401)
    data = _data(request)
    if not isinstance(data, dict) or not isinstance(data.get("is_on_leave"), bool):
        return JsonResponse({"error": "is_on_leave must be a boolean."}, status=400)
    try:
        profile = set_staff_leave(request.user, user_id, data["is_on_leave"])
    except StaffOperationError as exc:
        return _error(exc)
    return JsonResponse({"staff_id": profile.pk, "is_on_leave": profile.is_on_leave})
