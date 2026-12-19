"""Movie search, filters and sorting, shared by the /movies/ page and /api/movies/.

All show-related filters (city, theater, date, time) are combined into one EXISTS
subquery, so they must all hold for the same upcoming show, and a movie is listed once
however many shows match.
"""

from datetime import datetime, time, timedelta

import django_filters
from django import forms
from django.contrib.postgres.search import (
    SearchQuery,
    SearchRank,
    TrigramWordSimilarity,
)
from django.db import connection
from django.db.models import Count, Exists, F, Min, OuterRef, Q, Subquery, Value
from django.db.models.functions import Coalesce, Greatest, Upper
from django.utils import timezone

from bookings.models import Booking

from .models import SEARCH_VECTOR, City, Genre, Language, Movie, Show, Theater
from .services import with_primary_poster

TIME_SLOTS = {
    "morning": ("Morning (6 am - 12 pm)", 6, 12),
    "afternoon": ("Afternoon (12 - 4 pm)", 12, 16),
    "evening": ("Evening (4 - 8 pm)", 16, 20),
    "night": ("Night (8 pm - 12 am)", 20, 24),
}
SORTS = {
    "relevance": "Best match",
    "popularity": "Popularity",
    "newest": "Newest releases",
    "rating": "Rating",
    "price_low": "Price: low to high",
    "price_high": "Price: high to low",
}
PAGE_SIZES = [12, 24, 48]
POPULAR_DAYS = 30
SHOW_FILTERS = ("city", "theater", "show_date", "time_slot", "time_from", "time_to")


def upcoming_shows():
    return Show.objects.filter(
        movie=OuterRef("pk"),
        is_active=True,
        screen__theater__is_active=True,
        start_time__gte=timezone.now(),
    )


def popularity():
    """Confirmed bookings in the last 30 days, per movie."""
    since = timezone.now() - timedelta(days=POPULAR_DAYS)
    bookings = (
        Booking.objects.filter(
            show__movie=OuterRef("pk"),
            # A booking is confirmed before its show starts, so this bound changes nothing
            # in the result but lets Postgres skip old shows through an index.
            show__start_time__gte=since,
            status=Booking.Status.CONFIRMED,
            confirmed_at__gte=since,
        )
        .order_by()
        .values("show__movie")
        .annotate(n=Count("id"))
        .values("n")
    )
    return Coalesce(Subquery(bookings), 0)


def search(queryset, text):
    """Full-text match on title and description, plus trigram matching on the title so
    small typos still find the movie. Adds a `rank` annotation."""
    if connection.vendor != "postgresql":
        return queryset.filter(title__icontains=text).annotate(rank=Value(0.0))
    # Each branch can use a GIN index: full text on title + description, and trigrams on
    # UPPER(title), which is what icontains compiles to. Postgres can then OR the three
    # bitmaps instead of scanning every movie. The typo threshold is set in signals.py.
    query = SearchQuery(text, config="english", search_type="websearch")
    return queryset.annotate(
        document=SEARCH_VECTOR,
        title_upper=Upper("title"),
        rank=Greatest(SearchRank(SEARCH_VECTOR, query), TrigramWordSimilarity(text, "title")),
    ).filter(
        Q(document=query) | Q(title__icontains=text) | Q(title_upper__trigram_word_similar=text)
    )


class CommaMultipleChoiceField(forms.MultipleChoiceField):
    """Accepts ?genre=a&genre=b as well as ?genre=a,b."""

    def to_python(self, value):
        if isinstance(value, str):
            value = [value]
        values = super().to_python(value)
        return [part.strip() for item in values for part in item.split(",") if part.strip()]


class CommaMultipleChoiceFilter(django_filters.MultipleChoiceFilter):
    field_class = CommaMultipleChoiceField


class DiscoveryForm(forms.Form):
    def clean(self):
        data = super().clean()
        if data.get("release_from") and data.get("release_to"):
            if data["release_from"] > data["release_to"]:
                self.add_error("release_to", "Must be on or after the release date from.")
        if data.get("time_from") and data.get("time_to") and data["time_from"] >= data["time_to"]:
            self.add_error("time_to", "Must be later than the start time.")
        if data.get("show_date") and data["show_date"] < timezone.localdate():
            self.add_error("show_date", "Choose today or a later date.")
        return data


