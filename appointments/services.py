from datetime import date, datetime, timedelta
from decimal import Decimal
from zoneinfo import ZoneInfo

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import DatabaseError, IntegrityError, transaction
from django.db.models import F, Sum
from django.utils import timezone

from accounts.models import User
from accounts.permissions import is_owner
from catalog.models import ComboPackage, Offer, Service
from catalog.pricing import PricingError, price_booking
from core.services import notify_appointment_event, notify_payment_verified
from team.models import StaffAvailability, StaffProfile
from team.services import staff_for_service

from .models import (
    Appointment,
    AppointmentService,
    AppointmentStatusHistory,
    Payment,
    Refund,
)
from .scheduling import RESERVED_APPOINTMENT_STATUSES, SchedulingError, get_schedule_options


class AppointmentOperationError(ValueError):
    pass


class AppointmentPermissionError(PermissionError):
    pass


def _require_customer(user):
    if not user.is_authenticated or not user.is_active or user.role != User.Role.CUSTOMER:
        raise AppointmentPermissionError("Only active customers can create bookings.")
    if not user.is_email_verified:
        raise AppointmentPermissionError("Verify your email before booking.")


def _lock_user(user_id):
    if connection_vendor_sqlite():
        User.objects.filter(pk=user_id).update(updated_at=F("updated_at"))
    try:
        return User.objects.select_for_update().get(pk=user_id)
    except User.DoesNotExist as exc:
        raise AppointmentPermissionError("The account is no longer available.") from exc


def _active_services(service_ids, *, lock=False):
    try:
        supplied_ids = list(service_ids)
        if any(isinstance(service_id, bool) for service_id in supplied_ids):
            raise ValueError
        service_ids = [int(service_id) for service_id in supplied_ids]
    except (TypeError, ValueError) as exc:
        raise AppointmentOperationError("Selected service IDs are invalid.") from exc
    if not service_ids or len(service_ids) != len(set(service_ids)):
        raise AppointmentOperationError("Choose one or more distinct services.")
    queryset = Service.objects.filter(pk__in=service_ids, is_active=True)
    if lock:
        queryset = queryset.select_for_update().order_by("pk")
    services = list(queryset)
    if len(services) != len(service_ids):
        raise AppointmentOperationError("One or more selected services are unavailable.")
    by_id = {service.pk: service for service in services}
    return [by_id[service_id] for service_id in service_ids]


def schedule_options(
    service_ids,
    appointment_date,
    preferred_staff=None,
    not_before=None,
    limit=5,
):
    services = _active_services(service_ids)
    if isinstance(appointment_date, str):
        try:
            appointment_date = date.fromisoformat(appointment_date)
        except ValueError as exc:
            raise AppointmentOperationError("Appointment date must use YYYY-MM-DD.") from exc
    if not isinstance(appointment_date, date) or isinstance(appointment_date, datetime):
        raise AppointmentOperationError("Appointment date must use YYYY-MM-DD.")
    if isinstance(not_before, str):
        not_before = _parse_aware_datetime(not_before)
    try:
        return get_schedule_options(
            services,
            appointment_date,
            preferred_staff=preferred_staff,
            not_before=not_before,
            limit=limit,
        )
    except SchedulingError as exc:
        raise AppointmentOperationError(str(exc)) from exc


def _parse_aware_datetime(value):
    if isinstance(value, datetime):
        parsed = value
    elif isinstance(value, str):
        try:
            parsed = datetime.fromisoformat(value)
        except ValueError as exc:
            raise AppointmentOperationError("Schedule times must be ISO datetimes.") from exc
    else:
        raise AppointmentOperationError("Schedule times must be ISO datetimes.")
    if timezone.is_naive(parsed):
        raise AppointmentOperationError("Schedule datetimes must include a timezone.")
    return parsed


