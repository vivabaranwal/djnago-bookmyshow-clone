from datetime import timedelta
from decimal import Decimal

from django.test import TestCase, override_settings
from django.utils import timezone
from freezegun import freeze_time

from bookings.models import Booking, Seat, SeatHold, ShowSeat
from bookings.services import seat_service
from bookings.tasks import release_expired_holds_task
from movies.tests.factories import make_booking, make_movie, make_show, make_user


def seat_ids(show, *labels):
    rows = ShowSeat.objects.filter(show=show).select_related("seat")
    by_label = {r.seat.label: r.pk for r in rows}
    return [by_label[label] for label in labels]


def statuses(show, *labels):
    rows = ShowSeat.objects.filter(show=show, pk__in=seat_ids(show, *labels)).select_related("seat")
    return {r.seat.label: r.status for r in rows}


class LayoutTests(TestCase):
    def test_new_show_gets_a_seat_row_for_every_screen_seat(self):
        show = make_show(make_movie())
        self.assertEqual(Seat.objects.filter(screen=show.screen).count(), 120)
        self.assertEqual(ShowSeat.objects.filter(show=show).count(), 120)

    def test_categories_follow_rows(self):
        show = make_show(make_movie())
        seats = {s.label: s for s in Seat.objects.filter(screen=show.screen)}
        self.assertEqual(seats["A1"].category, Seat.Category.SILVER)
        self.assertEqual(seats["E5"].category, Seat.Category.GOLD)
        self.assertEqual(seats["J12"].category, Seat.Category.PREMIUM)
        self.assertEqual(seats["J12"].price_multiplier, Decimal("1.60"))


