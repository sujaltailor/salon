from datetime import timedelta

from django import forms
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.core.paginator import Paginator
from django.db import transaction
from django.db.models import Count, Q, Sum
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_http_methods, require_POST

from accounts.forms import PasswordChangeForm, ProfileUpdateForm
from accounts.models import AccountProfile, User
from accounts.services import AccountOperationError, change_password, update_profile
from appointments.models import Appointment, Payment
from appointments.services import (
    AppointmentOperationError,
    AppointmentPermissionError,
    PaymentOperationError,
    transition_appointment,
    verify_payment,
)
from catalog.models import ComboPackage, Offer, Service, Specialty
from core.models import ContactEnquiry, Notification, SalonSettings

from .forms import StaffConversionForm
from .models import StaffProfile, StaffSpecialty
from .services import (
    StaffOperationError,
    convert_customer_to_staff,
    create_staff,
    set_staff_active,
)


def _require_role(request, *roles):
    user = request.user
    if not user.is_authenticated:
        raise PermissionDenied
    if not user.is_active or not user.is_email_verified or user.role not in roles:
        raise PermissionDenied


def _staff_profile(user):
    return StaffProfile.objects.select_related("user").filter(user=user).first()


def _appointment_queryset(user):
    queryset = (
        Appointment.objects.select_related("customer")
        .prefetch_related(
            "appointment_services__assigned_staff__user",
            "appointment_services__service",
            "payments",
        )
        .distinct()
    )
    if user.role == User.Role.STAFF:
        queryset = queryset.filter(appointment_services__assigned_staff__user=user)
    return queryset


def _filter_appointments(queryset, request):
    status = request.GET.get("status", "")
    search = request.GET.get("search", "").strip()
    date_filter = request.GET.get("date", "")
    custom_date = request.GET.get("custom_date", "")
    service_id = request.GET.get("service", "")
    staff_id = request.GET.get("staff", "")
    phone = request.GET.get("phone", "").strip()

    if status and status.upper() in Appointment.Status.values:
        queryset = queryset.filter(status=status.upper())
    if search:
        queryset = queryset.filter(
            Q(booking_id__icontains=search)
            | Q(customer__first_name__icontains=search)
            | Q(customer__last_name__icontains=search)
            | Q(customer__username__icontains=search)
        )
    if phone:
        queryset = queryset.filter(
            Q(customer__mobile_number__icontains=phone)
        )
    today = timezone.localdate()
    if date_filter == "today":
        queryset = queryset.filter(appointment_date=today)
    elif date_filter == "tomorrow":
        queryset = queryset.filter(appointment_date=today + timedelta(days=1))
    elif date_filter == "week":
        queryset = queryset.filter(
            appointment_date__gte=today,
            appointment_date__lte=today + timedelta(days=7),
        )
    elif custom_date:
        queryset = queryset.filter(appointment_date=custom_date)
    if service_id:
        queryset = queryset.filter(appointment_services__service_id=service_id)
    if staff_id:
        queryset = queryset.filter(appointment_services__assigned_staff_id=staff_id)
    return queryset.order_by("-appointment_date", "-created_at")


