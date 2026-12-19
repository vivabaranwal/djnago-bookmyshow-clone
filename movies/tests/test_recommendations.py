from datetime import timedelta

from django.db import connection
from django.test import TestCase
from django.test.utils import CaptureQueriesContext
from django.utils import timezone

from bookings.models import Booking
from movies import services

from .factories import make_booking, make_movie, make_show, make_user


class SimilarMoviesTests(TestCase):
    def setUp(self):
        self.movie = make_movie("Base", genres=["Action", "Drama"], languages=["Hindi"])

    def similar(self):
        genre_ids = list(self.movie.genres.values_list("id", flat=True))
        language_ids = list(self.movie.languages.values_list("id", flat=True))
        return services.similar_movies(self.movie, genre_ids, language_ids)

    def test_needs_shared_genre_and_language(self):
        both = make_movie("Both", genres=["Action"], languages=["Hindi"])
        make_movie("Genre only", genres=["Action"], languages=["English"])
        make_movie("Language only", genres=["Comedy"], languages=["Hindi"])
        self.assertEqual(self.similar(), [both])

    def test_ranked_by_shared_genres_then_rating(self):
        one_genre_high = make_movie(
            "One", genres=["Action"], languages=["Hindi"], average_rating=4.9
        )
        two_genres_low = make_movie(
            "Two", genres=["Action", "Drama"], languages=["Hindi"], average_rating=2.0
        )
        one_genre_low = make_movie(
            "Three", genres=["Drama"], languages=["Hindi", "English"], average_rating=1.0
        )
        self.assertEqual(self.similar(), [two_genres_low, one_genre_high, one_genre_low])

    def test_excludes_itself_and_inactive_and_caps_at_eight(self):
        make_movie("Hidden", genres=["Action"], languages=["Hindi"], is_active=False)
        for i in range(10):
            make_movie(f"M{i}", genres=["Action"], languages=["Hindi"])
        result = self.similar()
        self.assertEqual(len(result), 8)
        self.assertNotIn(self.movie, result)
        self.assertNotIn("Hidden", [m.title for m in result])


class TrendingAndRecentTests(TestCase):
    def test_trending_counts_recent_confirmed_bookings_only(self):
        user = make_user()
        hot, warm, old = make_movie("Hot"), make_movie("Warm"), make_movie("Old")
        for _ in range(3):
            make_booking(user, make_show(hot))
        make_booking(user, make_show(warm))
        make_booking(user, make_show(warm), status=Booking.Status.PENDING)
        make_booking(user, make_show(old), confirmed_at=timezone.now() - timedelta(days=8))
        self.assertEqual(services.trending_movies(), [hot, warm])

    def test_recently_released_window(self):
        today = timezone.localdate()
        new = make_movie("New", release_date=today - timedelta(days=3))
        older = make_movie("Older", release_date=today - timedelta(days=25))
        make_movie("Too old", release_date=today - timedelta(days=31))
        make_movie("Upcoming", release_date=today + timedelta(days=3))
        self.assertEqual(services.recently_released(), [new, older])


class MovieDetailQueryTests(TestCase):
    def build(self, n):
        movie = make_movie("Main", genres=["Action"], languages=["Hindi"])
        user = make_user()
        for _ in range(n):
            other = make_movie(
                genres=["Action"], languages=["Hindi"], release_date=timezone.localdate()
            )
            make_booking(user, make_show(other))
        return movie

    def count_queries(self, movie):
        with CaptureQueriesContext(connection) as ctx:
            response = self.client.get(movie.get_absolute_url())
        self.assertEqual(response.status_code, 200)
        return len(ctx)

    def test_query_count_does_not_grow_with_data(self):
        small = self.count_queries(self.build(2))
        large = self.count_queries(self.build(12))
        self.assertEqual(small, large)
        # movie, 4 prefetches, review count, 3 rows; an empty review page needs no query.
        # Plus 4 for keeping an anonymous visitor's recently viewed list in the session
        # (read, begin, save, commit).
        self.assertEqual(large, 13)

    def test_inactive_movie_is_404(self):
        movie = make_movie(is_active=False)
        self.assertEqual(self.client.get(movie.get_absolute_url()).status_code, 404)
