from datetime import date, datetime, time, timedelta
from decimal import Decimal
from zoneinfo import ZoneInfo

from django.core.cache import cache
from django.db import connection
from django.http import QueryDict
from django.test import TestCase
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from freezegun import freeze_time

from movies.discovery import MovieFilter, apply, facet_counts
from movies.models import City, Movie, Theater

from .factories import make_booking, make_movie, make_screen, make_show, make_user

IST = ZoneInfo("Asia/Kolkata")
NOW = datetime(2026, 6, 15, 9, 0, tzinfo=IST)
TOMORROW = NOW.date() + timedelta(days=1)


def at(hour, day=TOMORROW):
    return datetime.combine(day, time(hour), tzinfo=IST)


@freeze_time(NOW)
class Catalogue(TestCase):
    """Six movies, two cities and one closed theater; times are IST."""

    @classmethod
    def setUpTestData(cls):
        mumbai = City.objects.create(name="Mumbai", slug="mumbai")
        pune = City.objects.create(name="Pune", slug="pune")
        cls.mumbai_hall = Theater.objects.create(name="Mumbai Hall", city=mumbai)
        cls.pune_hall = Theater.objects.create(name="Pune Hall", city=pune)
        closed = Theater.objects.create(name="Closed Hall", city=mumbai, is_active=False)

        def show(movie, theater, hour, price, day=TOMORROW):
            screen = make_screen(f"Screen {movie.pk}-{hour}-{day.day}", theater)
            return make_show(movie, at(hour, day), screen, base_price=Decimal(price))

        cls.inception = make_movie(
            "Inception",
            ["Sci-Fi", "Action"],
            ["English"],
            description="A thief who steals secrets through dream-sharing technology.",
            release_date=date(2010, 7, 16),
            average_rating=Decimal("4.80"),
            rating_count=100,
        )
        show(cls.inception, cls.mumbai_hall, 19, 300)
        show(cls.inception, cls.pune_hall, 10, 150)

        cls.dangal = make_movie(
            "Dangal",
            ["Drama", "Sports"],
            ["Hindi"],
            release_date=date(2016, 12, 23),
            average_rating=Decimal("4.60"),
            rating_count=80,
        )
        show(cls.dangal, cls.pune_hall, 21, 250)

        cls.avengers = make_movie(
            "Avengers: Endgame",
            ["Action", "Sci-Fi"],
            ["English", "Hindi"],
            release_date=date(2019, 4, 26),
            average_rating=Decimal("4.50"),
            rating_count=200,
        )
        endgame_show = show(cls.avengers, cls.mumbai_hall, 14, 400)
        for _ in range(3):
            make_booking(make_user(), endgame_show)

        # Only a past show, and one in a closed theater: never "showing".
        cls.joker = make_movie(
            "Joker",
            ["Drama", "Crime"],
            ["English"],
            release_date=date(2019, 10, 2),
            average_rating=Decimal("4.50"),
            rating_count=50,
        )
        show(cls.joker, cls.mumbai_hall, 19, 200, day=NOW.date() - timedelta(days=1))
        show(cls.joker, closed, 19, 100)

        cls.future = make_movie(
            "Future Film", ["Action"], ["English"], release_date=NOW.date() + timedelta(days=30)
        )
        cls.hidden = make_movie("Hidden Gem", ["Action"], ["Hindi"], is_active=False)
        show(cls.hidden, cls.mumbai_hall, 11, 50)

    def setUp(self):
        cache.clear()

    def run_filter(self, query):
        filterset = MovieFilter(QueryDict(query), queryset=Movie.objects.all())
        self.assertTrue(filterset.is_valid(), filterset.errors)
        return list(filterset.qs)

    def titles(self, query):
        return [m.title for m in self.run_filter(query)]

    def assert_set(self, query, *movies):
        self.assertCountEqual(self.titles(query), [m.title for m in movies])


