from django.contrib import messages
from django.db.models import Count, F, Q
from django.shortcuts import redirect, render
from django.views.decorators.http import require_http_methods
from django.utils import timezone

from catalog.models import ComboPackage, Offer, Service

from .forms import ContactEnquiryForm

CATEGORY_CARDS = [
    {"value": Service.Category.MEN, "label": "MEN", "image": "images/category-men.svg"},
    {"value": Service.Category.WOMEN, "label": "WOMEN", "image": "images/category-women.svg"},
    {
        "value": Service.Category.UNISEX,
        "label": "UNISEX",
        "image": "images/category-unisex.svg",
    },
]


def _contact_form(request):
    if request.method == "POST":
        form = ContactEnquiryForm(request.POST)
        if form.is_valid():
            form.save()
            messages.success(request, "Thank you. Your message has been sent to THE SALON.")
            return None
        messages.error(request, "Please check the contact form and try again.")
        return form
    initial = {}
    if request.user.is_authenticated:
        initial = {
            "customer_name": request.user.profile.full_name
            if hasattr(request.user, "profile")
            else request.user.get_full_name(),
            "email": request.user.email,
            "phone": request.user.mobile_number,
        }
    return ContactEnquiryForm(initial=initial)


@require_http_methods(["GET", "POST"])
def home(request):
    form = _contact_form(request)
    if request.method == "POST" and form is None:
        return redirect("/#contact")
    featured_services = (
        Service.objects.filter(is_active=True)
        .order_by("category", "name")[:6]
    )
    return render(
        request,
        "core/home.html",
        {
            "category_cards": CATEGORY_CARDS,
            "featured_services": featured_services,
            "contact_form": form,
        },
    )


@require_http_methods(["GET"])
def services(request):
    category = request.GET.get("category", "").upper()
    if category not in Service.Category.values:
        category = ""
    query = request.GET.get("q", "").strip()
    service_list = Service.objects.filter(is_active=True)
    if category:
        service_list = service_list.filter(category=category)
    if query:
        service_list = service_list.filter(
            Q(name__icontains=query) | Q(description__icontains=query)
        )
    combos = (
        ComboPackage.objects.filter(is_active=True)
        .filter(Q(valid_from__isnull=True) | Q(valid_from__lte=timezone.localdate()))
        .filter(Q(valid_until__isnull=True) | Q(valid_until__gte=timezone.localdate()))
        .annotate(
            total_service_count=Count("services", distinct=True),
            active_service_count=Count(
                "services",
                filter=Q(services__is_active=True),
                distinct=True,
            ),
        )
        .filter(
            total_service_count__gt=0,
            active_service_count=F("total_service_count"),
        )
        .prefetch_related("services")
        .order_by("name")
    )
    offers = Offer.objects.filter(
        is_active=True,
        start_date__lte=timezone.localdate(),
        end_date__gte=timezone.localdate(),
    )
    return render(
        request,
        "core/services.html",
        {
            "category_cards": CATEGORY_CARDS,
            "selected_category": category,
            "query": query,
            "services": service_list,
            "combos": combos,
            "offers": offers,
        },
    )
