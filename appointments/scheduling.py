from datetime import datetime, time, timedelta
from zoneinfo import ZoneInfo

from django.conf import settings
from django.utils import timezone

from team.models import StaffAvailability, StaffProfile
from team.services import staff_for_service

from .models import AppointmentService

SLOT_INCREMENT = timedelta(minutes=5)
RESERVED_APPOINTMENT_STATUSES = [
    "PENDING",
    "CONFIRMED",
    "IN_PROGRESS",
]


class SchedulingError(ValueError):
    pass


def _localize(appointment_date, clock_time):
    local_zone = ZoneInfo(settings.TIME_ZONE)
    naive = datetime.combine(appointment_date, clock_time)
    return timezone.make_aware(naive, local_zone)


def _intervals_for_availability(availability):
    intervals = [(availability.start_time, availability.end_time)]
    if availability.break_start and availability.break_end:
        intervals = [
            (availability.start_time, availability.break_start),
            (availability.break_end, availability.end_time),
        ]
    return [(start, end) for start, end in intervals if end > start]


def _staff_busy_intervals(staff_ids, appointment_date):
    busy = {staff_id: [] for staff_id in staff_ids}
    bookings = (
        AppointmentService.objects.filter(
            assigned_staff_id__in=staff_ids,
            appointment__appointment_date=appointment_date,
            appointment__status__in=RESERVED_APPOINTMENT_STATUSES,
        )
        .only("assigned_staff_id", "scheduled_start", "scheduled_end")
        .order_by("scheduled_start")
    )
    for booking in bookings:
        busy[booking.assigned_staff_id].append(
            (booking.scheduled_start, booking.scheduled_end)
        )
    return busy


def _candidate_slots(availability, duration, appointment_date, busy, not_before):
    local_now = timezone.localtime(timezone.now(), ZoneInfo(settings.TIME_ZONE))
    earliest = not_before
    if appointment_date == local_now.date():
        earliest = max(earliest, local_now) if earliest else local_now
    for range_start, range_end in _intervals_for_availability(availability):
        cursor = _localize(appointment_date, range_start)
        end_bound = _localize(appointment_date, range_end)
        if earliest and cursor < earliest:
            seconds_from_open = (earliest - cursor).total_seconds()
            increments = int((seconds_from_open + SLOT_INCREMENT.total_seconds() - 1) // SLOT_INCREMENT.total_seconds())
            cursor += increments * SLOT_INCREMENT
        while cursor + duration <= end_bound:
            end = cursor + duration
            if not any(cursor < busy_end and end > busy_start for busy_start, busy_end in busy):
                yield cursor, end
            cursor += SLOT_INCREMENT


def get_schedule_options(
    services,
    appointment_date,
    preferred_staff=None,
    not_before=None,
    limit=5,
):
    services = list(services)
    if not services:
        raise SchedulingError("At least one service is required.")
    if limit < 1:
        raise SchedulingError("At least one schedule option must be requested.")
    if appointment_date < timezone.localdate():
        return []
    preferred_staff = preferred_staff or {}
    eligible_by_position = []
    for position, service in enumerate(services):
        preferred_id = preferred_staff.get(position)
        eligible = list(staff_for_service(service, preferred_id))
        if not eligible:
            return []
        eligible_by_position.append(eligible)

    staff_ids = {staff.pk for group in eligible_by_position for staff in group}
    busy = _staff_busy_intervals(staff_ids, appointment_date)
    availabilities = {
        (availability.staff_id, availability.weekday): availability
        for availability in StaffAvailability.objects.filter(
            staff_id__in=staff_ids,
            weekday=appointment_date.weekday(),
            is_active=True,
        )
    }
    candidates = []
    for position, service in enumerate(services):
        by_staff = []
        for staff in eligible_by_position[position]:
            availability = availabilities.get((staff.pk, appointment_date.weekday()))
            if not availability:
                continue
            slots = list(
                _candidate_slots(
                    availability,
                    timedelta(minutes=service.duration_minutes),
                    appointment_date,
                    busy[staff.pk],
                    not_before,
                )
            )
            by_staff.append((staff, slots))
        candidates.append(by_staff)
        if not by_staff:
            return []

    results = []
    path = []
    visited = 0
    max_visited = 50000
    max_results = 200

    def search(position, previous_end):
        nonlocal visited
        if len(results) >= max_results or visited >= max_visited:
            return
        if position == len(services):
            first_start = path[0]["start"]
            last_end = path[-1]["end"]
            total_service_minutes = sum(item["duration"] for item in path)
            waiting_minutes = int((last_end - first_start).total_seconds() // 60) - total_service_minutes
            results.append(
                {
                    "services": [dict(item) for item in path],
                    "start": first_start,
                    "end": last_end,
                    "waiting_minutes": waiting_minutes,
                    "sort_key": (waiting_minutes, first_start, last_end),
                }
            )
            return

        service = services[position]
        for staff, slots in candidates[position]:
            for start, end in slots:
                visited += 1
                if visited > max_visited:
                    return
                if previous_end and start < previous_end:
                    continue
                if any(
                    item["staff_id"] == staff.pk
                    and start < item["end"]
                    and end > item["start"]
                    for item in path
                ):
                    continue
                path.append(
                    {
                        "position": position,
                        "service_id": service.pk,
                        "service_name": service.name,
                        "staff_id": staff.pk,
                        "staff_name": staff.full_name or staff.user.get_full_name() or staff.user.username,
                        "start": start,
                        "end": end,
                        "duration": service.duration_minutes,
                        "waiting_minutes_before": (
                            int((start - previous_end).total_seconds() // 60)
                            if previous_end
                            else 0
                        ),
                    }
                )
                search(position + 1, end)
                path.pop()
                if len(results) >= max_results or visited >= max_visited:
                    return

    search(0, None)
    results.sort(key=lambda result: result["sort_key"])
    return [
        {key: value for key, value in result.items() if key != "sort_key"}
        for result in results[:limit]
    ]