def _dashboard_context(request, role):
    queryset = _appointment_queryset(request.user)
    filtered = _filter_appointments(queryset, request)

    stats = [
        {"label": "Total Appointments", "value": queryset.count()},
        {"label": "Pending", "value": queryset.filter(status=Appointment.Status.PENDING).count()},
        {"label": "Confirmed", "value": queryset.filter(status=Appointment.Status.CONFIRMED).count()},
        {"label": "Completed", "value": queryset.filter(status=Appointment.Status.COMPLETED).count()},
    ]
    revenue = Payment.objects.filter(
        status=Payment.Status.PAID,
        appointment__status=Appointment.Status.COMPLETED,
    )
    if role == "STAFF":
        revenue = revenue.filter(
            appointment__appointment_services__assigned_staff__user=request.user
        ).distinct()
        stats.append(
            {"label": "My Generated Revenue", "value": f"₹{revenue.aggregate(total=Sum('amount'))['total'] or 0:.2f}"}
        )
    else:
        stats.append(
            {"label": "Total Salon Revenue", "value": f"₹{revenue.aggregate(total=Sum('amount'))['total'] or 0:.2f}"}
        )

    paginator = Paginator(filtered, 12)
    page = paginator.get_page(request.GET.get("page"))
    profile = _staff_profile(request.user) if role == "STAFF" else None
    unread = request.user.notifications.filter(is_read=False).count()
    return {
        "dashboard_role": role,
        "stats": stats,
        "appointments": page,
        "status_tabs": [
            ("All", ""),
            ("Pending", Appointment.Status.PENDING),
            ("Confirmed", Appointment.Status.CONFIRMED),
            ("In Progress", Appointment.Status.IN_PROGRESS),
            ("Completed", Appointment.Status.COMPLETED),
            ("Rejected", Appointment.Status.REJECTED),
            ("Cancelled", Appointment.Status.CANCELLED),
        ],
        "current_status": request.GET.get("status", ""),
        "services": Service.objects.filter(is_active=True).order_by("name"),
        "staff_profiles": StaffProfile.objects.filter(is_active=True).select_related("user").order_by("full_name"),
        "unread_count": unread,
        "staff_profile": profile,
    }


@login_required(login_url="account-sign-in")
@require_http_methods(["GET"])
def staff_dashboard(request):
    _require_role(request, User.Role.STAFF)
    return render(request, "dashboard/appointments_dashboard.html", _dashboard_context(request, "STAFF"))


@login_required(login_url="account-sign-in")
@require_http_methods(["GET"])
def owner_dashboard(request):
    _require_role(request, User.Role.OWNER)
    return render(request, "dashboard/appointments_dashboard.html", _dashboard_context(request, "OWNER"))


@login_required(login_url="account-sign-in")
@require_http_methods(["GET"])
def staff_appointments(request):
    _require_role(request, User.Role.STAFF)
    return render(request, "dashboard/appointments_dashboard.html", _dashboard_context(request, "STAFF"))


@login_required(login_url="account-sign-in")
@require_http_methods(["GET"])
def owner_appointments(request):
    _require_role(request, User.Role.OWNER)
    context = _dashboard_context(request, "OWNER")
    context["management_title"] = "Appointments"
    return render(request, "dashboard/appointments_dashboard.html", context)


@login_required(login_url="account-sign-in")
@require_http_methods(["GET"])
def appointment_detail(request, appointment_id):
    _require_role(request, User.Role.STAFF, User.Role.OWNER)
    appointment = get_object_or_404(
        _appointment_queryset(request.user).prefetch_related(
            "appointment_services",
            "status_history__changed_by",
            "payments__verified_by",
        ),
        pk=appointment_id,
    )
    return render(
        request,
        "dashboard/appointment_detail.html",
        {"appointment": appointment, "dashboard_role": request.user.role, "staff_profile": _staff_profile(request.user)},
    )


@login_required(login_url="account-sign-in")
@require_POST
def appointment_action(request, appointment_id):
    _require_role(request, User.Role.STAFF, User.Role.OWNER)
    status = request.POST.get("status", "")
    reason = request.POST.get("reason", "")
    try:
        transition_appointment(request.user, appointment_id, status, reason)
        messages.success(request, "Appointment status updated.")
    except (AppointmentPermissionError, AppointmentOperationError) as exc:
        messages.error(request, str(exc))
    fallback = "staff-dashboard" if request.user.role == User.Role.STAFF else "owner-appointments"
    return redirect(request.POST.get("next") or fallback)


class StaffCreateForm(forms.Form):
    username = forms.CharField(max_length=150)
    email = forms.EmailField()
    mobile_number = forms.CharField(max_length=20, required=False)
    full_name = forms.CharField(max_length=150, required=False)
    password = forms.CharField(strip=False, widget=forms.PasswordInput)
    specialties = forms.ModelMultipleChoiceField(queryset=Specialty.objects.filter(is_active=True), required=False)


class StaffEditForm(forms.ModelForm):
    email = forms.EmailField()
    mobile_number = forms.CharField(max_length=20, required=False)

    class Meta:
        model = StaffProfile
        fields = ["full_name", "profile_image", "phone_number", "is_active", "is_on_leave", "date_joined"]