class MovieFilter(django_filters.FilterSet):
    q = django_filters.CharFilter(method="noop", label="Search")
    genre = CommaMultipleChoiceFilter(method="noop", choices=[])
    language = CommaMultipleChoiceFilter(method="noop", choices=[])
    city = django_filters.ChoiceFilter(method="noop", choices=[], empty_label="Any city")
    theater = django_filters.ModelChoiceFilter(
        method="noop", queryset=Theater.objects.filter(is_active=True), empty_label="Any theater"
    )
    release_from = django_filters.DateFilter(method="noop")
    release_to = django_filters.DateFilter(method="noop")
    min_rating = django_filters.NumberFilter(method="noop", min_value=0, max_value=5)
    show_date = django_filters.DateFilter(method="noop")
    time_slot = CommaMultipleChoiceFilter(
        method="noop", choices=[(k, v[0]) for k, v in TIME_SLOTS.items()]
    )
    time_from = django_filters.TimeFilter(method="noop")
    time_to = django_filters.TimeFilter(method="noop")
    sort = django_filters.ChoiceFilter(method="noop", choices=list(SORTS.items()), empty_label=None)

    class Meta:
        model = Movie
        fields = []
        form = DiscoveryForm

    def __init__(self, data=None, *args, **kwargs):
        if data is not None and "search" in data and "q" not in data:
            data = data.copy()
            data["q"] = data["search"]  # the old search box used ?search=
        super().__init__(data, *args, **kwargs)
        self.filters["genre"].extra["choices"] = Genre.objects.values_list("slug", "name")
        self.filters["language"].extra["choices"] = Language.objects.values_list("code", "name")
        self.filters["city"].extra["choices"] = City.objects.values_list("slug", "name")

    def noop(self, queryset, name, value):
        # Every filter is applied together in filter_queryset.
        return queryset

    def filter_queryset(self, queryset):
        return apply(queryset, self.form.cleaned_data)


def show_conditions(data):
    """One Q over Show for the city, theater and timing filters, or None if none are set."""
    if not any(data.get(name) for name in SHOW_FILTERS):
        return None
    q = Q()
    if data.get("city"):
        q &= Q(screen__theater__city__slug=data["city"])
    if data.get("theater"):
        q &= Q(screen__theater=data["theater"])
    if data.get("show_date"):
        day = timezone.make_aware(datetime.combine(data["show_date"], time.min))
        q &= Q(start_time__gte=day, start_time__lt=day + timedelta(days=1))
    if data.get("time_slot"):
        slots = Q()
        for slot in data["time_slot"]:
            _, start, end = TIME_SLOTS[slot]
            slots |= Q(start_time__hour__gte=start, start_time__hour__lt=end)
        q &= slots
    if data.get("time_from"):
        q &= Q(start_time__time__gte=data["time_from"])
    if data.get("time_to"):
        q &= Q(start_time__time__lte=data["time_to"])
    return q


def default_sort(data):
    return "relevance" if data.get("q") else "popularity"


