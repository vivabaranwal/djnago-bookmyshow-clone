from datetime import date, datetime
from decimal import Decimal
from zoneinfo import ZoneInfo

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from freezegun import freeze_time

from analytics.filters import Filters
from analytics.models import GROUP_NAME
from bookings.models import Booking, ShowSeat
from movies.models import City, Theater
from movies.tests.factories import make_movie, make_screen, make_show
from payments.models import Payment, Refund

IST = ZoneInfo("Asia/Kolkata")
NOW = datetime(2026, 6, 15, 12, 0, tzinfo=IST)  # a Monday


def ist(*args):
    return datetime(*args, tzinfo=IST)


def make_admin(username="analyst"):
    user = get_user_model().objects.create_user(username, password="pass-12345")
    Group.objects.get(name=GROUP_NAME).user_set.add(user)
    return user


class DashboardData:
    """A small booking history whose numbers are worked out by hand in the tests.

    Range under test: 1-15 June 2026 (previous period: 17-31 May).
    - b1 Mosaic @ Alpha, 2 seats, 400, confirmed Wed 10 Jun 10:15
    - b2 Mosaic @ Alpha, 3 seats, 600, confirmed Fri 12 Jun 19:30
    - b3 Orbit @ Beta, 1 seat, 200, confirmed Fri 12 Jun 19:45, refunded 6 h later
    - b4 Orbit @ Beta, 2 seats, 400, confirmed Mon 15 Jun 09:00
    - b5 Orbit @ Beta, 2 seats, payment failed
    - b6 Mosaic @ Alpha, 1 seat, 200, confirmed Wed 20 May 11:00 (previous period)
    Users joined 5 Jan, 3 Jun and 10 Jun.
    """

    def setUp(self):
        super().setUp()
        self.freezer = freeze_time(NOW)
        self.freezer.start()
        self.addCleanup(self.freezer.stop)

        User = get_user_model()
        self.u1 = User.objects.create_user("early", date_joined=ist(2026, 1, 5, 10, 0))
        self.u2 = User.objects.create_user("june3", date_joined=ist(2026, 6, 3, 10, 0))
        self.u3 = User.objects.create_user("june10", date_joined=ist(2026, 6, 10, 10, 0))

        city = City.objects.create(name="Dashville", slug="dashville")
        self.alpha = Theater.objects.create(name="Alpha", city=city)
        self.beta = Theater.objects.create(name="Beta", city=city)
        self.mosaic = make_movie("Mosaic")
        self.orbit = make_movie("Orbit")
        show_time = ist(2026, 6, 14, 18, 0)
        self.show_a = make_show(
            self.mosaic, start=show_time, screen=make_screen(theater=self.alpha)
        )
        self.show_b = make_show(self.orbit, start=show_time, screen=make_screen(theater=self.beta))
        self.free_seats = {
            show.pk: list(
                ShowSeat.objects.filter(show=show).order_by("seat__row_label", "seat__number")
            )
            for show in (self.show_a, self.show_b)
        }

        C, R, F = Booking.Status.CONFIRMED, Booking.Status.REFUNDED, Booking.Status.FAILED
        self.b1 = self.book(self.u1, self.show_a, 2, C, ist(2026, 6, 10, 10, 15))
        self.b2 = self.book(self.u2, self.show_a, 3, C, ist(2026, 6, 12, 19, 30))
        self.b3 = self.book(self.u2, self.show_b, 1, R, ist(2026, 6, 12, 19, 45))
        self.b4 = self.book(self.u3, self.show_b, 2, C, ist(2026, 6, 15, 9, 0))
        self.b5 = self.book(self.u3, self.show_b, 2, F, None)
        self.b6 = self.book(self.u1, self.show_a, 1, C, ist(2026, 5, 20, 11, 0))

        self.b3.cancelled_at = ist(2026, 6, 13, 1, 45)
        self.b3.save(update_fields=["cancelled_at"])
        Refund.objects.create(
            payment=self.b3.payments.get(),
            amount=Decimal("200"),
            status=Refund.Status.PROCESSED,
            reason="Cancelled by user",
        )

    def book(self, user, show, seats, status, confirmed_at):
        picked = self.free_seats[show.pk][:seats]
        booking = Booking.objects.create(
            user=user,
            show=show,
            status=status,
            total_amount=Decimal("200") * seats,
            seat_ids=[s.pk for s in picked],
            confirmed_at=confirmed_at,
        )
        Payment.objects.create(
            booking=booking,
            provider_order_id=f"order_t_{booking.pk}",
            amount=booking.total_amount,
            status=Payment.Status.SUCCESS if confirmed_at else Payment.Status.FAILED,
        )
        if status == Booking.Status.CONFIRMED:
            self.free_seats[show.pk] = self.free_seats[show.pk][seats:]
            ShowSeat.objects.filter(pk__in=[s.pk for s in picked]).update(
                status=ShowSeat.Status.BOOKED, booking=booking
            )
        return booking

    def filters(self, **extra):
        return Filters(date(2026, 6, 1), date(2026, 6, 15), "day", **extra)