class ServiceForm(forms.ModelForm):
    class Meta:
        model = Service
        fields = ["name", "description", "image", "category", "duration_minutes", "price", "specialties", "is_active"]


class OfferForm(forms.ModelForm):
    class Meta:
        model = Offer
        fields = [
            "name", "description", "discount_type", "discount_value",
            "minimum_booking_amount", "start_date", "end_date", "is_active",
        ]


class ComboForm(forms.ModelForm):
    class Meta:
        model = ComboPackage
        fields = ["name", "description", "services", "combo_price", "valid_from", "valid_until", "is_active"]


class SalonSettingsForm(forms.ModelForm):
    business_hours = forms.JSONField(required=False)
    social_links = forms.JSONField(required=False)

    class Meta:
        model = SalonSettings
        fields = [
            "salon_name", "contact_phone", "contact_email", "address",
            "business_hours", "payment_qr_image", "social_links",
        ]


@login_required(login_url="account-sign-in")
@require_http_methods(["GET", "POST"])
def staff_management(request):
    _require_role(request, User.Role.OWNER)
    queryset = StaffProfile.objects.select_related("user").prefetch_related("staff_specialties__specialty")
    search = request.GET.get("search", "").strip()
    status = request.GET.get("status", "")
    if search:
        queryset = queryset.filter(
            Q(full_name__icontains=search)
            | Q(user__first_name__icontains=search)
            | Q(user__last_name__icontains=search)
            | Q(user__username__icontains=search)
        )
    if status == "active":
        queryset = queryset.filter(is_active=True)
    elif status == "inactive":
        queryset = queryset.filter(is_active=False)

    create_form = StaffCreateForm(request.POST if request.POST.get("form") == "create" else None)
    if request.method == "POST" and request.POST.get("form") == "create" and create_form.is_valid():
        data = {
            "username": create_form.cleaned_data["username"],
            "email": create_form.cleaned_data["email"],
            "mobile_number": create_form.cleaned_data["mobile_number"],
            "full_name": create_form.cleaned_data["full_name"],
            "password": create_form.cleaned_data["password"],
            "specialty_ids": create_form.cleaned_data["specialties"],
        }
        try:
            create_staff(request.user, data)
            messages.success(request, "Staff account created.")
            return redirect("staff-management")
        except StaffOperationError as exc:
            messages.error(request, str(exc))

    convert_form = StaffConversionForm(
        request.POST if request.POST.get("form") == "convert" else None,
        user=User.objects.filter(pk=request.POST.get("customer_id")).first(),
    ) if request.method == "POST" and request.POST.get("form") == "convert" and request.POST.get("customer_id") else None
    if convert_form is not None and convert_form.is_valid():
        try:
            convert_customer_to_staff(
                request.user,
                int(request.POST["customer_id"]),
                {
                    "full_name": convert_form.cleaned_data["full_name"],
                    "mobile_number": convert_form.cleaned_data["mobile_number"],
                    "specialty_ids": convert_form.cleaned_data["specialty_ids"],
                },
            )
            messages.success(request, "Customer account converted to Staff.")
            return redirect("staff-management")
        except StaffOperationError as exc:
            messages.error(request, str(exc))

    context = {
        "dashboard_role": "OWNER",
        "records": Paginator(queryset.order_by("full_name"), 12).get_page(request.GET.get("page")),
        "create_form": create_form,
        "customers": User.objects.filter(role=User.Role.CUSTOMER, is_active=True).order_by("username"),
        "unread_count": request.user.notifications.filter(is_read=False).count(),
        "stats": [
            {"label": "Total Staff", "value": StaffProfile.objects.count()},
            {"label": "Active", "value": StaffProfile.objects.filter(is_active=True).count()},
            {"label": "Inactive", "value": StaffProfile.objects.filter(is_active=False).count()},
            {"label": "On Leave", "value": StaffProfile.objects.filter(is_on_leave=True).count()},
        ],
    }
    return render(request, "dashboard/staff_management.html", context)