def _schedule_rows(services, appointment_date, schedule):
    if not isinstance(schedule, list) or len(schedule) != len(services):
        raise AppointmentOperationError("A complete schedule is required.")
    local_zone = ZoneInfo(settings.TIME_ZONE)
    normalized = []
    for position, (service, item) in enumerate(zip(services, schedule)):
        if not isinstance(item, dict):
            raise AppointmentOperationError("Each scheduled service must be an object.")
        try:
            item_position = int(item.get("position", position))
            item_service_id = int(item.get("service_id"))
        except (TypeError, ValueError) as exc:
            raise AppointmentOperationError("Schedule service identifiers are invalid.") from exc
        if item_position != position or item_service_id != service.pk:
            raise AppointmentOperationError("The schedule service order does not match the booking.")
        start = _parse_aware_datetime(item.get("start"))
        end = _parse_aware_datetime(item.get("end"))
        start_local = timezone.localtime(start, local_zone)
        end_local = timezone.localtime(end, local_zone)
        if start_local.date() != appointment_date or end_local.date() != appointment_date:
            raise AppointmentOperationError("Every service must be scheduled on the appointment date.")
        if end - start != timedelta(minutes=service.duration_minutes):
            raise AppointmentOperationError("A scheduled duration does not match the selected service.")
        if start < timezone.now():
            raise AppointmentOperationError("Appointments cannot be scheduled in the past.")

        try:
            staff = StaffProfile.objects.select_related("user").get(
                pk=item.get("staff_id"),
                user__role=User.Role.STAFF,
                user__is_active=True,
                is_active=True,
                is_on_leave=False,
            )
        except (StaffProfile.DoesNotExist, TypeError, ValueError) as exc:
            raise AppointmentOperationError("The selected specialist is unavailable.") from exc
        if not staff_for_service(service, staff.pk).exists():
            raise AppointmentOperationError("The selected specialist is not qualified for a service.")

        availability = StaffAvailability.objects.select_for_update().filter(
            staff=staff,
            weekday=appointment_date.weekday(),
            is_active=True,
        ).first()
        if availability is None:
            raise AppointmentOperationError("The selected specialist is not working that day.")
        start_time = start_local.timetz().replace(tzinfo=None)
        end_time = end_local.timetz().replace(tzinfo=None)
        if not (availability.start_time <= start_time and end_time <= availability.end_time):
            raise AppointmentOperationError("The service falls outside working hours.")
        if (
            availability.break_start
            and availability.break_end
            and start_time < availability.break_end
            and end_time > availability.break_start
        ):
            raise AppointmentOperationError("The service overlaps the specialist's break.")
        if position and start < normalized[-1]["end"]:
            raise AppointmentOperationError("Services must follow the selected order.")
        normalized.append(
            {
                "service": service,
                "staff": staff,
                "start": start,
                "end": end,
            }
        )
    return normalized


def _assert_no_staff_conflicts(schedule_rows, exclude_appointment_id=None):
    for row in schedule_rows:
        conflicts = AppointmentService.objects.filter(
            assigned_staff=row["staff"],
            appointment__appointment_date=timezone.localtime(
                row["start"],
                ZoneInfo(settings.TIME_ZONE),
            ).date(),
            appointment__status__in=RESERVED_APPOINTMENT_STATUSES,
            scheduled_start__lt=row["end"],
            scheduled_end__gt=row["start"],
        )
        if exclude_appointment_id is not None:
            conflicts = conflicts.exclude(appointment_id=exclude_appointment_id)
        conflict = conflicts.exists()
        if conflict:
            raise AppointmentOperationError("The selected specialist's time slot was just reserved.")