class HoldTests(TestCase):
    def setUp(self):
        self.show = make_show(make_movie(), base_price=Decimal("200.00"))
        self.alice = make_user("alice")
        self.bob = make_user("bob")

    def test_hold_reserves_all_seats(self):
        hold = seat_service.hold_seats(self.alice, self.show, seat_ids(self.show, "A1", "A2"))
        self.assertEqual(statuses(self.show, "A1", "A2"), {"A1": "RESERVED", "A2": "RESERVED"})
        self.assertEqual(hold.status, SeatHold.Status.ACTIVE)
        self.assertAlmostEqual((hold.expires_at - hold.created_at).total_seconds(), 120, delta=1)

    def test_conflict_is_all_or_nothing(self):
        seat_service.hold_seats(self.alice, self.show, seat_ids(self.show, "A2"))
        with self.assertRaises(seat_service.SeatsUnavailable) as ctx:
            seat_service.hold_seats(self.bob, self.show, seat_ids(self.show, "A1", "A2", "A3"))
        self.assertEqual(ctx.exception.labels, ["A2"])
        self.assertEqual(statuses(self.show, "A1", "A3"), {"A1": "AVAILABLE", "A3": "AVAILABLE"})
        self.assertFalse(SeatHold.objects.filter(user=self.bob).exists())

    def test_booked_seat_cannot_be_held(self):
        booking = make_booking(self.alice, self.show)
        ShowSeat.objects.filter(pk__in=seat_ids(self.show, "B1")).update(
            status=ShowSeat.Status.BOOKED, booking=booking
        )
        with self.assertRaises(seat_service.SeatsUnavailable):
            seat_service.hold_seats(self.bob, self.show, seat_ids(self.show, "B1"))

    def test_rejects_bad_input(self):
        other_show = make_show(make_movie())
        cases = [[], ["x"], seat_ids(self.show, "A1") * 2, seat_ids(other_show, "A1")]
        for ids in cases:
            with self.subTest(ids=ids), self.assertRaises(seat_service.SeatError):
                seat_service.hold_seats(self.alice, self.show, ids)

    @override_settings(MAX_SEATS_PER_BOOKING=2)
    def test_seat_limit(self):
        with self.assertRaises(seat_service.SeatError):
            seat_service.hold_seats(self.alice, self.show, seat_ids(self.show, "A1", "A2", "A3"))

    def test_expired_reservation_can_be_taken(self):
        start = timezone.now()
        with freeze_time(start):
            seat_service.hold_seats(self.alice, self.show, seat_ids(self.show, "C1"))
        with (
            freeze_time(start + timedelta(seconds=119)),
            self.assertRaises(seat_service.SeatsUnavailable),
        ):
            seat_service.hold_seats(self.bob, self.show, seat_ids(self.show, "C1"))
        with freeze_time(start + timedelta(seconds=121)):
            seat_service.release_expired_holds(self.show)
            self.assertEqual(statuses(self.show, "C1")["C1"], "AVAILABLE")
            hold = seat_service.hold_seats(self.bob, self.show, seat_ids(self.show, "C1"))
        self.assertEqual(hold.user, self.bob)
        self.assertEqual(SeatHold.objects.get(user=self.alice).status, SeatHold.Status.EXPIRED)

    def test_second_hold_by_same_user_replaces_seats(self):
        first = seat_service.hold_seats(self.alice, self.show, seat_ids(self.show, "A1"))
        second = seat_service.hold_seats(self.alice, self.show, seat_ids(self.show, "A5"))
        self.assertEqual(first.pk, second.pk)
        self.assertEqual(statuses(self.show, "A1", "A5"), {"A1": "AVAILABLE", "A5": "RESERVED"})

    def test_modify_extends_timer_up_to_cap(self):
        start = timezone.now()
        with freeze_time(start):
            hold = seat_service.hold_seats(self.alice, self.show, seat_ids(self.show, "A1"))
        with freeze_time(start + timedelta(seconds=100)):
            hold = seat_service.modify_hold(self.alice, hold.pk, seat_ids(self.show, "A1", "A2"))
            self.assertEqual(hold.expires_at, start + timedelta(seconds=220))
        for step in (150, 250):
            with freeze_time(start + timedelta(seconds=step)):
                ids = seat_ids(self.show, "A1", "A2", f"A{step // 100 + 2}")
                hold = seat_service.modify_hold(self.alice, hold.pk, ids)
        self.assertEqual(hold.expires_at, start + timedelta(seconds=300))

    def test_removing_seats_does_not_extend(self):
        hold = seat_service.hold_seats(self.alice, self.show, seat_ids(self.show, "A1", "A2"))
        expires = hold.expires_at
        hold = seat_service.modify_hold(self.alice, hold.pk, seat_ids(self.show, "A1"))
        self.assertEqual(hold.expires_at, expires)
        self.assertEqual(statuses(self.show, "A2")["A2"], "AVAILABLE")

    def test_modify_expired_hold_fails(self):
        with freeze_time(timezone.now() - timedelta(minutes=3)):
            hold = seat_service.hold_seats(self.alice, self.show, seat_ids(self.show, "A1"))
        with self.assertRaises(seat_service.HoldExpired):
            seat_service.modify_hold(self.alice, hold.pk, seat_ids(self.show, "A1"))

    def test_other_user_cannot_touch_hold(self):
        hold = seat_service.hold_seats(self.alice, self.show, seat_ids(self.show, "A1"))
        with self.assertRaises(seat_service.SeatError):
            seat_service.modify_hold(self.bob, hold.pk, seat_ids(self.show, "A2"))
        seat_service.release_hold(self.bob, hold.pk)
        self.assertEqual(statuses(self.show, "A1")["A1"], "RESERVED")

    def test_release_hold(self):
        hold = seat_service.hold_seats(self.alice, self.show, seat_ids(self.show, "A1"))
        seat_service.release_hold(self.alice, hold.pk)
        hold.refresh_from_db()
        self.assertEqual(hold.status, SeatHold.Status.CANCELLED)
        self.assertEqual(statuses(self.show, "A1")["A1"], "AVAILABLE")

    def test_cleanup_task_releases_only_expired(self):
        seat_service.hold_seats(self.bob, self.show, seat_ids(self.show, "A3"))
        with freeze_time(timezone.now() - timedelta(minutes=3)):
            seat_service.hold_seats(self.alice, self.show, seat_ids(self.show, "A1", "A2"))
        self.assertEqual(release_expired_holds_task(), 2)
        self.assertEqual(
            statuses(self.show, "A1", "A2", "A3"),
            {"A1": "AVAILABLE", "A2": "AVAILABLE", "A3": "RESERVED"},
        )

    def test_summary_prices_by_category(self):
        hold = seat_service.hold_seats(self.alice, self.show, seat_ids(self.show, "A1", "A2", "J1"))
        summary = seat_service.hold_summary(hold)
        self.assertEqual(summary["seats"], ["A1", "A2", "J1"])
        self.assertEqual(summary["total"], Decimal("720.00"))
        silver = summary["categories"][0]
        self.assertEqual((silver["count"], silver["subtotal"]), (2, Decimal("400.00")))

    def paid_booking(self, hold, *labels):
        booking = make_booking(self.alice, self.show, status=Booking.Status.PENDING)
        booking.seat_ids = seat_ids(self.show, *labels)
        booking.hold = hold
        booking.save()
        return booking

    def test_confirm_hold_books_seats(self):
        hold = seat_service.hold_seats(self.alice, self.show, seat_ids(self.show, "A1", "A2"))
        booking = self.paid_booking(hold, "A1", "A2")
        seat_service.confirm_hold_as_booked(hold, booking)
        self.assertEqual(statuses(self.show, "A1", "A2"), {"A1": "BOOKED", "A2": "BOOKED"})
        self.assertEqual(booking.show_seats.count(), 2)
        hold.refresh_from_db()
        self.assertEqual(hold.status, SeatHold.Status.CONVERTED)

    def test_confirm_books_only_paid_seats(self):
        hold = seat_service.hold_seats(self.alice, self.show, seat_ids(self.show, "A1"))
        booking = self.paid_booking(hold, "A1")
        seat_service.modify_hold(self.alice, hold.pk, seat_ids(self.show, "A1", "A2"))
        seat_service.confirm_hold_as_booked(hold, booking)
        self.assertEqual(statuses(self.show, "A1", "A2"), {"A1": "BOOKED", "A2": "AVAILABLE"})

    def test_confirm_after_expiry_retakes_free_seats(self):
        with freeze_time(timezone.now() - timedelta(minutes=3)):
            hold = seat_service.hold_seats(self.alice, self.show, seat_ids(self.show, "A1"))
        seat_service.release_expired_holds()
        seat_service.confirm_hold_as_booked(hold, self.paid_booking(hold, "A1"))
        self.assertEqual(statuses(self.show, "A1")["A1"], "BOOKED")

    def test_confirm_after_expiry_fails_when_seat_taken(self):
        with freeze_time(timezone.now() - timedelta(minutes=3)):
            hold = seat_service.hold_seats(self.alice, self.show, seat_ids(self.show, "A1"))
        seat_service.hold_seats(self.bob, self.show, seat_ids(self.show, "A1"))
        with self.assertRaises(seat_service.HoldExpired):
            seat_service.confirm_hold_as_booked(hold, self.paid_booking(hold, "A1"))
        self.assertEqual(statuses(self.show, "A1")["A1"], "RESERVED")

    def test_release_booked_seats(self):
        hold = seat_service.hold_seats(self.alice, self.show, seat_ids(self.show, "A1"))
        booking = self.paid_booking(hold, "A1")
        seat_service.confirm_hold_as_booked(hold, booking)
        self.assertEqual(seat_service.release_booked_seats(booking), 1)
        self.assertEqual(statuses(self.show, "A1")["A1"], "AVAILABLE")