@login_required(login_url="account-sign-in")
@require_http_methods(["GET", "POST"])
def staff_detail_edit(request, staff_id):
    _require_role(request, User.Role.OWNER)
    profile = get_object_or_404(StaffProfile.objects.select_related("user"), pk=staff_id)
    form = StaffEditForm(request.POST or None, request.FILES or None, instance=profile)
    if request.method == "POST" and form.is_valid():
        with transaction.atomic():
            profile = form.save()
            profile.user.email = form.cleaned_data["email"]
            profile.user.mobile_number = form.cleaned_data["mobile_number"]
            profile.user.save(update_fields=["email", "mobile_number", "updated_at"])
        messages.success(request, "Staff information updated.")
        return redirect("staff-detail", staff_id=profile.pk)
    return render(
        request,
        "dashboard/staff_detail.html",
        {"profile": profile, "form": form, "dashboard_role": "OWNER",
         "specialties": Specialty.objects.filter(is_active=True).order_by("name"),
         "unread_count": request.user.notifications.filter(is_read=False).count()},
    )


@login_required(login_url="account-sign-in")
@require_POST
def staff_toggle(request, staff_id):
    _require_role(request, User.Role.OWNER)
    profile = get_object_or_404(StaffProfile, pk=staff_id)
    try:
        set_staff_active(request.user, profile.user_id, not profile.is_active)
        messages.success(request, "Staff status updated.")
    except StaffOperationError as exc:
        messages.error(request, str(exc))
    return redirect("staff-management")


@login_required(login_url="account-sign-in")
@require_http_methods(["GET", "POST"])
def service_management(request):
    _require_role(request, User.Role.OWNER)
    queryset = Service.objects.all()
    search = request.GET.get("search", "").strip()
    category = request.GET.get("category", "")
    status = request.GET.get("status", "")
    if search:
        queryset = queryset.filter(name__icontains=search)
    if category:
        queryset = queryset.filter(category=category)
    if status == "active":
        queryset = queryset.filter(is_active=True)
    elif status == "inactive":
        queryset = queryset.filter(is_active=False)

    context = {
        "dashboard_role": "OWNER",
        "records": Paginator(queryset.order_by("name"), 12).get_page(request.GET.get("page")),
        "categories": Service.Category.choices,
        "unread_count": request.user.notifications.filter(is_read=False).count(),
        "stats": [
            {"label": "Total Services", "value": Service.objects.count()},
            {"label": "Active Services", "value": Service.objects.filter(is_active=True).count()},
            {"label": "Inactive Services", "value": Service.objects.filter(is_active=False).count()},
            {"label": "Men", "value": Service.objects.filter(category="MEN").count()},
            {"label": "Women", "value": Service.objects.filter(category="WOMEN").count()},
            {"label": "Unisex", "value": Service.objects.filter(category="UNISEX").count()},
        ],
    }
    return render(request, "dashboard/service_management.html", context)


@login_required(login_url="account-sign-in")
@require_http_methods(["GET", "POST"])
def service_edit(request, service_id=None):
    _require_role(request, User.Role.OWNER)
    service = get_object_or_404(Service, pk=service_id) if service_id else None
    form = ServiceForm(request.POST or None, request.FILES or None, instance=service)
    if request.method == "POST" and form.is_valid():
        form.save()
        messages.success(request, "Service saved.")
        return redirect("service-management")
    return render(
        request,
        "dashboard/model_form.html",
        {"dashboard_role": "OWNER", "form": form, "title": "Edit Service" if service else "Add Service",
         "unread_count": request.user.notifications.filter(is_read=False).count()},
    )


@login_required(login_url="account-sign-in")
@require_POST
def service_toggle(request, service_id):
    _require_role(request, User.Role.OWNER)
    service = get_object_or_404(Service, pk=service_id)
    service.is_active = not service.is_active
    service.save(update_fields=["is_active", "updated_at"])
    messages.success(request, "Service status updated.")
    return redirect("service-management")


