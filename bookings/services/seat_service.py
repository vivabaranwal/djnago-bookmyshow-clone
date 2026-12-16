"""Seat reservation. Every change to ShowSeat.status goes through this module.

Rows are locked with SELECT ... FOR UPDATE in primary-key order, so two requests
for overlapping seats queue up instead of deadlocking, and every operation is
all-or-nothing inside one transaction.
"""

from datetime import timedelta
from decimal import ROUND_HALF_UP, Decimal
from functools import wraps

from django.conf import settings
from django.db import IntegrityError, OperationalError, connection, transaction
from django.utils import timezone

from bookings.models import SeatHold, ShowSeat

Status = ShowSeat.Status


class SeatError(Exception):
    """A rule violation with a message that can be shown to the user."""


class SeatsUnavailable(SeatError):
    def __init__(self, labels):
        self.labels = sorted(labels)
        super().__init__(f"Sorry, these seats were just taken: {', '.join(self.labels)}")


class HoldExpired(SeatError):
    def __init__(self):
        super().__init__("Your seats were released because the 2 minute hold expired.")


class SeatsBusy(SeatError):
    def __init__(self):
        super().__init__("Those seats are being booked right now. Please try again.")


def seat_price(show_seat):
    price = show_seat.show.base_price * show_seat.seat.price_multiplier
    return price.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def release_expired_holds(show=None):
    """Free every reservation whose time is up. Returns the number of seats released."""
    now = timezone.now()
    seats = ShowSeat.objects.filter(status=Status.RESERVED, reserved_until__lte=now)
    holds = SeatHold.objects.filter(status=SeatHold.Status.ACTIVE, expires_at__lte=now)
    if show is not None:
        seats = seats.filter(show=show)
        holds = holds.filter(show=show)
    with transaction.atomic():
        # Plain UPDATEs: PostgreSQL re-checks the WHERE clause on rows another
        # transaction just changed, so a seat that was re-reserved is left alone.
        released = seats.update(
            status=Status.AVAILABLE,
            reserved_by=None,
            reserved_until=None,
            hold=None,
            updated_at=now,
        )
        holds.update(status=SeatHold.Status.EXPIRED)
    return released


def _clean_ids(seat_ids):
    try:
        ids = [int(seat_id) for seat_id in seat_ids]
    except (TypeError, ValueError) as exc:
        raise SeatError("Seat ids must be numbers.") from exc
    if not ids:
        raise SeatError("Please select at least one seat.")
    if len(ids) != len(set(ids)):
        raise SeatError("The same seat was selected twice.")
    if len(ids) > settings.MAX_SEATS_PER_BOOKING:
        raise SeatError(f"You can book at most {settings.MAX_SEATS_PER_BOOKING} seats at a time.")
    return ids


def _lock_seats(show_id, ids):
    """Lock the requested seats of one show in primary-key order."""
    with connection.cursor() as cursor:
        cursor.execute("SET LOCAL lock_timeout = '5s'")
    rows = list(
        ShowSeat.objects.select_for_update(of=("self",))
        .filter(show_id=show_id, pk__in=ids)
        .select_related("seat")
        .order_by("pk")
    )
    if len(rows) != len(set(ids)):
        raise SeatError("Some selected seats do not belong to this show.")
    return rows


def _is_free(row, now, hold=None):
    if row.status == Status.AVAILABLE:
        return True
    if row.status == Status.RESERVED:
        return row.reserved_until <= now or (hold is not None and row.hold_id == hold.pk)
    return False


def _reserve(rows, user, hold, now):
    ShowSeat.objects.filter(pk__in=[r.pk for r in rows]).update(
        status=Status.RESERVED,
        reserved_by=user,
        reserved_until=hold.expires_at,
        hold=hold,
        updated_at=now,
    )


def _release(rows, now):
    ShowSeat.objects.filter(pk__in=[r.pk for r in rows], status=Status.RESERVED).update(
        status=Status.AVAILABLE, reserved_by=None, reserved_until=None, hold=None, updated_at=now
    )


def _locked_hold(user, hold_id):
    hold = SeatHold.objects.select_for_update().filter(pk=hold_id, user=user).first()
    if hold is None:
        raise SeatError("Seat selection not found.")
    if hold.status != SeatHold.Status.ACTIVE or hold.expires_at <= timezone.now():
        raise HoldExpired()
    return hold


def _guard_locks(func):
    """Turn lock timeouts and deadlocks into a friendly 'try again' error."""

    @wraps(func)
    def wrapper(*args, **kwargs):
        try:
            return func(*args, **kwargs)
        except OperationalError as exc:
            raise SeatsBusy() from exc

    return wrapper


