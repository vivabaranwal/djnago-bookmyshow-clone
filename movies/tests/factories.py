import itertools
from datetime import timedelta
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.utils import timezone

from bookings.models import Booking
from movies.models import City, Genre, Language, Movie, Screen, Show, Theater

_counter = itertools.count(1)


def make_user(username=None, **extra):
    username = username or f"user{next(_counter)}"
    return get_user_model().objects.create_user(
        username, f"{username}@example.com", "pass-12345", **extra
    )


def make_genre(name):
    return Genre.objects.get_or_create(name=name, defaults={"slug": name.lower()})[0]


def make_language(name, code=None):
    return Language.objects.get_or_create(name=name, defaults={"code": code or name[:2].lower()})[0]


def make_movie(title=None, genres=(), languages=(), **fields):
    title = title or f"Movie {next(_counter)}"
    defaults = {
        "duration_minutes": 120,
        "age_certification": Movie.Certification.UA13,
        "release_date": timezone.localdate() - timedelta(days=60),
    }
    movie = Movie.objects.create(title=title, **{**defaults, **fields})
    movie.genres.set(make_genre(g) for g in genres)
    movie.languages.set(make_language(lang) for lang in languages)
    return movie


def make_screen(name="Screen 1", theater=None):
    if theater is None:
        city = City.objects.get_or_create(name="Testville", defaults={"slug": "testville"})[0]
        theater = Theater.objects.create(name=f"Theater {next(_counter)}", city=city)
    return Screen.objects.create(theater=theater, name=name, rows=10, seats_per_row=12)


def make_show(movie, start=None, screen=None, **fields):
    start = start or timezone.now() + timedelta(days=1)
    return Show.objects.create(
        movie=movie,
        screen=screen or make_screen(),
        start_time=start,
        base_price=fields.pop("base_price", Decimal("200.00")),
        **fields,
    )


def make_booking(user, show, status=Booking.Status.CONFIRMED, confirmed_at=None):
    return Booking.objects.create(
        user=user,
        show=show,
        status=status,
        confirmed_at=confirmed_at
        or (timezone.now() if status == Booking.Status.CONFIRMED else None),
    )


def watched_booking(user, movie):
    """A confirmed booking for a show of `movie` that has already ended."""
    show = make_show(movie, start=timezone.now() - timedelta(hours=5))
    return make_booking(user, show)