def create_booking(
    customer,
    service_ids,
    appointment_date,
    *,
    schedule,
    offer_id=None,
    combo_id=None,
):
    _require_customer(customer)
    if isinstance(appointment_date, str):
        try:
            appointment_date = date.fromisoformat(appointment_date)
        except ValueError as exc:
            raise AppointmentOperationError("Appointment date must use YYYY-MM-DD.") from exc
    if not isinstance(appointment_date, date) or isinstance(appointment_date, datetime):
        raise AppointmentOperationError("Appointment date must use YYYY-MM-DD.")

    combo = None
    if combo_id is not None:
        try:
            combo = ComboPackage.objects.prefetch_related("services").get(pk=combo_id)
        except ComboPackage.DoesNotExist as exc:
            raise AppointmentOperationError("The selected combo package is unavailable.") from exc
        service_ids = list(combo.services.filter(is_active=True).values_list("pk", flat=True))
    services = _active_services(service_ids)
    try:
        with transaction.atomic():
            customer = _lock_user(customer.pk)
            _require_customer(customer)
            rows = _schedule_rows(services, appointment_date, schedule)
            staff_ids = sorted({row["staff"].pk for row in rows})
            list(
                StaffProfile.objects.select_for_update()
                .filter(pk__in=staff_ids)
                .order_by("pk")
            )
            if connection_vendor_sqlite():
                StaffProfile.objects.filter(pk__in=staff_ids).update(is_active=F("is_active"))

            if combo_id is not None:
                try:
                    combo = ComboPackage.objects.select_for_update().get(pk=combo_id)
                except ComboPackage.DoesNotExist as exc:
                    raise AppointmentOperationError(
                        "The selected combo package is unavailable."
                    ) from exc
                current_combo_service_ids = list(
                    combo.services.filter(is_active=True).values_list("pk", flat=True)
                )
                if current_combo_service_ids != [service.pk for service in services]:
                    raise AppointmentOperationError(
                        "The combo package services changed; refresh the schedule."
                    )

            services = _active_services([service.pk for service in services], lock=True)
            offer = None
            if offer_id is not None:
                try:
                    offer = Offer.objects.select_for_update().get(pk=offer_id)
                except Offer.DoesNotExist as exc:
                    raise AppointmentOperationError("The selected offer is unavailable.") from exc
            try:
                services, total_amount = price_booking(
                    services,
                    offer=offer,
                    combo=combo,
                    at=appointment_date,
                )
            except PricingError as exc:
                raise AppointmentOperationError(str(exc)) from exc
            total_duration = sum(service.duration_minutes for service in services)
            if total_amount > Decimal("99999999.99"):
                raise AppointmentOperationError("The booking amount exceeds the supported range.")
            if total_duration > 32767:
                raise AppointmentOperationError("The booking duration exceeds the supported range.")

            rows = _schedule_rows(services, appointment_date, schedule)
            _assert_no_staff_conflicts(rows)

            appointment = Appointment.objects.create(
                customer=customer,
                appointment_date=appointment_date,
                status=Appointment.Status.PENDING,
                total_amount=total_amount,
                total_duration_minutes=total_duration,
            )
            AppointmentStatusHistory.objects.create(
                appointment=appointment,
                status=Appointment.Status.PENDING,
                changed_by=customer,
                reason="Booking submitted",
            )
            AppointmentService.objects.bulk_create(
                [
                    AppointmentService(
                        appointment=appointment,
                        service=row["service"],
                        service_name_snapshot=row["service"].name,
                        assigned_staff=row["staff"],
                        staff_name_snapshot=(
                            row["staff"].full_name
                            or row["staff"].user.get_full_name()
                            or row["staff"].user.username
                        ),
                        price_snapshot=row["service"].price,
                        duration_minutes_snapshot=row["service"].duration_minutes,
                        scheduled_start=row["start"],
                        scheduled_end=row["end"],
                        position=position,
                    )
                    for position, row in enumerate(rows)
                ]
            )
            notify_appointment_event(appointment, "submitted")
    except (IntegrityError, DatabaseError) as exc:
        raise AppointmentOperationError(
            "The booking could not be reserved; refresh availability and try again."
        ) from exc
    return appointment


def connection_vendor_sqlite():
    from django.db import connection

    return connection.vendor == "sqlite"