@_guard_locks
def hold_seats(user, show, seat_ids):
    """Reserve the seats for SEAT_HOLD_SECONDS. All of them or none."""
    ids = _clean_ids(seat_ids)
    release_expired_holds(show)
    existing = SeatHold.objects.filter(user=user, show=show, status=SeatHold.Status.ACTIVE).first()
    if existing:
        return modify_hold(user, existing.pk, ids)

    now = timezone.now()
    try:
        with transaction.atomic():
            rows = _lock_seats(show.pk, ids)
            taken = [r.seat.label for r in rows if not _is_free(r, now)]
            if taken:
                raise SeatsUnavailable(taken)
            hold = SeatHold.objects.create(
                user=user,
                show=show,
                created_at=now,
                expires_at=now + timedelta(seconds=settings.SEAT_HOLD_SECONDS),
            )
            _reserve(rows, user, hold, now)
    except IntegrityError as exc:
        # Two requests from the same user raced to create the one allowed hold.
        raise SeatsBusy() from exc
    return hold


@_guard_locks
def modify_hold(user, hold_id, seat_ids):
    """Swap the seats in a hold. Adding seats restarts the timer, up to the 5 minute cap."""
    ids = _clean_ids(seat_ids)
    with transaction.atomic():
        hold = _locked_hold(user, hold_id)
        now = timezone.now()
        current = set(hold.show_seats.values_list("pk", flat=True))
        rows = _lock_seats(hold.show_id, set(ids) | current)
        wanted = set(ids)
        to_add = [r for r in rows if r.pk in wanted and r.pk not in current]
        to_remove = [r for r in rows if r.pk in current and r.pk not in wanted]

        taken = [r.seat.label for r in to_add if not _is_free(r, now, hold)]
        if taken:
            raise SeatsUnavailable(taken)

        if to_add:
            cap = hold.created_at + timedelta(seconds=settings.SEAT_HOLD_MAX_SECONDS)
            hold.expires_at = min(now + timedelta(seconds=settings.SEAT_HOLD_SECONDS), cap)
            hold.save(update_fields=["expires_at"])
        _release(to_remove, now)
        _reserve([r for r in rows if r.pk in wanted], user, hold, now)
    return hold


@_guard_locks
def release_hold(user, hold_id):
    with transaction.atomic():
        hold = SeatHold.objects.select_for_update().filter(pk=hold_id, user=user).first()
        if hold is None or hold.status != SeatHold.Status.ACTIVE:
            return
        _release(list(hold.show_seats.select_for_update().order_by("pk")), timezone.now())
        hold.status = SeatHold.Status.CANCELLED
        hold.save(update_fields=["status"])


@_guard_locks
def confirm_hold_as_booked(hold, booking):
    """Book the seats that were paid for (booking.seat_ids).

    Normally they are still reserved by the hold. If the hold expired while the user
    was paying, the same seats are taken again as long as nobody else has them;
    otherwise HoldExpired is raised and nothing changes.
    """
    with transaction.atomic():
        now = timezone.now()
        rows = _lock_seats(booking.show_id, booking.seat_ids)
        ours = hold.pk if hold else None
        taken = [
            r.seat.label
            for r in rows
            if not (_is_free(r, now) or (r.status == Status.RESERVED and r.hold_id == ours))
        ]
        if taken:
            raise HoldExpired()
        ShowSeat.objects.filter(pk__in=[r.pk for r in rows]).update(
            status=Status.BOOKED,
            booking=booking,
            reserved_by=None,
            reserved_until=None,
            hold=None,
            updated_at=now,
        )
        if hold:
            # Seats added to the hold after the order was created were not paid for.
            _release(list(hold.show_seats.select_for_update().order_by("pk")), now)
            SeatHold.objects.filter(pk=hold.pk).update(status=SeatHold.Status.CONVERTED)
    return rows


@_guard_locks
def release_booked_seats(booking):
    """Give a cancelled booking's seats back to the show."""
    with transaction.atomic():
        rows = list(ShowSeat.objects.select_for_update().filter(booking=booking).order_by("pk"))
        ShowSeat.objects.filter(pk__in=[r.pk for r in rows]).update(
            status=Status.AVAILABLE, booking=None, updated_at=timezone.now()
        )
    return len(rows)


def hold_summary(hold):
    """Price breakdown by category, computed on the server from the database."""
    rows = list(
        hold.show_seats.select_related("seat", "show").order_by("seat__row_label", "seat__number")
    )
    categories = {}
    for row in rows:
        price = seat_price(row)
        entry = categories.setdefault(
            row.seat.category,
            {
                "category": row.seat.get_category_display(),
                "count": 0,
                "unit_price": price,
                "subtotal": Decimal(0),
            },
        )
        entry["count"] += 1
        entry["subtotal"] += price
    return {
        "seats": [row.seat.label for row in rows],
        "seat_ids": [row.pk for row in rows],
        "categories": list(categories.values()),
        "total": sum((c["subtotal"] for c in categories.values()), Decimal(0)),
    }