def apply(queryset, data):
    """Filter and sort active movies; every annotation the cards need is added here."""
    queryset = queryset.filter(is_active=True)
    if data.get("q"):
        queryset = search(queryset, data["q"].strip())
    if data.get("genre"):
        through = Movie.genres.through.objects.filter(
            movie_id=OuterRef("pk"), genre__slug__in=data["genre"]
        )
        queryset = queryset.filter(Exists(through))
    if data.get("language"):
        through = Movie.languages.through.objects.filter(
            movie_id=OuterRef("pk"), language__code__in=data["language"]
        )
        queryset = queryset.filter(Exists(through))
    if data.get("release_from"):
        queryset = queryset.filter(release_date__gte=data["release_from"])
    if data.get("release_to"):
        queryset = queryset.filter(release_date__lte=data["release_to"])
    if data.get("min_rating") is not None:
        queryset = queryset.filter(average_rating__gte=data["min_rating"])

    shows = upcoming_shows()
    conditions = show_conditions(data)
    if conditions is not None:
        shows = shows.filter(conditions)
        queryset = queryset.filter(Exists(shows))
    # The lowest ticket price among the shows that match the filters.
    cheapest = shows.order_by().values("movie").annotate(p=Min("base_price")).values("p")
    queryset = with_primary_poster(queryset).annotate(
        min_price=Subquery(cheapest), popularity=popularity()
    )

    sort = data.get("sort") or default_sort(data)
    if sort == "relevance" and not data.get("q"):
        sort = "popularity"
    order = {
        "relevance": [F("rank").desc(), "-id"],
        "popularity": ["-popularity", "-average_rating", "-id"],
        "newest": ["-release_date", "-id"],
        "rating": ["-average_rating", "-rating_count", "-id"],
        "price_low": [F("min_price").asc(nulls_last=True), "-id"],
        "price_high": [F("min_price").desc(nulls_last=True), "-id"],
    }[sort]
    return queryset.order_by(*order)


def facet_counts(data):
    """Matching movies per genre and per language. Each facet ignores its own filter, so
    the counts say how many results picking that option would add."""
    without_genre = apply(Movie.objects.all(), {**data, "genre": None, "sort": "newest"})
    without_language = apply(Movie.objects.all(), {**data, "language": None, "sort": "newest"})
    genres = Genre.objects.annotate(
        n=Count("movies", filter=Q(movies__in=without_genre.values("pk")))
    ).values("slug", "name", "n")
    languages = Language.objects.annotate(
        n=Count("movies", filter=Q(movies__in=without_language.values("pk")))
    ).values("code", "name", "n")
    return {"genres": list(genres), "languages": list(languages)}


def page_size(value):
    try:
        size = int(value)
    except (TypeError, ValueError):
        return PAGE_SIZES[0]
    return size if size in PAGE_SIZES else PAGE_SIZES[0]


def without(params, *names, **one_value):
    """The query string with some parameters, or one value of a parameter, removed."""
    params = params.copy()
    for name in names:
        params.pop(name, None)
    for name, value in one_value.items():
        values = [
            part
            for item in params.getlist(name)
            for part in item.split(",")
            if part and part != value
        ]
        params.setlist(name, values)
    return params.urlencode()


def active_chips(params, data, facets):
    """(label, link that removes it) for every filter in use."""
    genre_names = {g["slug"]: g["name"] for g in facets["genres"]}
    language_names = {lang["code"]: lang["name"] for lang in facets["languages"]}
    chips = []

    def add(label, *names, **one_value):
        chips.append((label, without(params, "page", "partial", *names, **one_value)))

    if data.get("q"):
        add(f"Search: {data['q']}", "q", "search")
    for slug in data.get("genre") or []:
        add(genre_names.get(slug, slug), genre=slug)
    for code in data.get("language") or []:
        add(language_names.get(code, code), language=code)
    if data.get("city"):
        name = City.objects.filter(slug=data["city"]).values_list("name", flat=True).first()
        add(f"City: {name}", "city")
    if data.get("theater"):
        add(f"Theater: {data['theater'].name}", "theater")
    if data.get("release_from"):
        add(f"Released from {data['release_from']:%d %b %Y}", "release_from")
    if data.get("release_to"):
        add(f"Released until {data['release_to']:%d %b %Y}", "release_to")
    if data.get("min_rating") is not None:
        add(f"Rating {data['min_rating']:g}+", "min_rating")
    if data.get("show_date"):
        add(f"Shows on {data['show_date']:%a %d %b}", "show_date")
    for slot in data.get("time_slot") or []:
        add(TIME_SLOTS[slot][0], time_slot=slot)
    if data.get("time_from"):
        add(f"Starts after {data['time_from']:%H:%M}", "time_from")
    if data.get("time_to"):
        add(f"Starts before {data['time_to']:%H:%M}", "time_to")
    return chips