@login_required(login_url="account-sign-in")
@require_http_methods(["GET", "POST"])
def specialists_management(request):
    _require_role(request, User.Role.OWNER)
    queryset = StaffProfile.objects.select_related("user").prefetch_related("staff_specialties__specialty")
    search = request.GET.get("search", "").strip()
    specialty_id = request.GET.get("specialty", "")
    status = request.GET.get("status", "")
    if search:
        queryset = queryset.filter(Q(full_name__icontains=search) | Q(user__username__icontains=search))
    if specialty_id:
        queryset = queryset.filter(staff_specialties__specialty_id=specialty_id)
    if status == "active":
        queryset = queryset.filter(is_active=True)
    elif status == "inactive":
        queryset = queryset.filter(is_active=False)

    if request.method == "POST":
        profile = get_object_or_404(StaffProfile, pk=request.POST.get("staff_id"))
        ids = [int(value) for value in request.POST.getlist("specialty_ids") if value]
        with transaction.atomic():
            StaffSpecialty.objects.filter(staff=profile).exclude(specialty_id__in=ids).delete()
            existing = set(profile.staff_specialties.values_list("specialty_id", flat=True))
            StaffSpecialty.objects.bulk_create(
                [StaffSpecialty(staff=profile, specialty_id=specialty_id) for specialty_id in ids if specialty_id not in existing]
            )
        messages.success(request, "Specialty assignments updated.")
        return redirect("specialists-management")

    context = {
        "dashboard_role": "OWNER",
        "records": Paginator(queryset.distinct().order_by("full_name"), 12).get_page(request.GET.get("page")),
        "specialties": Specialty.objects.filter(is_active=True).order_by("name"),
        "unread_count": request.user.notifications.filter(is_read=False).count(),
        "stats": [
            {"label": "Total Specialists", "value": StaffProfile.objects.filter(staff_specialties__isnull=False).distinct().count()},
            {"label": "Active Specialists", "value": StaffProfile.objects.filter(is_active=True, staff_specialties__isnull=False).distinct().count()},
            {"label": "Inactive Specialists", "value": StaffProfile.objects.filter(is_active=False, staff_specialties__isnull=False).distinct().count()},
            {"label": "Total Staff Assigned", "value": StaffProfile.objects.filter(staff_specialties__isnull=False).distinct().count()},
        ],
    }
    return render(request, "dashboard/specialists_management.html", context)


@login_required(login_url="account-sign-in")
@require_http_methods(["GET", "POST"])
def offers_combos(request):
    _require_role(request, User.Role.OWNER)
    tab = request.GET.get("tab", "all")
    search = request.GET.get("search", "").strip()
    status = request.GET.get("status", "")
    offers = Offer.objects.all()
    combos = ComboPackage.objects.all()
    if search:
        offers = offers.filter(name__icontains=search)
        combos = combos.filter(name__icontains=search)
    if status == "active":
        offers = offers.filter(is_active=True)
        combos = combos.filter(is_active=True)

    today = timezone.localdate()
    offer_form = OfferForm(request.POST or None, instance=None) if request.POST.get("form_type") == "offer" else None
    combo_form = ComboForm(request.POST or None, instance=None) if request.POST.get("form_type") == "combo" else None
    if request.method == "POST" and offer_form is not None and offer_form.is_valid():
        offer_form.save()
        messages.success(request, "Offer saved.")
        return redirect("offers-combos")
    if request.method == "POST" and combo_form is not None and combo_form.is_valid():
        combo_form.save()
        messages.success(request, "Combo package saved.")
        return redirect("offers-combos")

    context = {
        "dashboard_role": "OWNER",
        "tab": tab,
        "offers": offers.order_by("-start_date"),
        "combos": combos.order_by("name"),
        "offer_form": offer_form,
        "combo_form": combo_form,
        "today": today,
        "unread_count": request.user.notifications.filter(is_read=False).count(),
        "stats": [
            {"label": "Total Offers & Combos", "value": Offer.objects.count() + ComboPackage.objects.count()},
            {"label": "Active", "value": Offer.objects.filter(is_active=True).count() + ComboPackage.objects.filter(is_active=True).count()},
            {"label": "Scheduled", "value": Offer.objects.filter(start_date__gt=today).count()},
            {"label": "Expired", "value": Offer.objects.filter(end_date__lt=today).count()},
        ],
    }
    return render(request, "dashboard/offers_combos.html", context)


