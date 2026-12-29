from urllib.parse import quote, urlsplit

from .models import SalonSettings


def navigation_context(request):
    salon_settings = SalonSettings.objects.order_by("pk").first()
    cart = request.session.get("salon_booking_cart", {})
    service_ids = cart.get("service_ids", []) if isinstance(cart, dict) else []
    cart_count = len(service_ids) if isinstance(service_ids, list) else 0
    combo_id = cart.get("combo_id") if isinstance(cart, dict) else None
    if isinstance(combo_id, int) and not isinstance(combo_id, bool) and combo_id > 0:
        cart_count += 1
    unread_count = 0
    user = request.user
    if (
        user.is_authenticated
        and user.is_active
        and user.is_email_verified
        and user.role == "CUSTOMER"
    ):
        unread_count = user.notifications.filter(is_read=False).count()

    social_links = []
    if salon_settings and isinstance(salon_settings.social_links, dict):
        for label, url in salon_settings.social_links.items():
            if not isinstance(label, str) or not isinstance(url, str):
                continue
            try:
                parsed_url = urlsplit(url)
            except ValueError:
                continue
            if parsed_url.scheme.lower() in {"http", "https"} and parsed_url.netloc:
                social_links.append({"label": label, "url": url})

    return {
        "salon_settings": salon_settings,
        "salon_brand": salon_settings.salon_name if salon_settings else "THE SALON",
        "salon_social_links": social_links,
        "salon_map_url": (
            f"https://maps.google.com/?q={quote(salon_settings.address)}"
            if salon_settings and salon_settings.address
            else ""
        ),
        "booking_cart_count": cart_count,
        "unread_notification_count": unread_count,
        "customer_navigation": (
            request.user.is_authenticated
            and request.user.is_active
            and request.user.is_email_verified
            and request.user.role == "CUSTOMER"
        ),
    }