class SearchTests(Catalogue):
    def test_exact_title(self):
        self.assertEqual(self.titles("q=Dangal"), ["Dangal"])

    def test_small_typos_still_match(self):
        self.assertEqual(self.titles("q=Inseption")[0], "Inception")
        self.assertEqual(self.titles("q=avngers")[0], "Avengers: Endgame")

    def test_unrelated_text_matches_nothing(self):
        self.assertEqual(self.titles("q=zzzqqq"), [])

    def test_description_words_match(self):
        self.assertEqual(self.titles("q=dream"), ["Inception"])

    def test_part_of_a_title_matches(self):
        self.assertEqual(self.titles("q=dang"), ["Dangal"])

    def test_old_search_parameter_still_works(self):
        self.assertEqual(self.titles("search=Joker"), ["Joker"])

    def test_inactive_movies_never_found(self):
        self.assertEqual(self.titles("q=Hidden Gem"), [])


class FilterTests(Catalogue):
    def test_no_filters_lists_active_movies_only(self):
        self.assert_set("", self.inception, self.dangal, self.avengers, self.joker, self.future)

    def test_genre(self):
        self.assert_set("genre=drama", self.dangal, self.joker)

    def test_several_genres_match_any(self):
        both = [self.inception, self.dangal, self.avengers, self.joker]
        self.assert_set("genre=drama,sci-fi", *both)
        self.assert_set("genre=drama&genre=sci-fi", *both)

    def test_language(self):
        self.assert_set("language=hi", self.dangal, self.avengers)

    def test_city_needs_an_upcoming_show_in_an_open_theater(self):
        self.assert_set("city=mumbai", self.inception, self.avengers)

    def test_theater(self):
        self.assert_set(f"theater={self.pune_hall.pk}", self.inception, self.dangal)

    def test_show_date(self):
        self.assert_set(f"show_date={TOMORROW}", self.inception, self.dangal, self.avengers)
        self.assert_set(f"show_date={NOW.date()}")

    def test_time_slots(self):
        self.assert_set("time_slot=morning", self.inception)
        self.assert_set("time_slot=afternoon", self.avengers)
        self.assert_set("time_slot=evening", self.inception)
        self.assert_set("time_slot=night", self.dangal)
        self.assert_set("time_slot=evening,night", self.inception, self.dangal)

    def test_time_range(self):
        self.assert_set("time_from=13:00&time_to=20:00", self.inception, self.avengers)

    def test_release_range(self):
        self.assert_set(
            "release_from=2016-01-01&release_to=2019-12-31", self.dangal, self.avengers, self.joker
        )

    def test_min_rating(self):
        self.assert_set("min_rating=4.6", self.inception, self.dangal)

    def test_combined_filters(self):
        self.assert_set("genre=action&city=pune&time_slot=morning", self.inception)
        self.assert_set("genre=action&language=hi&city=mumbai", self.avengers)
        self.assert_set("genre=drama&city=mumbai")

    def test_min_price_follows_the_show_filters(self):
        prices = {m.title: m.min_price for m in self.run_filter("")}
        self.assertEqual(prices["Inception"], Decimal("150.00"))
        self.assertIsNone(prices["Joker"])
        prices = {m.title: m.min_price for m in self.run_filter("city=mumbai")}
        self.assertEqual(prices["Inception"], Decimal("300.00"))

    def test_movie_with_many_matching_shows_is_listed_once(self):
        movies = self.run_filter(f"show_date={TOMORROW}&genre=action,sci-fi")
        self.assertEqual(len(movies), len({m.pk for m in movies}))
        query = QueryDict(f"show_date={TOMORROW}&genre=action,sci-fi")
        filterset = MovieFilter(query, queryset=Movie.objects.all())
        self.assertEqual(filterset.qs.count(), len(movies))