def _can_manage_appointment(actor, appointment):
    if (
        not actor.is_authenticated
        or not actor.is_active
        or not actor.is_email_verified
    ):
        return False
    if actor.role == User.Role.OWNER:
        return True
    if actor.role != User.Role.STAFF:
        return False
    return appointment.appointment_services.filter(assigned_staff__user=actor).exists()


def _validate_existing_schedule(appointment):
    items = list(
        appointment.appointment_services.select_related(
            "service",
            "assigned_staff__user",
        ).order_by("position")
    )
    if not items:
        raise AppointmentOperationError("This appointment has no scheduled services.")

    staff_ids = sorted({item.assigned_staff_id for item in items if item.assigned_staff_id})
    locked_profiles = {
        profile.pk: profile
        for profile in StaffProfile.objects.select_for_update()
        .select_related("user")
        .filter(pk__in=staff_ids)
        .order_by("pk")
    }
    rows = []
    previous_end = None
    for item in items:
        if item.assigned_staff_id is None:
            raise AppointmentOperationError("A specialist must be assigned before confirmation.")
        staff = locked_profiles.get(item.assigned_staff_id)
        if (
            staff is None
            or not staff.is_active
            or staff.is_on_leave
            or not staff.user.is_active
            or staff.user.role != User.Role.STAFF
        ):
            raise AppointmentOperationError("An assigned specialist is no longer available.")
        if not item.service.is_active or not staff_for_service(item.service, staff.pk).exists():
            raise AppointmentOperationError("An assigned specialist is no longer qualified.")
        if item.scheduled_end - item.scheduled_start != timedelta(
            minutes=item.duration_minutes_snapshot
        ):
            raise AppointmentOperationError("A scheduled service duration is no longer valid.")
        if item.scheduled_start < timezone.now():
            raise AppointmentOperationError("A past appointment cannot be confirmed.")

        local_start = timezone.localtime(item.scheduled_start, ZoneInfo(settings.TIME_ZONE))
        local_end = timezone.localtime(item.scheduled_end, ZoneInfo(settings.TIME_ZONE))
        if (
            local_start.date() != appointment.appointment_date
            or local_end.date() != appointment.appointment_date
        ):
            raise AppointmentOperationError("The scheduled service date is inconsistent.")
        availability = StaffAvailability.objects.select_for_update().filter(
            staff=staff,
            weekday=appointment.appointment_date.weekday(),
            is_active=True,
        ).first()
        if availability is None:
            raise AppointmentOperationError("An assigned specialist is not working that day.")
        start_time = local_start.timetz().replace(tzinfo=None)
        end_time = local_end.timetz().replace(tzinfo=None)
        if not (availability.start_time <= start_time and end_time <= availability.end_time):
            raise AppointmentOperationError("A scheduled service falls outside working hours.")
        if (
            availability.break_start
            and availability.break_end
            and start_time < availability.break_end
            and end_time > availability.break_start
        ):
            raise AppointmentOperationError("A scheduled service overlaps a specialist's break.")
        if previous_end and item.scheduled_start < previous_end:
            raise AppointmentOperationError("Appointment services are no longer in sequence.")
        rows.append(
            {
                "staff": staff,
                "start": item.scheduled_start,
                "end": item.scheduled_end,
            }
        )
        previous_end = item.scheduled_end
    _assert_no_staff_conflicts(rows, exclude_appointment_id=appointment.pk)


TRANSITIONS = {
    Appointment.Status.PENDING: {
        Appointment.Status.CONFIRMED: "confirmed",
        Appointment.Status.REJECTED: "rejected",
    },
    Appointment.Status.CONFIRMED: {
        Appointment.Status.IN_PROGRESS: "started",
    },
    Appointment.Status.IN_PROGRESS: {
        Appointment.Status.COMPLETED: "completed",
    },
}


