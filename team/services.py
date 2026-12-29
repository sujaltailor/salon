import logging

from django.contrib.auth import get_user_model
from django.db import IntegrityError, transaction
from django.utils import timezone

from accounts.models import AccountToken
from accounts.permissions import is_owner, is_staff_member
from accounts.tokens import AccountEmailError, issue_account_token, send_account_token_email
from .forms import StaffAccountForm, StaffConversionForm
from .models import StaffProfile, StaffSpecialty

logger = logging.getLogger(__name__)
User = get_user_model()


class StaffOperationError(Exception):
    pass


def _require_owner(actor):
    if not is_owner(actor):
        raise StaffOperationError("Owner permission is required.")


def _replace_specialties(profile, specialties):
    StaffSpecialty.objects.filter(staff=profile).delete()
    StaffSpecialty.objects.bulk_create(
        [StaffSpecialty(staff=profile, specialty=specialty) for specialty in specialties]
    )


def create_staff(actor, data):
    _require_owner(actor)
    form = StaffAccountForm(data)
    if not form.is_valid():
        raise StaffOperationError(form.errors.as_json())
    values = form.cleaned_data
    try:
        with transaction.atomic():
            user = User.objects.create_user(
                username=values["username"],
                email=values["email"],
                mobile_number=values["mobile_number"],
                password=values["password"],
                role=User.Role.STAFF,
                is_active=True,
                is_email_verified=False,
            )
            profile = StaffProfile.objects.create(
                user=user,
                full_name=values["full_name"],
                date_joined=timezone.localdate(),
            )
            _replace_specialties(profile, values["specialty_ids"])
            raw_token = issue_account_token(
                user,
                AccountToken.Purpose.EMAIL_VERIFICATION,
            )
    except IntegrityError as exc:
        raise StaffOperationError("Staff details conflict with an existing account.") from exc

    try:
        send_account_token_email(
            user,
            AccountToken.Purpose.EMAIL_VERIFICATION,
            raw_token,
        )
    except AccountEmailError:
        logger.exception("Could not send staff account verification email.")
        raise StaffOperationError("Staff account was created, but verification email failed.")
    return profile


def convert_customer_to_staff(actor, user_id, data):
    _require_owner(actor)
    try:
        existing_user = User.objects.get(pk=user_id)
    except User.DoesNotExist as exc:
        raise StaffOperationError("Account not found.") from exc
    form = StaffConversionForm(data, user=existing_user)
    if not form.is_valid():
        raise StaffOperationError(form.errors.as_json())
    values = form.cleaned_data
    try:
        with transaction.atomic():
            user = User.objects.select_for_update().get(pk=user_id)
            if user.role != User.Role.CUSTOMER:
                raise StaffOperationError("Only customer accounts can be converted to staff.")
            if user.mobile_number != values["mobile_number"]:
                user.mobile_number = values["mobile_number"]
            user.role = User.Role.STAFF
            user.save(update_fields=["mobile_number", "role", "updated_at"])
            profile, _ = StaffProfile.objects.get_or_create(
                user=user,
                defaults={
                    "full_name": values["full_name"],
                    "date_joined": timezone.localdate(),
                },
            )
            profile.full_name = values["full_name"] or profile.full_name
            profile.is_active = user.is_active
            profile.save()
            _replace_specialties(profile, values["specialty_ids"])
    except User.DoesNotExist as exc:
        raise StaffOperationError("Account not found.") from exc
    except IntegrityError as exc:
        raise StaffOperationError("Staff details conflict with an existing account.") from exc
    return profile


def set_staff_active(actor, user_id, is_active):
    _require_owner(actor)
    if not isinstance(is_active, bool):
        raise StaffOperationError("is_active must be a boolean.")
    with transaction.atomic():
        try:
            user = (
                User.objects.select_for_update()
                .select_related("staff_profile")
                .get(pk=user_id)
            )
        except User.DoesNotExist as exc:
            raise StaffOperationError("Staff account not found.") from exc
        if user.role != User.Role.STAFF:
            raise StaffOperationError("Only staff accounts can be activated or deactivated.")
        user.is_active = is_active
        user.save(update_fields=["is_active", "updated_at"])
        try:
            profile = user.staff_profile
        except StaffProfile.DoesNotExist as exc:
            raise StaffOperationError("The staff account has no staff profile.") from exc
        profile.is_active = is_active
        profile.save(update_fields=["is_active", "updated_at"])
    return profile


def set_staff_leave(actor, user_id, is_on_leave):
    if not is_owner(actor):
        if not is_staff_member(actor) or actor.pk != user_id:
            raise StaffOperationError("Only the Owner or the staff member can update leave status.")
    try:
        profile = StaffProfile.objects.get(user_id=user_id)
    except StaffProfile.DoesNotExist as exc:
        raise StaffOperationError("Staff profile not found.") from exc
    profile.is_on_leave = is_on_leave
    profile.save(update_fields=["is_on_leave", "updated_at"])
    return profile


def staff_for_service(service, preferred_staff_id=None):
    qualified = StaffProfile.objects.filter(
        user__role=User.Role.STAFF,
        user__is_active=True,
        user__is_email_verified=True,
        is_active=True,
        is_on_leave=False,
    )
    all_specialty_ids = list(service.specialties.values_list("pk", flat=True))
    required_specialty_ids = list(
        service.specialties.filter(is_active=True).values_list("pk", flat=True)
    )
    if all_specialty_ids and not required_specialty_ids:
        return StaffProfile.objects.none()
    if required_specialty_ids:
        qualified = qualified.filter(staff_specialties__specialty_id__in=required_specialty_ids)
    if preferred_staff_id is not None:
        qualified = qualified.filter(pk=preferred_staff_id)
    return qualified.distinct().order_by("pk")


def assigned_appointment_services(user):
    from appointments.models import AppointmentService
    from accounts.permissions import is_owner, is_staff_member

    if is_owner(user):
        return AppointmentService.objects.all()
    if not is_staff_member(user):
        return AppointmentService.objects.none()
    return AppointmentService.objects.filter(assigned_staff__user=user)
