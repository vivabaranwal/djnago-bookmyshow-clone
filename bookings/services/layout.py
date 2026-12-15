import string
from decimal import Decimal

from bookings.models import Seat, ShowSeat

CATEGORY_MULTIPLIERS = {
    Seat.Category.SILVER: Decimal("1.00"),
    Seat.Category.GOLD: Decimal("1.30"),
    Seat.Category.PREMIUM: Decimal("1.60"),
}


def category_for_row(index, rows):
    """Front three rows are Silver, the last two Premium, the rest Gold."""
    if index >= rows - 2:
        return Seat.Category.PREMIUM
    if index < 3:
        return Seat.Category.SILVER
    return Seat.Category.GOLD


def ensure_screen_seats(screen):
    """Create the seat grid for a screen (rows A.., seats 1..n); existing seats are kept."""
    seats = []
    for index, row_label in enumerate(string.ascii_uppercase[: screen.rows]):
        category = category_for_row(index, screen.rows)
        for number in range(1, screen.seats_per_row + 1):
            seats.append(
                Seat(
                    screen=screen,
                    row_label=row_label,
                    number=number,
                    category=category,
                    price_multiplier=CATEGORY_MULTIPLIERS[category],
                )
            )
    Seat.objects.bulk_create(seats, ignore_conflicts=True)


def create_show_seats(shows):
    """Create a ShowSeat row for every seat of each show's screen. Safe to repeat."""
    shows = list(shows)
    screen_ids = {show.screen_id for show in shows}
    seats_by_screen = {}
    for seat_id, screen_id in Seat.objects.filter(screen_id__in=screen_ids).values_list(
        "id", "screen_id"
    ):
        seats_by_screen.setdefault(screen_id, []).append(seat_id)

    batch = [
        ShowSeat(show_id=show.id, seat_id=seat_id)
        for show in shows
        for seat_id in seats_by_screen.get(show.screen_id, [])
    ]
    ShowSeat.objects.bulk_create(batch, batch_size=5000, ignore_conflicts=True)