def transition_appointment(actor, appointment_id, new_status, rejection_reason=""):
    with transaction.atomic():
        if not actor.is_authenticated:
            raise AppointmentPermissionError("You cannot manage this appointment.")
        actor = _lock_user(actor.pk)
        if connection_vendor_sqlite():
            Appointment.objects.filter(pk=appointment_id).update(updated_at=F("updated_at"))
        try:
            appointment = Appointment.objects.select_for_update().get(pk=appointment_id)
        except Appointment.DoesNotExist as exc:
            raise AppointmentOperationError("Appointment not found.") from exc
        if not _can_manage_appointment(actor, appointment):
            raise AppointmentPermissionError("You cannot manage this appointment.")
        permitted = TRANSITIONS.get(appointment.status, {})
        event = permitted.get(new_status)
        if event is None:
            raise AppointmentOperationError("This appointment status transition is not allowed.")
        if new_status == Appointment.Status.CONFIRMED:
            _validate_existing_schedule(appointment)
        if new_status == Appointment.Status.REJECTED:
            rejection_reason = rejection_reason.strip()
            if not rejection_reason:
                raise AppointmentOperationError("A rejection reason is required.")
            appointment.rejection_reason = rejection_reason
        previous_status = appointment.status
        appointment.status = new_status
        appointment.save(update_fields=["status", "rejection_reason", "updated_at"])
        AppointmentStatusHistory.objects.create(
            appointment=appointment,
            previous_status=previous_status,
            status=new_status,
            changed_by=actor,
            reason=rejection_reason,
        )
        appointment_service_status = {
            Appointment.Status.CONFIRMED: AppointmentService.Status.CONFIRMED,
            Appointment.Status.IN_PROGRESS: AppointmentService.Status.IN_PROGRESS,
            Appointment.Status.COMPLETED: AppointmentService.Status.COMPLETED,
            Appointment.Status.REJECTED: AppointmentService.Status.CANCELLED,
        }[new_status]
        appointment.appointment_services.update(status=appointment_service_status)
        notify_appointment_event(appointment, event, rejection_reason)
    return appointment


def cancel_appointment(customer, appointment_id, reason=""):
    with transaction.atomic():
        if not customer.is_authenticated:
            raise AppointmentPermissionError("You cannot cancel this appointment.")
        customer = _lock_user(customer.pk)
        if connection_vendor_sqlite():
            Appointment.objects.filter(pk=appointment_id).update(updated_at=F("updated_at"))
        try:
            appointment = Appointment.objects.select_for_update().get(pk=appointment_id)
        except Appointment.DoesNotExist as exc:
            raise AppointmentOperationError("Appointment not found.") from exc
        if (
            customer.role != User.Role.CUSTOMER
            or not customer.is_active
            or not customer.is_email_verified
            or appointment.customer_id != customer.pk
        ):
            raise AppointmentPermissionError("You cannot cancel this appointment.")
        if appointment.status not in {
            Appointment.Status.PENDING,
            Appointment.Status.CONFIRMED,
        }:
            raise AppointmentOperationError("This appointment cannot be cancelled.")
        first_service = appointment.appointment_services.order_by("scheduled_start").first()
        if first_service is None:
            raise AppointmentOperationError("This appointment has no scheduled services.")
        if first_service.scheduled_start - timezone.now() < timedelta(hours=2):
            raise AppointmentOperationError("Cancel at least two hours before the appointment.")
        previous_status = appointment.status
        appointment.status = Appointment.Status.CANCELLED
        appointment.cancellation_reason = reason.strip()
        appointment.save(update_fields=["status", "cancellation_reason", "updated_at"])
        AppointmentStatusHistory.objects.create(
            appointment=appointment,
            previous_status=previous_status,
            status=Appointment.Status.CANCELLED,
            changed_by=customer,
            reason=appointment.cancellation_reason,
        )
        appointment.appointment_services.update(status=AppointmentService.Status.CANCELLED)
        notify_appointment_event(appointment, "cancelled", appointment.cancellation_reason)
    return appointment