class ValidationTests(Catalogue):
    def errors(self, query):
        filterset = MovieFilter(QueryDict(query), queryset=Movie.objects.all())
        self.assertFalse(filterset.is_valid())
        return filterset.errors

    def test_past_show_date(self):
        self.assertIn("show_date", self.errors(f"show_date={NOW.date() - timedelta(days=1)}"))

    def test_reversed_ranges(self):
        self.assertIn("release_to", self.errors("release_from=2020-01-01&release_to=2019-01-01"))
        self.assertIn("time_to", self.errors("time_from=20:00&time_to=10:00"))

    def test_unknown_choices_and_bad_values(self):
        self.assertIn("genre", self.errors("genre=western"))
        self.assertIn("min_rating", self.errors("min_rating=9"))
        self.assertIn("sort", self.errors("sort=random"))

    def test_page_shows_errors_and_keeps_valid_filters(self):
        response = self.client.get(reverse("movie_list"), {"genre": "drama", "min_rating": "9"})
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "alert-warning")
        self.assertCountEqual([m.title for m in response.context["page"]], ["Dangal", "Joker"])


class SortTests(Catalogue):
    def test_default_is_popularity_then_rating(self):
        self.assertEqual(
            self.titles(""), ["Avengers: Endgame", "Inception", "Dangal", "Joker", "Future Film"]
        )

    def test_rating_ties_use_rating_count(self):
        self.assertEqual(
            self.titles("sort=rating"),
            ["Inception", "Dangal", "Avengers: Endgame", "Joker", "Future Film"],
        )

    def test_newest(self):
        self.assertEqual(self.titles("sort=newest")[:2], ["Future Film", "Joker"])

    def test_price_puts_movies_without_shows_last(self):
        self.assertEqual(
            self.titles("sort=price_low")[:3], ["Inception", "Dangal", "Avengers: Endgame"]
        )
        self.assertEqual(
            self.titles("sort=price_high")[:3], ["Avengers: Endgame", "Dangal", "Inception"]
        )
        self.assertCountEqual(self.titles("sort=price_low")[3:], ["Joker", "Future Film"])

    def test_search_defaults_to_best_match(self):
        self.assertEqual(self.titles("q=Inception")[0], "Inception")

    def test_full_ties_are_stable(self):
        twins = [make_movie(f"Twin {i}", ["Drama"], ["Hindi"]) for i in range(3)]
        expected = [m.title for m in reversed(twins)]
        for sort in ("rating", "newest", "popularity", "price_low"):
            titles = [t for t in self.titles(f"sort={sort}") if t.startswith("Twin")]
            self.assertEqual(titles, expected, sort)


class FacetTests(Catalogue):
    def counts(self, query):
        filterset = MovieFilter(QueryDict(query), queryset=Movie.objects.all())
        filterset.is_valid()
        facets = facet_counts(filterset.form.cleaned_data)
        return (
            {g["slug"]: g["n"] for g in facets["genres"]},
            {lang["code"]: lang["n"] for lang in facets["languages"]},
        )

    def test_counts_without_filters(self):
        genres, languages = self.counts("")
        self.assertEqual(genres["action"], 3)  # the inactive Hidden Gem is not counted
        self.assertEqual(languages, {"en": 4, "hi": 2})

    def test_each_facet_ignores_its_own_filter(self):
        genres, languages = self.counts("genre=drama")
        self.assertEqual(genres["action"], 3)
        self.assertEqual(languages, {"en": 1, "hi": 1})

    def test_counts_match_results(self):
        genres, _ = self.counts("city=mumbai")
        for slug, n in genres.items():
            self.assertEqual(n, len(self.run_filter(f"city=mumbai&genre={slug}")), slug)


