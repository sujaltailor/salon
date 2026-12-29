import json

from django.http import JsonResponse
from django.views.decorators.http import require_GET, require_POST

from accounts.models import User

from .services import (
    AppointmentOperationError,
    AppointmentPermissionError,
    PaymentOperationError,
    create_booking,
    schedule_options,
    submit_payment,
    transition_appointment,
    verify_payment,
    visible_appointments,
    cancel_appointment,
)


def _data(request):
    if request.content_type and request.content_type.startswith(
        ("multipart/form-data", "application/x-www-form-urlencoded")
    ):
        return request.POST.dict()
    try:
        return json.loads(request.body or b"{}")
    except (json.JSONDecodeError, UnicodeDecodeError):
        return None


def _login_required(request):
    if not request.user.is_authenticated:
        return JsonResponse({"error": "Authentication required."}, status=401)
    if not request.user.is_active:
        return JsonResponse({"error": "Account inactive."}, status=403)
    return None


def _serialize_schedule(options):
    return [
        {
            "start": option["start"].isoformat(),
            "end": option["end"].isoformat(),
            "waiting_minutes": option["waiting_minutes"],
            "services": [
                {
                    **{key: value for key, value in item.items() if key not in {"start", "end"}},
                    "start": item["start"].isoformat(),
                    "end": item["end"].isoformat(),
                }
                for item in option["services"]
            ],
        }
        for option in options
    ]


@require_POST
def scheduling_options(request):
    denied = _login_required(request)
    if denied:
        return denied
    if request.user.role != User.Role.CUSTOMER or not request.user.is_email_verified:
        return JsonResponse({"error": "Verified customers can request booking schedules."}, status=403)
    data = _data(request)
    if not isinstance(data, dict) or not isinstance(data.get("service_ids"), list):
        return JsonResponse({"error": "service_ids and appointment_date are required."}, status=400)
    preferred = data.get("preferred_staff", {})
    if not isinstance(preferred, dict):
        return JsonResponse({"error": "preferred_staff must map service positions to staff IDs."}, status=400)
    try:
        preferred = {int(position): int(staff_id) for position, staff_id in preferred.items()}
        options = schedule_options(
            data["service_ids"],
            data.get("appointment_date", ""),
            preferred_staff=preferred,
            not_before=data.get("not_before"),
        )
    except (AppointmentOperationError, TypeError, ValueError) as exc:
        return JsonResponse({"error": str(exc)}, status=400)
    return JsonResponse(
        {"options": _serialize_schedule(options), "available": bool(options)}
    )


@require_POST
def create_appointment(request):
    denied = _login_required(request)
    if denied:
        return denied
    data = _data(request)
    if not isinstance(data, dict):
        return JsonResponse({"error": "A valid JSON request body is required."}, status=400)
    try:
        appointment = create_booking(
            request.user,
            data.get("service_ids", []),
            data.get("appointment_date", ""),
            schedule=data.get("schedule"),
            offer_id=data.get("offer_id"),
            combo_id=data.get("combo_id"),
        )
    except AppointmentPermissionError as exc:
        return JsonResponse({"error": str(exc)}, status=403)
    except (AppointmentOperationError, TypeError, ValueError) as exc:
        return JsonResponse({"error": str(exc)}, status=400)
    return JsonResponse(
        {
            "booking_id": str(appointment.booking_id),
            "status": appointment.status,
            "total_amount": str(appointment.total_amount),
            "total_duration_minutes": appointment.total_duration_minutes,
        },
        status=201,
    )


@require_POST
def appointment_status(request, appointment_id):
    denied = _login_required(request)
    if denied:
        return denied
    data = _data(request)
    if not isinstance(data, dict):
        return JsonResponse({"error": "A valid JSON request body is required."}, status=400)
    try:
        appointment = transition_appointment(
            request.user,
            appointment_id,
            data.get("status", ""),
            data.get("reason", ""),
        )
    except AppointmentPermissionError as exc:
        return JsonResponse({"error": str(exc)}, status=403)
    except AppointmentOperationError as exc:
        return JsonResponse({"error": str(exc)}, status=400)
    return JsonResponse({"booking_id": str(appointment.booking_id), "status": appointment.status})


@require_POST
def appointment_cancel(request, appointment_id):
    denied = _login_required(request)
    if denied:
        return denied
    data = _data(request)
    if not isinstance(data, dict):
        return JsonResponse({"error": "A valid JSON request body is required."}, status=400)
    try:
        appointment = cancel_appointment(
            request.user,
            appointment_id,
            data.get("reason", ""),
        )
    except AppointmentPermissionError as exc:
        return JsonResponse({"error": str(exc)}, status=403)
    except AppointmentOperationError as exc:
        return JsonResponse({"error": str(exc)}, status=400)
    return JsonResponse({"booking_id": str(appointment.booking_id), "status": appointment.status})


@require_POST
def payment_submit(request, appointment_id):
    denied = _login_required(request)
    if denied:
        return denied
    data = _data(request)
    if not isinstance(data, dict):
        return JsonResponse({"error": "A valid JSON request body is required."}, status=400)
    try:
        payment = submit_payment(
            request.user,
            appointment_id,
            data.get("method", ""),
            utr=data.get("utr", ""),
            proof=request.FILES.get("proof"),
        )
    except AppointmentPermissionError as exc:
        return JsonResponse({"error": str(exc)}, status=403)
    except PaymentOperationError as exc:
        return JsonResponse({"error": str(exc)}, status=400)
    return JsonResponse(
        {"payment_id": payment.pk, "amount": str(payment.amount), "status": payment.status},
        status=201,
    )


@require_POST
def payment_verify(request, payment_id):
    denied = _login_required(request)
    if denied:
        return denied
    try:
        payment = verify_payment(request.user, payment_id)
    except AppointmentPermissionError as exc:
        return JsonResponse({"error": str(exc)}, status=403)
    except PaymentOperationError as exc:
        return JsonResponse({"error": str(exc)}, status=400)
    return JsonResponse(
        {
            "payment_id": payment.pk,
            "status": payment.status,
            "verified_by": payment.verified_by_id,
            "verified_at": payment.verified_at.isoformat(),
        }
    )


@require_GET
def my_appointments(request):
    denied = _login_required(request)
    if denied:
        return denied
    appointments = (
        visible_appointments(request.user)
        .select_related("customer")
        .prefetch_related("appointment_services__assigned_staff")
        .order_by("-appointment_date", "-created_at")
    )
    return JsonResponse(
        {
            "appointments": [
                {
                    "booking_id": str(item.booking_id),
                    "appointment_date": item.appointment_date.isoformat(),
                    "status": item.status,
                    "total_amount": str(item.total_amount),
                    "customer": {
                        "name": (
                            getattr(getattr(item.customer, "profile", None), "full_name", "")
                            or item.customer.get_full_name()
                            or item.customer.username
                        ),
                        "mobile_number": item.customer.mobile_number,
                    },
                }
                for item in appointments
            ]
        }
    )
