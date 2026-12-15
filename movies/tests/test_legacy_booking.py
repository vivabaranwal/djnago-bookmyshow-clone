from django.test import TestCase
from django.urls import reverse

from bookings.models import Booking
from movies.models import Seat, SeatBooking

from .factories import make_movie, make_show, make_user


class LegacySeatBookingTests(TestCase):
    """The base project's seat flow, kept working until Task 2 replaces it."""

    def setUp(self):
        self.user = make_user()
        self.show = make_show(make_movie())
        self.a1 = Seat.objects.create(show=self.show, seat_number="A1")
        self.a2 = Seat.objects.create(show=self.show, seat_number="A2")
        self.url = reverse("book_seats", args=[self.show.id])
        self.client.force_login(self.user)

    def test_no_seats_selected_shows_error(self):
        response = self.client.post(self.url, {})
        self.assertContains(response, "Please select at least one seat.")

    def test_booking_groups_seats_under_one_booking(self):
        response = self.client.post(self.url, {"seats": [self.a1.id, self.a2.id]})
        self.assertRedirects(response, reverse("profile"))
        booking = Booking.objects.get()
        self.assertEqual(booking.status, Booking.Status.CONFIRMED)
        self.assertEqual(booking.seat_bookings.count(), 2)

    def test_already_booked_seat_is_rejected_without_partial_booking(self):
        self.client.post(self.url, {"seats": [self.a1.id]})
        response = self.client.post(self.url, {"seats": [self.a1.id, self.a2.id]})
        self.assertContains(response, "no longer available: A1")
        self.assertEqual(SeatBooking.objects.count(), 1)
        self.a2.refresh_from_db()
        self.assertFalse(self.a2.is_booked)

    def test_seat_from_another_show_is_rejected(self):
        other = Seat.objects.create(show=make_show(make_movie()), seat_number="Z9")
        response = self.client.post(self.url, {"seats": [other.id]})
        self.assertContains(response, "do not belong to this show")
        self.assertFalse(Booking.objects.exists())