def can_cancel_appointment(customer, appointment):
    if (
        not customer.is_authenticated
        or not customer.is_active
        or customer.role != User.Role.CUSTOMER
        or not customer.is_email_verified
        or appointment.customer_id != customer.pk
        or appointment.status
        not in {Appointment.Status.PENDING, Appointment.Status.CONFIRMED}
    ):
        return False
    first_service = appointment.appointment_services.order_by("scheduled_start").first()
    return bool(
        first_service
        and first_service.scheduled_start - timezone.now() >= timedelta(hours=2)
    )


class PaymentOperationError(ValueError):
    pass


def submit_payment(customer, appointment_id, method, *, utr="", proof=None):
    if (
        not customer.is_authenticated
        or not customer.is_active
        or customer.role != User.Role.CUSTOMER
        or not customer.is_email_verified
    ):
        raise AppointmentPermissionError("Only customers can submit appointment payments.")
    if proof:
        try:
            from accounts.validators import validate_profile_image

            validate_profile_image(proof)
        except ValidationError as exc:
            raise PaymentOperationError("; ".join(exc.messages)) from exc
    if not isinstance(utr, str) or len(utr.strip()) > 100:
        raise PaymentOperationError("UPI references must be 100 characters or fewer.")
    try:
        with transaction.atomic():
            customer = _lock_user(customer.pk)
            if (
                not customer.is_active
                or customer.role != User.Role.CUSTOMER
                or not customer.is_email_verified
            ):
                raise AppointmentPermissionError("Only verified customers can submit payment.")
            if connection_vendor_sqlite():
                Appointment.objects.filter(pk=appointment_id).update(
                    updated_at=F("updated_at")
                )
            appointment = Appointment.objects.select_for_update().get(
                pk=appointment_id,
                customer=customer,
            )
            if appointment.status == Appointment.Status.PENDING:
                raise PaymentOperationError("Payment is unavailable until the appointment is confirmed.")
            if appointment.status in {
                Appointment.Status.REJECTED,
                Appointment.Status.CANCELLED,
            }:
                raise PaymentOperationError("Payment is unavailable for this appointment.")
            if method not in Payment.Method.values:
                raise PaymentOperationError("Select a valid payment method.")
            if appointment.total_amount <= 0:
                raise PaymentOperationError("There is no amount due for this appointment.")
            if appointment.payments.exists():
                raise PaymentOperationError(
                    "A payment record already exists for this appointment."
                )
            payment = Payment.objects.create(
                appointment=appointment,
                amount=appointment.total_amount,
                method=method,
                status=Payment.Status.UNPAID,
                upi_transaction_reference=utr.strip() if method == Payment.Method.UPI else "",
                payment_proof=proof if method == Payment.Method.UPI else "",
            )
    except Appointment.DoesNotExist as exc:
        raise AppointmentPermissionError("You cannot submit payment for this appointment.") from exc
    return payment


def verify_payment(actor, payment_id):
    if not actor.is_authenticated:
        raise AppointmentPermissionError("You cannot verify this payment.")
    actor = _lock_user(actor.pk)
    appointment_id = Payment.objects.filter(pk=payment_id).values_list(
        "appointment_id",
        flat=True,
    ).first()
    if appointment_id is None:
        raise PaymentOperationError("Payment not found.")
    with transaction.atomic():
        if connection_vendor_sqlite():
            Appointment.objects.filter(pk=appointment_id).update(updated_at=F("updated_at"))
        try:
            appointment = Appointment.objects.select_for_update().get(pk=appointment_id)
        except Appointment.DoesNotExist as exc:
            raise PaymentOperationError("Appointment not found.") from exc
        if connection_vendor_sqlite():
            Payment.objects.filter(pk=payment_id).update(updated_at=F("updated_at"))
        try:
            payment = (
                Payment.objects.select_for_update()
                .select_related("appointment__customer")
                .get(pk=payment_id)
            )
        except Payment.DoesNotExist as exc:
            raise PaymentOperationError("Payment not found.") from exc
        payment.appointment = appointment
        if not _can_manage_appointment(actor, payment.appointment):
            raise AppointmentPermissionError("You cannot verify this payment.")
        if appointment.status == Appointment.Status.PENDING:
            raise PaymentOperationError("Payments cannot be verified for pending appointments.")
        if         appointment.status in {
            Appointment.Status.REJECTED,
            Appointment.Status.CANCELLED,
        }:
            raise PaymentOperationError(
                "Payments cannot be verified for rejected or cancelled appointments."
            )
        if payment.status == Payment.Status.PAID:
            raise PaymentOperationError("This payment has already been verified.")
        payment.status = Payment.Status.PAID
        payment.verified_by = actor
        payment.verified_at = timezone.now()
        payment.save(update_fields=["status", "verified_by", "verified_at", "updated_at"])
        notify_payment_verified(payment)
    return payment


