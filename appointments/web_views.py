from datetime import date
from decimal import Decimal

from django import forms
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_GET, require_POST

from accounts.models import User
from catalog.models import ComboPackage, Offer, Service
from catalog.pricing import PricingError, price_booking
from core.models import Notification
from team.services import staff_for_service

from .models import Appointment, Payment
from .services import (
    AppointmentOperationError,
    AppointmentPermissionError,
    PaymentOperationError,
    can_cancel_appointment,
    cancel_appointment,
    create_booking,
    schedule_options,
    submit_payment,
)

CART_KEY = "salon_booking_cart"


def _require_customer(user):
    if (
        not user.is_authenticated
        or not user.is_active
        or user.role != User.Role.CUSTOMER
        or not user.is_email_verified
    ):
        raise PermissionDenied


def _cart_data(request):
    original = request.session.get(CART_KEY)
    if not isinstance(original, dict):
        original = {}
    service_ids = original.get("service_ids", [])
    if not isinstance(service_ids, list):
        service_ids = []
    cleaned_ids = []
    for service_id in service_ids:
        if isinstance(service_id, int) and not isinstance(service_id, bool) and service_id > 0:
            if service_id not in cleaned_ids:
                cleaned_ids.append(service_id)
    cart = {"service_ids": cleaned_ids}
    raw_combo_id = original.get("combo_id")
    if isinstance(raw_combo_id, int) and not isinstance(raw_combo_id, bool) and raw_combo_id > 0:
        cart["combo_id"] = raw_combo_id
    if isinstance(original.get("appointment_date"), str):
        cart["appointment_date"] = original["appointment_date"]
    if isinstance(original.get("preferred_staff"), dict):
        cart["preferred_staff"] = original["preferred_staff"]
    if isinstance(original.get("selected_schedule"), list):
        cart["selected_schedule"] = original["selected_schedule"]
    raw_offer_id = original.get("offer_id")
    if isinstance(raw_offer_id, int) and not isinstance(raw_offer_id, bool) and raw_offer_id > 0:
        cart["offer_id"] = raw_offer_id
    if not cart.get("combo_id"):
        cart.pop("combo_id", None)
    request.session[CART_KEY] = cart
    return cart


def _cart_services(cart):
    if cart.get("combo_id"):
        combo = ComboPackage.objects.filter(pk=cart["combo_id"], is_active=True).first()
        if not combo:
            return None, [], "That package is no longer available."
        service_ids = list(
            combo.services.filter(is_active=True).order_by("pk").values_list("pk", flat=True)
        )
        if not service_ids:
            return combo, [], "That package has no currently available services."
    else:
        combo = None
        service_ids = cart["service_ids"]
        if not service_ids:
            return combo, [], "Your booking cart is empty."
    services_by_id = {
        service.pk: service
        for service in Service.objects.filter(pk__in=service_ids, is_active=True)
    }
    if len(services_by_id) != len(service_ids):
        return combo, [], "One or more selected services are no longer available."
    return combo, [services_by_id[pk] for pk in service_ids], ""


