import re
import string
from decimal import Decimal

from django.db import migrations

MULTIPLIERS = {"SILVER": Decimal("1.00"), "GOLD": Decimal("1.30"), "PREMIUM": Decimal("1.60")}
LABEL_RE = re.compile(r"([A-Za-z]{1,2})\s*(\d{1,3})")


def category(index, rows):
    if index >= rows - 2:
        return "PREMIUM"
    if index < 3:
        return "SILVER"
    return "GOLD"


def build_seat_maps(apps, schema_editor):
    """Give every screen a seat grid and every show its seat rows.

    Seats booked through the old per-show Seat/SeatBooking tables become BOOKED
    ShowSeats on the matching grid seat, linked to the booking they were grouped into.
    """
    Screen = apps.get_model("movies", "Screen")
    Show = apps.get_model("movies", "Show")
    LegacySeat = apps.get_model("movies", "Seat")
    SeatBooking = apps.get_model("movies", "SeatBooking")
    Seat = apps.get_model("bookings", "Seat")
    ShowSeat = apps.get_model("bookings", "ShowSeat")

    for screen in Screen.objects.all():
        Seat.objects.bulk_create(
            [
                Seat(
                    screen=screen,
                    row_label=row,
                    number=number,
                    category=category(index, screen.rows),
                    price_multiplier=MULTIPLIERS[category(index, screen.rows)],
                )
                for index, row in enumerate(string.ascii_uppercase[: screen.rows])
                for number in range(1, screen.seats_per_row + 1)
            ],
            ignore_conflicts=True,
        )

    seat_ids = {}
    for seat_id, screen_id in Seat.objects.values_list("id", "screen_id"):
        seat_ids.setdefault(screen_id, []).append(seat_id)
    for show in Show.objects.all().iterator():
        ShowSeat.objects.bulk_create(
            [ShowSeat(show_id=show.id, seat_id=s) for s in seat_ids.get(show.screen_id, [])],
            ignore_conflicts=True,
        )

    bookings_by_seat = dict(SeatBooking.objects.values_list("seat_id", "booking_id"))
    for legacy in LegacySeat.objects.select_related("show").filter(is_booked=True):
        booking_id = bookings_by_seat.get(legacy.id)
        match = LABEL_RE.fullmatch(legacy.seat_number.strip())
        if not booking_id or not match:
            continue
        seat, _ = Seat.objects.get_or_create(
            screen_id=legacy.show.screen_id,
            row_label=match.group(1).upper(),
            number=int(match.group(2)),
        )
        ShowSeat.objects.update_or_create(
            show_id=legacy.show_id,
            seat=seat,
            defaults={"status": "BOOKED", "booking_id": booking_id},
        )


class Migration(migrations.Migration):
    dependencies = [
        ("bookings", "0002_seat_map"),
    ]

    operations = [
        migrations.RunPython(build_seat_maps, migrations.RunPython.noop),
    ]