def salon_revenue(actor, start_date=None, end_date=None):
    if (
        not actor.is_authenticated
        or not User.objects.filter(
            pk=actor.pk,
            role=User.Role.OWNER,
            is_active=True,
            is_email_verified=True,
        ).exists()
    ):
        raise AppointmentPermissionError("Owner permission is required for revenue reports.")
    payments = Payment.objects.filter(
        status=Payment.Status.PAID,
        appointment__status=Appointment.Status.COMPLETED,
    )
    if start_date:
        payments = payments.filter(appointment__appointment_date__gte=start_date)
    if end_date:
        payments = payments.filter(appointment__appointment_date__lte=end_date)
    return payments.aggregate(total=Sum("amount"))["total"] or Decimal("0.00")


def create_refund_record(actor, payment_id, amount, reason=""):
    from decimal import InvalidOperation

    try:
        if isinstance(amount, float):
            raise InvalidOperation
        amount = Decimal(str(amount))
    except (ArithmeticError, TypeError, ValueError) as exc:
        raise PaymentOperationError("Refund amount must be a decimal value.") from exc
    if not amount.is_finite() or amount <= 0:
        raise PaymentOperationError("Refund amount must be positive.")
    try:
        amount = amount.quantize(Decimal("0.01"))
    except InvalidOperation as exc:
        raise PaymentOperationError("Refund amount is outside the supported range.") from exc
    if amount <= 0 or amount > Decimal("99999999.99"):
        raise PaymentOperationError("Refund amount is outside the supported range.")
    with transaction.atomic():
        if not actor.is_authenticated:
            raise AppointmentPermissionError("Owner permission is required.")
        actor = _lock_user(actor.pk)
        if not is_owner(actor):
            raise AppointmentPermissionError("Owner permission is required.")
        if connection_vendor_sqlite():
            Payment.objects.filter(pk=payment_id).update(updated_at=F("updated_at"))
        try:
            payment = Payment.objects.select_for_update().get(pk=payment_id)
        except Payment.DoesNotExist as exc:
            raise PaymentOperationError("Payment not found.") from exc
        if payment.status != Payment.Status.PAID:
            raise PaymentOperationError("Only verified payments may have refund records.")
        existing_refunds = payment.refunds.filter(
            status__in=[Refund.Status.REQUESTED, Refund.Status.PROCESSED]
        ).aggregate(total=Sum("amount"))["total"] or Decimal("0.00")
        if existing_refunds + amount > payment.amount:
            raise PaymentOperationError("Refund records cannot exceed the payment amount.")
        return Refund.objects.create(
            payment=payment,
            amount=amount,
            reason=reason.strip(),
        )


def visible_appointments(user):
    if not user.is_authenticated or not user.is_active or not user.is_email_verified:
        return Appointment.objects.none()
    if user.role == User.Role.OWNER:
        return Appointment.objects.all()
    if user.role == User.Role.CUSTOMER:
        return Appointment.objects.filter(customer=user)
    if user.role == User.Role.STAFF:
        return Appointment.objects.filter(
            appointment_services__assigned_staff__user=user
        ).distinct()
    return Appointment.objects.none()
