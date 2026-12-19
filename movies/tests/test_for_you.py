from datetime import timedelta
from decimal import Decimal

from django.core.cache import cache
from django.db import connection
from django.test import TestCase
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone

from bookings.models import Booking
from movies import recommendations
from movies.models import RecentlyViewed

from .factories import make_booking, make_movie, make_show, make_user, watched_booking


def showing(title, genres, languages, rating="3.00", **fields):
    movie = make_movie(title, genres, languages, average_rating=Decimal(rating), **fields)
    make_show(movie)
    return movie


class ForYouTests(TestCase):
    def setUp(self):
        cache.clear()
        self.user = make_user()
        self.booked = make_movie("Booked Drama", ["Drama", "Sports"], ["Hindi"])
        self.close = showing("Close Match", ["Drama"], ["Hindi"], rating="4.00")
        self.genre_only = showing("Genre Only", ["Drama"], ["English"])
        self.other = showing(
            "Comedy Night", ["Comedy"], ["English"], rating="5.00", rating_count=10
        )
        self.coming = make_movie(
            "Coming Soon",
            ["Drama"],
            ["Hindi"],
            release_date=timezone.localdate() + timedelta(days=20),
        )
        self.not_showing = make_movie("Old Drama", ["Drama"], ["Hindi"])
        self.hidden = showing("Hidden Drama", ["Drama"], ["Hindi"], is_active=False)

    def picks(self):
        return recommendations.compute(self.user)

    def test_booked_taste_ranks_matches_first(self):
        watched_booking(self.user, self.booked)
        picks = self.picks()
        titles = [m.title for m in picks]
        # Close Match: drama 3 + hindi 3 + rating 0.8; Coming Soon: 6 + 0; Genre Only: 3 + 0.6
        self.assertEqual(titles[:3], ["Close Match", "Coming Soon", "Genre Only"])
        self.assertEqual(picks[0].reason, "Because you booked Booked Drama")

    def test_never_suggests_booked_inactive_or_not_showing(self):
        watched_booking(self.user, self.booked)
        titles = [m.title for m in self.picks()]
        for title in ("Booked Drama", "Hidden Drama", "Old Drama"):
            self.assertNotIn(title, titles)

    def test_unmatched_slots_are_filled_from_popular(self):
        watched_booking(self.user, self.booked)
        picks = self.picks()
        self.assertEqual(picks[-1].title, "Comedy Night")
        self.assertEqual(picks[-1].reason, "Top rated")

    def test_views_count_less_than_bookings(self):
        watched_booking(self.user, self.booked)
        RecentlyViewed.objects.create(user=self.user, movie=self.other)
        picks = {m.title: m for m in self.picks()}
        self.assertEqual(picks["Comedy Night"].reason, "Because you viewed Comedy Night")
        order = [m.title for m in self.picks()]
        self.assertLess(order.index("Genre Only"), order.index("Comedy Night"))

    def test_cancelled_bookings_do_not_count(self):
        show = make_show(self.booked, start=timezone.now() - timedelta(hours=5))
        make_booking(self.user, show, status=Booking.Status.CANCELLED)
        self.assertTrue(all(m.reason in ("Trending now", "Top rated", "Now showing")
                            for m in self.picks()))  # fmt: skip

    def test_cold_start_is_trending_then_top_rated(self):
        for _ in range(2):
            make_booking(make_user(), self.genre_only.shows.first())
        picks = self.picks()
        self.assertEqual(picks[0].title, "Genre Only")
        self.assertEqual(picks[0].reason, "Trending now")
        self.assertEqual(picks[1].title, "Comedy Night")

    def test_query_count_does_not_grow_with_history(self):
        watched_booking(self.user, self.booked)
        with CaptureQueriesContext(connection) as small:
            self.picks()
        for i in range(6):
            watched_booking(self.user, make_movie(f"Seen {i}", ["Drama"], ["Hindi"]))
            RecentlyViewed.objects.create(user=self.user, movie=make_movie(f"Viewed {i}"))
        with CaptureQueriesContext(connection) as large:
            self.picks()
        self.assertEqual(len(small), len(large))

    def test_cached_until_a_booking_is_confirmed(self):
        first = recommendations.recommended_for(self.user)
        self.assertTrue(cache.get(recommendations.cache_key(self.user.pk)))
        with self.assertNumQueries(0):
            recommendations.recommended_for(self.user)
        watched_booking(self.user, self.booked)
        self.assertIsNone(cache.get(recommendations.cache_key(self.user.pk)))
        self.assertNotEqual(
            [m.reason for m in recommendations.recommended_for(self.user)],
            [m.reason for m in first],
        )


class ViewTrackingTests(TestCase):
    def setUp(self):
        cache.clear()
        self.user = make_user("viewer")
        self.movies = [make_movie(f"Film {i}", ["Drama"], ["Hindi"]) for i in range(3)]

    def open(self, movie):
        self.assertEqual(self.client.get(movie.get_absolute_url()).status_code, 200)

    def test_logged_in_views_are_saved_newest_first(self):
        self.client.force_login(self.user)
        for movie in [*self.movies, self.movies[0]]:
            self.open(movie)
        viewed = list(self.user.recently_viewed.values_list("movie__title", flat=True))
        self.assertEqual(viewed, ["Film 0", "Film 2", "Film 1"])

    def test_history_is_trimmed(self):
        self.client.force_login(self.user)
        for i in range(recommendations.VIEWED_LIMIT + 2):
            self.open(make_movie(f"Extra {i}"))
        self.assertEqual(self.user.recently_viewed.count(), recommendations.VIEWED_LIMIT)

    def test_anonymous_views_move_to_the_account_on_login(self):
        for movie in self.movies:
            self.open(movie)
        self.assertFalse(RecentlyViewed.objects.exists())
        self.client.login(username="viewer", password="pass-12345")
        viewed = list(self.user.recently_viewed.values_list("movie__title", flat=True))
        self.assertEqual(viewed, ["Film 2", "Film 1", "Film 0"])
        self.assertNotIn(recommendations.SESSION_KEY, self.client.session)


class HomePageTests(TestCase):
    def setUp(self):
        cache.clear()
        self.movie = showing("Now Playing", ["Drama"], ["Hindi"], rating="4.50")

    def test_anonymous_sees_popular(self):
        response = self.client.get(reverse("home"))
        self.assertContains(response, "Popular right now")
        self.assertContains(response, "Now Playing")

    def test_logged_in_sees_recommendations_with_reasons(self):
        user = make_user()
        watched_booking(user, make_movie("Seen It", ["Drama"], ["Hindi"]))
        self.client.force_login(user)
        response = self.client.get(reverse("home"))
        self.assertContains(response, "Recommended for You")
        self.assertContains(response, "Because you booked Seen It")

    def test_movie_list_shows_recommendations_only_when_logged_in(self):
        self.assertNotContains(self.client.get(reverse("movie_list")), "Recommended for You")
        self.client.force_login(make_user())
        self.assertContains(self.client.get(reverse("movie_list")), "Recommended for You")


class ReloadTests(TestCase):
    def test_reloading_a_movie_does_not_write_the_session(self):
        movie = make_movie("Reloaded")
        self.client.get(movie.get_absolute_url())
        with CaptureQueriesContext(connection) as queries:
            self.client.get(movie.get_absolute_url())
        self.assertFalse(any("UPDATE" in q["sql"] and "django_session" in q["sql"]
                             for q in queries.captured_queries))  # fmt: skip
