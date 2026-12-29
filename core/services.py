import logging
import smtplib
from datetime import timedelta

from django.conf import settings
from django.core.mail import send_mail
from django.db import IntegrityError, transaction
from django.utils import timezone

from accounts.models import User
from .models import Notification

logger = logging.getLogger(__name__)

EVENT_COPY = {
    "submitted": ("Appointment submitted", "Your appointment request was submitted."),
    "confirmed": ("Appointment confirmed", "Your appointment has been confirmed."),
    "rejected": ("Appointment rejected", "Your appointment was rejected."),
    "started": ("Appointment started", "Your appointment is now in progress."),
    "completed": ("Appointment completed", "Your appointment has been completed."),
    "cancelled": ("Appointment cancelled", "Your appointment was cancelled."),
    "rescheduled": ("Appointment rescheduled", "Your appointment schedule changed."),
    "payment_received": ("Payment received", "Payment for the appointment was verified."),
    "payment_updated": ("Payment updated", "A payment record for the appointment changed."),
    "reminder": ("Upcoming appointment", "You have an upcoming salon appointment."),
}


def _email_notification(notification_id):
    notification = Notification.objects.select_related("recipient").get(pk=notification_id)
    try:
        send_mail(
            notification.title,
            notification.message,
            settings.DEFAULT_FROM_EMAIL,
            [notification.recipient.email],
            fail_silently=False,
        )
    except (OSError, smtplib.SMTPException, ValueError):
        logger.exception("Could not send notification email for notification %s.", notification_id)


def create_notification(
    recipient,
    title,
    message,
    event_key,
    *,
    appointment=None,
    notification_type=Notification.Type.APPOINTMENT,
    email=True,
):
    if not event_key:
        raise ValueError("A notification event key is required.")
    try:
        notification, created = Notification.objects.get_or_create(
            deduplication_key=event_key,
            defaults={
                "recipient": recipient,
                "title": title,
                "message": message,
                "notification_type": notification_type,
                "appointment": appointment,
            },
        )
    except IntegrityError:
        notification = Notification.objects.get(deduplication_key=event_key)
        created = False
    if created and email and recipient.is_active and recipient.is_email_verified:
        transaction.on_commit(lambda: _email_notification(notification.pk))
    return notification


def notify_appointment_event(appointment, event, detail=""):
    try:
        title, base_message = EVENT_COPY[event]
    except KeyError as exc:
        raise ValueError(f"Unknown appointment event: {event}") from exc
    message = f"{base_message} {detail}".strip()
    event_version = appointment.updated_at.isoformat()
    recipients = {
        appointment.customer_id: appointment.customer,
    }

    assigned_staff = User.objects.filter(
        staff_profile__appointment_services__appointment=appointment,
        role=User.Role.STAFF,
        is_active=True,
        is_email_verified=True,
    ).distinct()
    for user in assigned_staff:
        recipients[user.pk] = user

    for owner in User.objects.filter(
        role=User.Role.OWNER,
        is_active=True,
        is_email_verified=True,
    ):
        recipients[owner.pk] = owner

    for recipient in recipients.values():
        create_notification(
            recipient,
            title,
            message,
            f"appointment:{appointment.pk}:{event}:{recipient.pk}:{event_version}",
            appointment=appointment,
        )


def notify_payment_verified(payment):
    title, message = EVENT_COPY["payment_received"]
    create_notification(
        payment.appointment.customer,
        title,
        message,
        f"payment:{payment.pk}:paid:{payment.appointment.customer_id}",
        appointment=payment.appointment,
        notification_type=Notification.Type.PAYMENT,
    )
    staff_users = User.objects.filter(
        staff_profile__appointment_services__appointment=payment.appointment,
        role=User.Role.STAFF,
        is_active=True,
        is_email_verified=True,
    ).distinct()
    for staff_user in staff_users:
        create_notification(
            staff_user,
            *EVENT_COPY["payment_received"],
            f"payment:{payment.pk}:paid:staff:{staff_user.pk}",
            appointment=payment.appointment,
            notification_type=Notification.Type.PAYMENT,
        )
    for owner in User.objects.filter(
        role=User.Role.OWNER,
        is_active=True,
        is_email_verified=True,
    ):
        create_notification(
            owner,
            *EVENT_COPY["payment_updated"],
            f"payment:{payment.pk}:paid:{owner.pk}",
            appointment=payment.appointment,
            notification_type=Notification.Type.PAYMENT,
        )


def send_upcoming_appointment_reminders(window_start=None, window_end=None):
    from appointments.models import Appointment, AppointmentService

    window_start = window_start or timezone.now()
    window_end = window_end or window_start + timedelta(hours=24)
    if window_end <= window_start:
        raise ValueError("The reminder window must end after it starts.")
    bookings = (
        AppointmentService.objects.select_related("appointment__customer", "assigned_staff__user")
        .filter(
            appointment__status__in=[
                Appointment.Status.CONFIRMED,
                Appointment.Status.IN_PROGRESS,
            ],
            scheduled_start__gte=window_start,
            scheduled_start__lt=window_end,
        )
        .order_by("appointment_id", "position")
    )
    notified = 0
    seen = set()
    for booking in bookings:
        appointment = booking.appointment
        recipients = [appointment.customer]
        if booking.assigned_staff_id and booking.assigned_staff.is_active:
            recipients.append(booking.assigned_staff.user)
        for recipient in recipients:
            reminder_date = timezone.localtime(
                booking.scheduled_start,
                timezone.get_current_timezone(),
            ).date()
            key = f"appointment:{appointment.pk}:reminder:{reminder_date}:{recipient.pk}"
            before = Notification.objects.filter(deduplication_key=key).exists()
            create_notification(
                recipient,
                *EVENT_COPY["reminder"],
                key,
                appointment=appointment,
            )
            if not before and (appointment.pk, recipient.pk) not in seen:
                notified += 1
                seen.add((appointment.pk, recipient.pk))
    return notified
