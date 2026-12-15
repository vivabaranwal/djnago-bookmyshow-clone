from django.db import connection
from django.db.migrations.executor import MigrationExecutor
from django.test import TransactionTestCase
from django.utils import timezone


class LegacyDataMigrationTests(TransactionTestCase):
    """Old rows (showtime named Theater, free-text cast, per-show seats) survive the move."""

    start = [("movies", "0001_initial"), ("bookings", None), ("reviews", None)]
    end = [("movies", "0005_seatbooking_booking"), ("bookings", "0003_build_seat_maps")]

    def migrate(self, targets):
        executor = MigrationExecutor(connection)
        executor.migrate(targets)
        executor.loader.build_graph()
        return executor.loader.project_state([t for t in targets if t[1]]).apps

    def tearDown(self):
        self.migrate(MigrationExecutor(connection).loader.graph.leaf_nodes())

    def test_legacy_rows_are_converted(self):
        old = self.migrate(self.start)
        User = old.get_model("auth", "User")
        Movie = old.get_model("movies", "Movie")
        Theater = old.get_model("movies", "Theater")
        Seat = old.get_model("movies", "Seat")
        Booking = old.get_model("movies", "Booking")

        user = User.objects.create(username="legacy")
        movie = Movie.objects.create(
            name="Old Film", image="movies/old.jpg", rating=4, cast="A One, B Two"
        )
        now = timezone.now()
        first = Theater.objects.create(name="Plaza", movie=movie, time=now)
        Theater.objects.create(name="Plaza", movie=movie, time=now + timezone.timedelta(minutes=30))
        seats = [
            Seat.objects.create(theater=first, seat_number=n, is_booked=True) for n in ("A1", "A2")
        ]
        for seat in seats:
            Booking.objects.create(user=user, seat=seat, movie=movie, theater=first)

        new = self.migrate(self.end)
        movie = new.get_model("movies", "Movie").objects.get()
        self.assertEqual((movie.title, movie.slug), ("Old Film", "old-film"))
        poster = new.get_model("movies", "MoviePoster").objects.get()
        self.assertEqual((poster.image.name, poster.is_primary), ("movies/old.jpg", True))
        cast = new.get_model("movies", "MovieCast").objects.order_by("order")
        self.assertEqual([c.cast_member.name for c in cast], ["A One", "B Two"])

        shows = new.get_model("movies", "Show").objects.order_by("start_time")
        self.assertEqual(shows.count(), 2)
        self.assertEqual({s.screen.theater.name for s in shows}, {"Plaza"})
        self.assertEqual(
            len({s.screen_id for s in shows}), 2, "overlapping shows need separate screens"
        )

        booking = new.get_model("bookings", "Booking").objects.get()
        self.assertEqual(booking.status, "CONFIRMED")
        self.assertEqual(booking.seat_bookings.count(), 2)

        ShowSeat = new.get_model("bookings", "ShowSeat")
        booked = ShowSeat.objects.filter(status="BOOKED").select_related("seat")
        self.assertEqual(sorted(f"{s.seat.row_label}{s.seat.number}" for s in booked), ["A1", "A2"])
        self.assertEqual({(s.show_id, s.booking_id) for s in booked}, {(shows[0].id, booking.id)})
        self.assertFalse(
            ShowSeat.objects.filter(show=shows[1]).exclude(status="AVAILABLE").exists()
        )
        self.assertGreater(ShowSeat.objects.filter(show=shows[1]).count(), 0)