class BookingPreferencesForm(forms.Form):
    appointment_date = forms.DateField(
        widget=forms.DateInput(attrs={"type": "date"}),
        help_text="Choose a future date for your visit.",
    )

    def __init__(self, *args, services, selected_staff=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["appointment_date"].widget.attrs["min"] = timezone.localdate().isoformat()
        selected_staff = selected_staff or {}
        self.staff_field_names = {}
        for index, service in enumerate(services):
            name = f"staff_{service.pk}"
            options = staff_for_service(service)
            choices = [("", "No preference")]
            choices.extend(
                (staff.pk, staff.full_name or staff.user.get_full_name() or staff.user.username)
                for staff in options
            )
            self.fields[name] = forms.ChoiceField(
                label=f"Specialist preference for {service.name}",
                choices=choices,
                required=False,
                initial=selected_staff.get(str(service.pk), ""),
            )
            self.staff_field_names[name] = (index, service.pk)

    def clean_appointment_date(self):
        selected = self.cleaned_data["appointment_date"]
        if selected < timezone.localdate():
            raise forms.ValidationError("Choose today or a future date.")
        return selected


class PaymentSubmissionForm(forms.Form):
    method = forms.ChoiceField(choices=Payment.Method.choices)
    upi_transaction_reference = forms.CharField(max_length=100, required=False)
    payment_proof = forms.ImageField(required=False)

    def clean(self):
        cleaned = super().clean()
        if (
            cleaned.get("method") == Payment.Method.UPI
            and not cleaned.get("upi_transaction_reference", "").strip()
        ):
            self.add_error("upi_transaction_reference", "Enter the UPI transaction reference.")
        return cleaned


@require_GET
def cart(request):
    cart_data = _cart_data(request)
    combo, selected_services, error = _cart_services(cart_data)
    return render(
        request,
        "appointments/cart.html",
        {
            "cart_services": selected_services,
            "cart_combo": combo,
            "cart_error": error,
            "cart_total": (
                combo.combo_price
                if combo
                else sum((item.price for item in selected_services), Decimal("0.00"))
            ),
        },
    )


@require_POST
def add_service(request, service_id):
    service = get_object_or_404(Service, pk=service_id, is_active=True)
    cart_data = _cart_data(request)
    cart_data.pop("combo_id", None)
    for key in ("appointment_date", "preferred_staff", "selected_schedule", "offer_id"):
        cart_data.pop(key, None)
    if service.pk not in cart_data["service_ids"]:
        cart_data["service_ids"].append(service.pk)
    request.session[CART_KEY] = cart_data
    messages.success(request, f"{service.name} was added to your booking cart.")
    return redirect("booking-cart")


@require_POST
def remove_service(request, service_id):
    cart_data = _cart_data(request)
    cart_data["service_ids"] = [
        item for item in cart_data["service_ids"] if item != service_id
    ]
    for key in ("appointment_date", "preferred_staff", "selected_schedule", "offer_id"):
        cart_data.pop(key, None)
    request.session[CART_KEY] = cart_data
    return redirect("booking-cart")


@require_POST
def add_combo(request, combo_id):
    combo = get_object_or_404(ComboPackage, pk=combo_id, is_active=True)
    request.session[CART_KEY] = {"service_ids": [], "combo_id": combo.pk}
    messages.success(request, f"{combo.name} was added to your booking cart.")
    return redirect("booking-cart")


@require_POST
def remove_combo(request):
    request.session[CART_KEY] = {"service_ids": []}
    return redirect("booking-cart")


@login_required(login_url="account-sign-in")
@require_GET
def booking_preferences(request):
    _require_customer(request.user)
    cart_data = _cart_data(request)
    combo, selected_services, error = _cart_services(cart_data)
    if error:
        messages.error(request, error)
        return redirect("booking-cart")
    selected_staff_by_position = request.session.get(CART_KEY, {}).get(
        "preferred_staff", {}
    )
    selected_staff = {
        str(service.pk): selected_staff_by_position.get(str(index), "")
        for index, service in enumerate(selected_services)
    }
    appointment_date = cart_data.get("appointment_date") or timezone.localdate().isoformat()
    form = BookingPreferencesForm(
        services=selected_services,
        selected_staff=selected_staff,
        initial={"appointment_date": appointment_date},
    )
    return render(
        request,
        "appointments/booking_preferences.html",
        {
            "form": form,
            "cart_services": selected_services,
            "cart_combo": combo,
            "selected_staff": selected_staff,
        },
    )


@login_required(login_url="account-sign-in")
@require_POST
def find_booking_times(request):
    _require_customer(request.user)
    cart_data = _cart_data(request)
    combo, selected_services, error = _cart_services(cart_data)
    if error:
        messages.error(request, error)
        return redirect("booking-cart")
    form = BookingPreferencesForm(request.POST, services=selected_services)
    if not form.is_valid():
        return render(
            request,
            "appointments/booking_preferences.html",
            {
                "form": form,
                "cart_services": selected_services,
                "cart_combo": combo,
            },
        )
    preferred_staff = {}
    for name, mapping in form.staff_field_names.items():
        position = mapping[0]
        staff_id = form.cleaned_data.get(name)
        if staff_id:
            preferred_staff[position] = int(staff_id)
    selected_staff_by_position = {
        str(mapping[0]): str(form.cleaned_data[name])
        for name, mapping in form.staff_field_names.items()
        if form.cleaned_data.get(name)
    }
    try:
        options = schedule_options(
            [service.pk for service in selected_services],
            form.cleaned_data["appointment_date"],
            preferred_staff=preferred_staff,
        )
    except AppointmentOperationError as exc:
        form.add_error(None, str(exc))
        options = []
    cart_data["appointment_date"] = form.cleaned_data["appointment_date"].isoformat()
    cart_data["preferred_staff"] = selected_staff_by_position
    request.session[CART_KEY] = cart_data
    return render(
        request,
        "appointments/booking_preferences.html",
        {
            "form": form,
            "cart_services": selected_services,
            "cart_combo": combo,
            "schedule_options": options,
            "booking_date": form.cleaned_data["appointment_date"],
            "offers": Offer.objects.filter(
                is_active=True,
                start_date__lte=form.cleaned_data["appointment_date"],
                end_date__gte=form.cleaned_data["appointment_date"],
            ) if not combo else [],
        },
    )


@login_required(login_url="account-sign-in")
@require_POST
def booking_review(request):
    _require_customer(request.user)
    cart_data = _cart_data(request)
    combo, selected_services, error = _cart_services(cart_data)
    if error:
        messages.error(request, error)
        return redirect("booking-cart")
    appointment_date = cart_data.get("appointment_date")
    if not appointment_date:
        messages.error(request, "Choose an appointment date and schedule first.")
        return redirect("booking-preferences")
    try:
        booking_date = date.fromisoformat(appointment_date)
    except (TypeError, ValueError):
        messages.error(request, "Choose an appointment date and schedule first.")
        return redirect("booking-preferences")
    service_ids = [service.pk for service in selected_services]

    if request.POST.get("confirm") == "1":
        saved_schedule = cart_data.get("selected_schedule")
        if not isinstance(saved_schedule, list):
            messages.error(request, "Select a current appointment time before confirming.")
            return redirect("booking-preferences")
        offer_id = request.POST.get("offer_id") or cart_data.get("offer_id") or None
        try:
            appointment = create_booking(
                request.user,
                service_ids,
                appointment_date,
                schedule=saved_schedule,
                offer_id=offer_id,
                combo_id=combo.pk if combo else None,
            )
        except (AppointmentOperationError, AppointmentPermissionError) as exc:
            messages.error(request, str(exc))
            return redirect("booking-preferences")
        request.session[CART_KEY] = {"service_ids": []}
        return redirect("booking-success", booking_id=appointment.booking_id)

    try:
        options = schedule_options(
            service_ids,
            appointment_date,
            preferred_staff={
                int(position): int(staff_id)
                for position, staff_id in cart_data.get("preferred_staff", {}).items()
            },
        )
    except (AppointmentOperationError, ValueError):
        options = []
    try:
        option_index = int(request.POST.get("option_index", ""))
        if option_index < 0:
            raise IndexError
        selected_option = options[option_index]
    except (TypeError, ValueError, IndexError):
        messages.error(request, "That appointment time is no longer available. Choose another.")
        return redirect("booking-preferences")
    cart_data["selected_schedule"] = [
        {
            **item,
            "start": item["start"].isoformat(),
            "end": item["end"].isoformat(),
        }
        for item in selected_option["services"]
    ]
    offer_id = request.POST.get("offer_id") or None
    offer = None
    if offer_id:
        offer = Offer.objects.filter(
            pk=offer_id,
            is_active=True,
            start_date__lte=booking_date,
            end_date__gte=booking_date,
        ).first()
        if not offer:
            messages.error(request, "That offer is no longer available.")
            return redirect("booking-preferences")
    cart_data["offer_id"] = offer.pk if offer else None
    request.session[CART_KEY] = cart_data
    try:
        _, total = price_booking(
            selected_services,
            offer=offer,
            combo=combo,
            at=booking_date,
        )
    except PricingError as exc:
        messages.error(request, str(exc))
        return redirect("booking-cart")
    return render(
        request,
        "appointments/booking_review.html",
        {
            "cart_services": selected_services,
            "cart_combo": combo,
            "selected_option": selected_option,
            "booking_date": appointment_date,
            "offer": offer,
            "booking_total": total,
        },
    )


@login_required(login_url="account-sign-in")
@require_GET
def booking_success(request, booking_id):
    _require_customer(request.user)
    appointment = get_object_or_404(
        Appointment.objects.prefetch_related("appointment_services"),
        booking_id=booking_id,
        customer=request.user,
    )
    return render(request, "appointments/booking_success.html", {"appointment": appointment})


@login_required(login_url="account-sign-in")
@require_GET
def my_appointments(request):
    _require_customer(request.user)
    status = request.GET.get("status", "")
    valid_statuses = {choice[0] for choice in Appointment.Status.choices}
    queryset = (
        Appointment.objects.filter(customer=request.user)
        .prefetch_related(
            "appointment_services",
            "payments",
            "status_history__changed_by",
        )
        .order_by("-appointment_date", "-created_at")
    )
    if status in valid_statuses:
        queryset = queryset.filter(status=status)
    appointments = list(queryset)
    for appointment in appointments:
        appointment.customer_can_cancel = can_cancel_appointment(
            request.user,
            appointment,
        )
    return render(
        request,
        "appointments/my_appointments.html",
        {
            "appointments": appointments,
            "selected_status": status if status in valid_statuses else "",
            "status_choices": Appointment.Status.choices,
            "can_cancel_appointment": can_cancel_appointment,
            "payment_choices": Payment.Method.choices,
            "payment_form": PaymentSubmissionForm(),
        },
    )


@login_required(login_url="account-sign-in")
@require_POST
def customer_cancel(request, appointment_id):
    _require_customer(request.user)
    if not Appointment.objects.filter(pk=appointment_id, customer=request.user).exists():
        raise Http404
    try:
        cancel_appointment(request.user, appointment_id, request.POST.get("reason", ""))
    except (AppointmentOperationError, AppointmentPermissionError) as exc:
        messages.error(request, str(exc))
    else:
        messages.success(request, "Your appointment cancellation request was processed.")
    return redirect("appointment-list-own-page")


@login_required(login_url="account-sign-in")
@require_POST
def customer_payment(request, appointment_id):
    _require_customer(request.user)
    appointment = get_object_or_404(
        Appointment.objects.filter(customer=request.user),
        pk=appointment_id,
    )
    form = PaymentSubmissionForm(request.POST, request.FILES)
    if not form.is_valid():
        messages.error(request, "Enter a valid payment method and UPI reference.")
        return redirect("appointment-list-own-page")
    try:
        submit_payment(
            request.user,
            appointment.pk,
            form.cleaned_data["method"],
            utr=form.cleaned_data["upi_transaction_reference"],
            proof=form.cleaned_data["payment_proof"],
        )
    except (PaymentOperationError, AppointmentOperationError, AppointmentPermissionError) as exc:
        messages.error(request, str(exc))
    else:
        messages.success(request, "Your payment details were submitted for verification.")
    return redirect("appointment-list-own-page")


@login_required(login_url="account-sign-in")
@require_GET
def customer_notifications(request):
    _require_customer(request.user)
    notifications = Notification.objects.filter(recipient=request.user).select_related(
        "appointment"
    )
    return render(
        request,
        "core/notifications.html",
        {"notifications": notifications},
    )


@login_required(login_url="account-sign-in")
@require_POST
def mark_notification_read(request, notification_id):
    _require_customer(request.user)
    notification = get_object_or_404(
        Notification,
        pk=notification_id,
        recipient=request.user,
    )
    if not notification.is_read:
        notification.is_read = True
        notification.save(update_fields=["is_read"])
    return redirect("customer-notifications")