@login_required(login_url="account-sign-in")
@require_http_methods(["GET", "POST"])
def offer_edit(request, offer_id):
    _require_role(request, User.Role.OWNER)
    offer = get_object_or_404(Offer, pk=offer_id)
    form = OfferForm(request.POST or None, instance=offer)
    if request.method == "POST" and form.is_valid():
        form.save()
        messages.success(request, "Offer updated.")
        return redirect("offers-combos")
    return render(request, "dashboard/model_form.html", {"dashboard_role": "OWNER", "form": form, "title": "Edit Offer",
                                                           "unread_count": request.user.notifications.filter(is_read=False).count()})


@login_required(login_url="account-sign-in")
@require_http_methods(["GET", "POST"])
def combo_edit(request, combo_id):
    _require_role(request, User.Role.OWNER)
    combo = get_object_or_404(ComboPackage, pk=combo_id)
    form = ComboForm(request.POST or None, instance=combo)
    if request.method == "POST" and form.is_valid():
        form.save()
        messages.success(request, "Combo package updated.")
        return redirect("offers-combos")
    return render(request, "dashboard/model_form.html", {"dashboard_role": "OWNER", "form": form, "title": "Edit Combo Package",
                                                           "unread_count": request.user.notifications.filter(is_read=False).count()})


@login_required(login_url="account-sign-in")
@require_POST
def offer_toggle(request, offer_id):
    _require_role(request, User.Role.OWNER)
    offer = get_object_or_404(Offer, pk=offer_id)
    offer.is_active = not offer.is_active
    offer.save(update_fields=["is_active"])
    messages.success(request, "Offer status updated.")
    return redirect("offers-combos")


@login_required(login_url="account-sign-in")
@require_POST
def combo_toggle(request, combo_id):
    _require_role(request, User.Role.OWNER)
    combo = get_object_or_404(ComboPackage, pk=combo_id)
    combo.is_active = not combo.is_active
    combo.save(update_fields=["is_active", "updated_at"])
    messages.success(request, "Combo status updated.")
    return redirect("offers-combos")


@login_required(login_url="account-sign-in")
@require_http_methods(["GET"])
def customer_management(request):
    _require_role(request, User.Role.OWNER)
    queryset = User.objects.filter(role=User.Role.CUSTOMER).annotate(
        booking_count=Count("appointments", distinct=True),
        total_spent=Sum(
            "appointments__payments__amount",
            filter=Q(
                appointments__payments__status=Payment.Status.PAID,
                appointments__status=Appointment.Status.COMPLETED,
            ),
        ),
    )
    search = request.GET.get("search", "").strip()
    phone = request.GET.get("phone", "").strip()
    status = request.GET.get("status", "")
    if search:
        queryset = queryset.filter(
            Q(first_name__icontains=search) | Q(last_name__icontains=search) | Q(username__icontains=search)
        )
    if phone:
        queryset = queryset.filter(mobile_number__icontains=phone)
    if status == "active":
        queryset = queryset.filter(is_active=True)
    elif status == "inactive":
        queryset = queryset.filter(is_active=False)
    customers = Paginator(queryset.order_by("username"), 12).get_page(request.GET.get("page"))
    today = timezone.localdate()
    context = {
        "dashboard_role": "OWNER",
        "records": customers,
        "unread_count": request.user.notifications.filter(is_read=False).count(),
        "stats": [
            {"label": "Total Customers", "value": User.objects.filter(role=User.Role.CUSTOMER).count()},
            {"label": "Active Customers", "value": User.objects.filter(role=User.Role.CUSTOMER, is_active=True).count()},
            {"label": "New Customers", "value": User.objects.filter(role=User.Role.CUSTOMER, created_at__date__gte=today - timedelta(days=30)).count()},
            {"label": "Inactive Customers", "value": User.objects.filter(role=User.Role.CUSTOMER, is_active=False).count()},
        ],
    }
    return render(request, "dashboard/customer_management.html", context)


