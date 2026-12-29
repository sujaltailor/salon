from datetime import date
from decimal import Decimal

from django.test import TestCase

from .models import ComboPackage, Offer, Service
from .pricing import PricingError, calculate_offer_discount, price_booking


class ComboPackageTests(TestCase):
    def test_totals_and_savings_use_current_service_prices(self):
        first = Service.objects.create(
            name="Cut",
            category=Service.Category.UNISEX,
            duration_minutes=30,
            price=Decimal("25.00"),
        )
        second = Service.objects.create(
            name="Style",
            category=Service.Category.UNISEX,
            duration_minutes=20,
            price=Decimal("15.00"),
        )
        combo = ComboPackage.objects.create(name="Cut and style", combo_price=Decimal("32.00"))
        combo.services.add(first, second)

        self.assertEqual(combo.current_service_total, Decimal("40.00"))
        self.assertEqual(combo.savings_amount, Decimal("8.00"))
        self.assertEqual(combo.savings_percentage, Decimal("20.00"))

        first.price = Decimal("35.00")
        first.save(update_fields=["price"])
        combo.refresh_from_db()
        self.assertEqual(combo.current_service_total, Decimal("50.00"))
        self.assertEqual(combo.combo_price, Decimal("32.00"))

    def test_empty_combo_total_and_savings_percentage_are_zero(self):
        combo = ComboPackage.objects.create(name="Empty", combo_price=Decimal("10.00"))

        self.assertEqual(combo.current_service_total, Decimal("0.00"))
        self.assertEqual(combo.savings_percentage, Decimal("0.00"))

    def test_combo_price_above_individual_total_does_not_report_negative_savings(self):
        service = Service.objects.create(
            name="Wash",
            category=Service.Category.UNISEX,
            duration_minutes=20,
            price=Decimal("10.00"),
        )
        combo = ComboPackage.objects.create(name="Premium", combo_price=Decimal("15.00"))
        combo.services.add(service)

        self.assertEqual(combo.savings_amount, Decimal("0.00"))
        self.assertEqual(combo.savings_percentage, Decimal("0.00"))


class PricingServiceTests(TestCase):
    def setUp(self):
        self.service = Service.objects.create(
            name="Color",
            category=Service.Category.UNISEX,
            duration_minutes=45,
            price=Decimal("100.00"),
        )

    def test_percentage_and_fixed_discounts_respect_minimum_and_cap(self):
        offer = Offer.objects.create(
            name="20 percent",
            discount_type=Offer.DiscountType.PERCENTAGE,
            discount_value=Decimal("20.00"),
            minimum_booking_amount=Decimal("50.00"),
            start_date=date(2026, 1, 1),
            end_date=date(2027, 1, 1),
        )
        self.assertEqual(
            calculate_offer_discount(offer, Decimal("100.00"), at=date(2026, 12, 28)),
            Decimal("20.00"),
        )
        offer.discount_type = Offer.DiscountType.FIXED
        offer.discount_value = Decimal("150.00")
        offer.save()
        self.assertEqual(
            price_booking([self.service], offer=offer, at=date(2026, 12, 28))[1],
            Decimal("0.00"),
        )

    def test_offer_rejects_invalid_date_or_minimum(self):
        offer = Offer.objects.create(
            name="Future offer",
            discount_type=Offer.DiscountType.FIXED,
            discount_value=Decimal("10.00"),
            minimum_booking_amount=Decimal("200.00"),
            start_date=date(2027, 1, 1),
            end_date=date(2027, 1, 31),
        )
        with self.assertRaises(PricingError):
            calculate_offer_discount(offer, Decimal("100.00"), at=date(2026, 12, 28))

    def test_combo_pricing_cannot_stack_a_standard_offer(self):
        combo = ComboPackage.objects.create(name="Color package", combo_price=Decimal("80.00"))
        combo.services.add(self.service)
        offer = Offer.objects.create(
            name="Discount",
            discount_type=Offer.DiscountType.FIXED,
            discount_value=Decimal("10.00"),
            start_date=date(2026, 1, 1),
            end_date=date(2027, 1, 1),
        )

        with self.assertRaises(PricingError):
            price_booking([self.service], offer=offer, combo=combo, at=date(2026, 12, 28))
