from decimal import Decimal, ROUND_HALF_UP

from django.utils import timezone

from .models import ComboPackage, Offer

CENT = Decimal("0.01")


class PricingError(ValueError):
    pass


def calculate_offer_discount(offer, booking_total, at=None):
    at = at or timezone.localdate()
    booking_total = Decimal(booking_total).quantize(CENT, rounding=ROUND_HALF_UP)
    if not offer.is_active or not offer.start_date <= at <= offer.end_date:
        raise PricingError("This offer is not currently active.")
    if booking_total < offer.minimum_booking_amount:
        raise PricingError("The booking does not meet the offer minimum.")
    if offer.discount_type == Offer.DiscountType.PERCENTAGE:
        if offer.discount_value > Decimal("100"):
            raise PricingError("The percentage discount is invalid.")
        discount = booking_total * offer.discount_value / Decimal("100")
    elif offer.discount_type == Offer.DiscountType.FIXED:
        discount = offer.discount_value
    else:
        raise PricingError("The offer discount type is invalid.")
    return min(discount, booking_total).quantize(CENT, rounding=ROUND_HALF_UP)


def combo_price_for_booking(combo, at=None):
    at = at or timezone.localdate()
    if not combo.is_active:
        raise PricingError("This combo package is inactive.")
    if combo.valid_from and at < combo.valid_from:
        raise PricingError("This combo package is not yet valid.")
    if combo.valid_until and at > combo.valid_until:
        raise PricingError("This combo package has expired.")
    if not combo.services.exists():
        raise PricingError("This combo package has no services.")
    return combo.combo_price.quantize(CENT, rounding=ROUND_HALF_UP)


def price_booking(services, offer=None, combo=None, at=None):
    services = list(services)
    if combo is not None:
        combo_services = list(combo.services.filter(is_active=True).order_by("pk"))
        selected_ids = {service.pk for service in services}
        combo_ids = {service.pk for service in combo_services}
        if selected_ids and selected_ids != combo_ids:
            raise PricingError("Selected services do not match the combo package.")
        services = combo_services
        if offer is not None:
            raise PricingError("Offers cannot be combined with combo package pricing.")
        return combo_services, combo_price_for_booking(combo, at=at)

    subtotal = sum((service.price for service in services), Decimal("0.00"))
    if offer is None:
        return services, subtotal.quantize(CENT, rounding=ROUND_HALF_UP)
    return services, (subtotal - calculate_offer_discount(offer, subtotal, at)).quantize(
        CENT,
        rounding=ROUND_HALF_UP,
    )