@login_required(login_url="account-sign-in")
@require_http_methods(["GET"])
def customer_detail(request, customer_id):
    _require_role(request, User.Role.OWNER)
    customer = get_object_or_404(User, pk=customer_id, role=User.Role.CUSTOMER)
    appointments = Appointment.objects.filter(customer=customer).prefetch_related("appointment_services", "payments").order_by("-appointment_date")
    spent = appointments.filter(status=Appointment.Status.COMPLETED, payments__status=Payment.Status.PAID).aggregate(total=Sum("payments__amount"))["total"] or 0
    return render(
        request,
        "dashboard/customer_detail.html",
        {"dashboard_role": "OWNER", "customer": customer, "appointments": appointments,
         "total_bookings": appointments.count(), "total_spent": spent,
         "unread_count": request.user.notifications.filter(is_read=False).count()},
    )


@login_required(login_url="account-sign-in")
@require_http_methods(["GET", "POST"])
def payments_management(request):
    _require_role(request, User.Role.OWNER)
    payments = Payment.objects.select_related("appointment__customer", "verified_by").all()
    search = request.GET.get("search", "").strip()
    phone = request.GET.get("phone", "").strip()
    status = request.GET.get("status", "")
    method = request.GET.get("method", "")
    date_filter = request.GET.get("date", "")
    if search:
        payments = payments.filter(
            Q(appointment__booking_id__icontains=search)
            | Q(appointment__customer__first_name__icontains=search)
            | Q(appointment__customer__last_name__icontains=search)
            | Q(appointment__customer__username__icontains=search)
        )
    if phone:
        payments = payments.filter(appointment__customer__mobile_number__icontains=phone)
    if status:
        payments = payments.filter(status=status)
    if method:
        payments = payments.filter(method=method)
    if date_filter:
        payments = payments.filter(created_at__date=date_filter)

    payment_id = request.POST.get("payment_id") if request.method == "POST" else None
    if payment_id:
        try:
            verify_payment(request.user, int(payment_id))
            messages.success(request, "Payment verified.")
        except (AppointmentPermissionError, PaymentOperationError) as exc:
            messages.error(request, str(exc))
        return redirect("payments-management")

    paid = Payment.objects.filter(status=Payment.Status.PAID)
    completed_paid = paid.filter(appointment__status=Appointment.Status.COMPLETED)
    unpaid = Payment.objects.filter(status=Payment.Status.UNPAID)
    context = {
        "dashboard_role": "OWNER",
        "records": Paginator(payments.order_by("-created_at"), 12).get_page(request.GET.get("page")),
        "methods": Payment.Method.choices,
        "statuses": Payment.Status.choices,
        "unread_count": request.user.notifications.filter(is_read=False).count(),
        "stats": [
            {"label": "Total Revenue", "value": f"₹{completed_paid.aggregate(total=Sum('amount'))['total'] or 0:.2f}"},
            {"label": "Paid Amount", "value": f"₹{paid.aggregate(total=Sum('amount'))['total'] or 0:.2f}"},
            {"label": "Unpaid Amount", "value": f"₹{unpaid.aggregate(total=Sum('amount'))['total'] or 0:.2f}"},
            {"label": "Pending Verification", "value": unpaid.count()},
        ],
    }
    return render(request, "dashboard/payments_management.html", context)


@login_required(login_url="account-sign-in")
@require_http_methods(["GET"])
def payment_detail(request, payment_id):
    _require_role(request, User.Role.OWNER)
    payment = get_object_or_404(Payment.objects.select_related("appointment__customer", "verified_by"), pk=payment_id)
    return render(request, "dashboard/payment_detail.html", {"dashboard_role": "OWNER", "payment": payment,
                                                              "unread_count": request.user.notifications.filter(is_read=False).count()})


@login_required(login_url="account-sign-in")
@require_http_methods(["GET", "POST"])
def enquiries_management(request):
    _require_role(request, User.Role.OWNER)
    queryset = ContactEnquiry.objects.all()
    search = request.GET.get("search", "").strip()
    status = request.GET.get("status", "")
    if search:
        queryset = queryset.filter(
            Q(customer_name__icontains=search) | Q(email__icontains=search) | Q(phone__icontains=search)
        )
    if status:
        queryset = queryset.filter(status=status)
    enquiry_id = request.POST.get("enquiry_id") if request.method == "POST" else None
    if enquiry_id:
        enquiry = get_object_or_404(ContactEnquiry, pk=enquiry_id)
        new_status = request.POST.get("status", "")
        if new_status in ContactEnquiry.Status.values:
            enquiry.status = new_status
            enquiry.save(update_fields=["status"])
            messages.success(request, "Enquiry status updated.")
        return redirect("enquiries-management")
    context = {
        "dashboard_role": "OWNER",
        "records": Paginator(queryset.order_by("-created_at"), 12).get_page(request.GET.get("page")),
        "statuses": ContactEnquiry.Status.choices,
        "unread_count": request.user.notifications.filter(is_read=False).count(),
    }
    return render(request, "dashboard/enquiries_management.html", context)