class PageTests(Catalogue):
    url = reverse("movie_list")

    def add_movies(self, count):
        for i in range(count):
            make_movie(f"Extra {i:02d}", ["Action"], ["English"])

    def test_pages_and_boundaries(self):
        self.add_movies(20)  # 25 active movies
        response = self.client.get(self.url)
        self.assertEqual(response.context["page"].paginator.count, 25)
        self.assertEqual(len(response.context["page"]), 12)
        self.assertEqual(len(self.client.get(self.url, {"page": 3}).context["page"]), 1)
        self.assertEqual(self.client.get(self.url, {"page": 99}).context["page"].number, 3)
        self.assertEqual(self.client.get(self.url, {"page": "x"}).context["page"].number, 1)
        self.assertEqual(len(self.client.get(self.url, {"page_size": 24}).context["page"]), 24)
        self.assertEqual(len(self.client.get(self.url, {"page_size": 7}).context["page"]), 12)

    def test_pages_do_not_repeat_or_skip_movies(self):
        self.add_movies(20)
        seen = []
        for page in (1, 2, 3):
            response = self.client.get(self.url, {"sort": "rating", "page": page})
            seen += [m.pk for m in response.context["page"]]
        self.assertEqual(len(seen), 25)
        self.assertEqual(len(set(seen)), 25)

    def test_page_links_keep_the_filters(self):
        self.add_movies(20)
        response = self.client.get(self.url, {"genre": "action", "sort": "newest"})
        self.assertContains(response, "?genre=action&amp;sort=newest&amp;page=2")

    def test_query_count_does_not_grow_with_page_size(self):
        self.add_movies(40)
        counts = []
        for size in (12, 48):
            with CaptureQueriesContext(connection) as queries:
                self.client.get(self.url, {"page_size": size, "genre": "action"})
            counts.append(len(queries))
        self.assertEqual(counts[0], counts[1])

    def test_chips_link_to_the_page_without_that_filter(self):
        response = self.client.get(self.url, {"genre": ["drama", "sci-fi"], "city": "mumbai"})
        chips = dict(response.context["chips"])
        self.assertEqual(chips["Drama"], "genre=sci-fi&city=mumbai")
        self.assertEqual(chips["City: Mumbai"], "genre=drama&genre=sci-fi")

    def test_empty_results_suggest_removing_filters(self):
        response = self.client.get(self.url, {"genre": "drama", "city": "mumbai"})
        self.assertContains(response, "No movies match these filters")
        self.assertContains(response, "Show all movies")

    def test_partial_response_for_live_updates(self):
        response = self.client.get(self.url, {"genre": "drama", "partial": "1"})
        data = response.json()
        self.assertEqual(data["count"], 2)
        self.assertIn("Dangal", data["html"])
        self.assertNotIn("<html", data["html"])
        self.assertEqual(data["facets"]["genre"]["action"], 3)

    def test_inactive_movies_never_on_the_page(self):
        response = self.client.get(self.url, {"page_size": 48})
        self.assertNotContains(response, "Hidden Gem")


class ApiTests(Catalogue):
    url = reverse("api_movie_list")

    def test_filters_and_fields(self):
        data = self.client.get(self.url, {"genre": "drama", "sort": "rating"}).json()
        self.assertEqual(data["count"], 2)
        first = data["results"][0]
        self.assertEqual(first["title"], "Dangal")
        self.assertEqual(first["genres"], ["Drama", "Sports"])
        self.assertEqual(first["languages"], ["Hindi"])
        self.assertEqual(first["min_price"], "250.00")
        self.assertEqual(first["url"], self.dangal.get_absolute_url())

    def test_page_size(self):
        data = self.client.get(self.url, {"page_size": 2}).json()
        self.assertEqual(len(data["results"]), 2)
        self.assertIn("page=2", data["next"])

    def test_page_size_is_capped(self):
        for i in range(50):
            make_movie(f"Bulk {i}")
        data = self.client.get(self.url, {"page_size": 500}).json()
        self.assertEqual(len(data["results"]), 48)

    def test_invalid_filter_is_400(self):
        response = self.client.get(self.url, {"show_date": "2020-01-01"})
        self.assertEqual(response.status_code, 400)
        self.assertIn("show_date", response.json())

    def test_inactive_movies_never_listed(self):
        titles = [
            m["title"] for m in self.client.get(self.url, {"page_size": 48}).json()["results"]
        ]
        self.assertNotIn("Hidden Gem", titles)

    def test_query_count_does_not_grow_with_page_size(self):
        counts = []
        for size in (2, 12):
            with CaptureQueriesContext(connection) as queries:
                self.client.get(self.url, {"page_size": size})
            counts.append(len(queries))
        self.assertEqual(counts[0], counts[1])


class ApplyWithoutFormTests(Catalogue):
    def test_apply_is_usable_directly(self):
        movies = apply(Movie.objects.all(), {"genre": ["drama"], "sort": "rating"})
        self.assertEqual([m.title for m in movies], ["Dangal", "Joker"])