@login_required(login_url="account-sign-in")
@require_http_methods(["GET", "POST"])
def salon_settings(request):
    _require_role(request, User.Role.OWNER)
    settings = SalonSettings.objects.order_by("pk").first()
    if settings is None:
        settings = SalonSettings(salon_name="THE SALON")
    form = SalonSettingsForm(request.POST or None, request.FILES or None, instance=settings)
    if request.method == "POST" and form.is_valid():
        form.save()
        messages.success(request, "Salon settings updated.")
        return redirect("salon-settings")
    return render(request, "dashboard/model_form.html", {"dashboard_role": "OWNER", "form": form, "title": "Salon Settings",
                                                           "unread_count": request.user.notifications.filter(is_read=False).count()})


@login_required(login_url="account-sign-in")
@require_http_methods(["GET", "POST"])
def dashboard_notifications(request):
    _require_role(request, User.Role.STAFF, User.Role.OWNER)
    notifications = request.user.notifications.all()
    if request.method == "POST":
        notification_id = request.POST.get("notification_id")
        notification = get_object_or_404(Notification, pk=notification_id, recipient=request.user)
        notification.is_read = True
        notification.save(update_fields=["is_read"])
        messages.success(request, "Notification marked as read.")
        if notification.appointment_id:
            if request.user.role == User.Role.STAFF:
                return redirect("appointment-detail", appointment_id=notification.appointment_id)
            return redirect("owner-appointment-detail", appointment_id=notification.appointment_id)
        return redirect("dashboard-notifications")
    context = {
        "dashboard_role": request.user.role,
        "notifications": Paginator(notifications, 20).get_page(request.GET.get("page")),
        "unread_count": notifications.filter(is_read=False).count(),
        "staff_profile": _staff_profile(request.user),
    }
    return render(request, "dashboard/notifications.html", context)


@login_required(login_url="account-sign-in")
@require_http_methods(["GET", "POST"])
def dashboard_profile(request):
    _require_role(request, User.Role.STAFF, User.Role.OWNER)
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
            if not user.is_email_verified:
                messages.warning(request, "Profile updated. Verify the new email address.")
            else:
                messages.success(request, "Your profile has been updated.")
            return redirect("dashboard-profile")
        except AccountOperationError as exc:
            for errors in exc.errors.values():
                for error in errors:
                    form.add_error(None, error["message"])
            if not exc.errors:
                messages.error(request, exc.message)
    return render(
        request,
        "dashboard/model_form.html",
        {"dashboard_role": request.user.role, "form": form, "title": "My Profile",
         "profile": profile, "staff_profile": _staff_profile(request.user),
         "unread_count": request.user.notifications.filter(is_read=False).count()},
    )


@login_required(login_url="account-sign-in")
@require_http_methods(["GET", "POST"])
def dashboard_password(request):
    _require_role(request, User.Role.STAFF, User.Role.OWNER)
    form = PasswordChangeForm(request.POST or None, user=request.user)
    if request.method == "POST" and form.is_valid():
        try:
            change_password(request, request.POST)
            messages.success(request, "Your password has been changed.")
            return redirect("dashboard-password")
        except AccountOperationError as exc:
            for errors in exc.errors.values():
                for error in errors:
                    form.add_error(None, error["message"])
            if not exc.errors:
                messages.error(request, exc.message)
    return render(
        request,
        "dashboard/model_form.html",
        {"dashboard_role": request.user.role, "form": form, "title": "Change Password",
         "staff_profile": _staff_profile(request.user),
         "unread_count": request.user.notifications.filter(is_read=False).count()},
    )
