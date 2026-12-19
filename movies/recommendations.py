"""Recommended for You.

1. Taste profile. Each movie the user has a CONFIRMED booking for weighs 3, each of the
   last 30 movies they viewed weighs 1 (a movie can earn both). A genre, language or cast
   member scores the sum of the weights of the profile movies it appears in.
2. Candidates. Active movies with an upcoming show or a future release date that the user
   has not booked.
3. Score, computed in the database with Case/When/Sum subqueries:
   matching genre weights + matching language weights + matching cast weights
   + up to 1 point for rating (average_rating / 5) + up to 1 point for trending
   (confirmed bookings in the last 30 days, capped at 20).
4. The 10 best scores are shown; if the profile matches fewer than 10 movies, or there is
   no history at all (cold start), the rest are filled with trending then top-rated movies.
Results are cached per user for 5 minutes and dropped when the user confirms a booking.
"""

from datetime import timedelta

from django.core.cache import cache
from django.db.models import (
    Case,
    Exists,
    FloatField,
    IntegerField,
    OuterRef,
    Q,
    Subquery,
    Sum,
    Value,
    When,
)
from django.db.models.functions import Cast, Coalesce, Least
from django.utils import timezone

from bookings.models import Booking

from .discovery import popularity, upcoming_shows
from .models import Movie, MovieCast, RecentlyViewed
from .services import with_primary_poster

BOOKED_WEIGHT = 3
VIEWED_WEIGHT = 1
LIMIT = 10
VIEWED_LIMIT = 30
CACHE_SECONDS = 300
SESSION_KEY = "recently_viewed"
GenreLink = Movie.genres.through
LanguageLink = Movie.languages.through


def cache_key(user_id):
    return f"recommendations:{user_id}"


def forget(user_id):
    cache.delete(cache_key(user_id))


def record_view(request, movie):
    """Remember that the visitor opened this movie (in the session until they log in)."""
    if request.user.is_authenticated:
        RecentlyViewed.objects.update_or_create(
            user=request.user, movie=movie, defaults={"viewed_at": timezone.now()}
        )
        trim(request.user)
    else:
        ids = request.session.get(SESSION_KEY, [])
        if ids[:1] == [movie.pk]:
            return  # a reload; skip the session write
        ids = [pk for pk in ids if pk != movie.pk]
        request.session[SESSION_KEY] = [movie.pk, *ids][:VIEWED_LIMIT]


def trim(user):
    stale = RecentlyViewed.objects.filter(user=user).values_list("pk", flat=True)[VIEWED_LIMIT:]
    if stale:
        RecentlyViewed.objects.filter(pk__in=list(stale)).delete()


def merge_session_views(request, user):
    """Copy movies viewed before logging in onto the account, keeping their order."""
    ids = request.session.pop(SESSION_KEY, [])
    valid = set(Movie.objects.filter(pk__in=ids, is_active=True).values_list("pk", flat=True))
    now = timezone.now()
    for offset, movie_id in enumerate(pk for pk in ids if pk in valid):
        RecentlyViewed.objects.update_or_create(
            user=user,
            movie_id=movie_id,
            defaults={"viewed_at": now - timedelta(seconds=offset)},
        )
    if valid:
        trim(user)
        forget(user.pk)


def weight_of(field, weights):
    """Sum(Case(When(field=k, then=w)...)) over the link rows of the outer movie."""
    return Sum(
        Case(
            *[When(**{field: key}, then=Value(w)) for key, w in weights.items()],
            default=Value(0),
            output_field=IntegerField(),
        )
    )


def match_score(link_model, field, weights):
    if not weights:
        return Value(0)
    rows = (
        link_model.objects.filter(movie_id=OuterRef("pk"), **{f"{field}__in": list(weights)})
        .order_by()
        .values("movie_id")
        .annotate(score=weight_of(field, weights))
        .values("score")
    )
    return Coalesce(Subquery(rows), 0)


def taste(link_model, field, booked, viewed):
    """Weight per genre / language / cast member from the profile movies."""
    movie_weight = Case(
        When(movie_id__in=booked, then=Value(BOOKED_WEIGHT)), default=Value(0)
    ) + Case(When(movie_id__in=viewed, then=Value(VIEWED_WEIGHT)), default=Value(0))
    rows = (
        link_model.objects.filter(movie_id__in=set(booked) | set(viewed))
        .values(field)
        .annotate(w=Sum(movie_weight))
    )
    return {row[field]: row["w"] for row in rows}


def candidates():
    showing = Q(Exists(upcoming_shows())) | Q(release_date__gt=timezone.localdate())
    return with_primary_poster(Movie.objects.filter(showing, is_active=True)).annotate(
        popularity=popularity()
    )


def cold_start(exclude=(), limit=LIMIT):
    """Trending movies first, then the best rated."""
    pool = candidates().exclude(pk__in=exclude)
    trending = list(
        pool.filter(popularity__gt=0).order_by("-popularity", "-average_rating", "-id")[:limit]
    )
    for movie in trending:
        movie.reason = "Trending now"
    picked = [m.pk for m in trending]
    top_rated = list(
        pool.exclude(pk__in=picked).order_by("-average_rating", "-rating_count", "-id")[
            : limit - len(trending)
        ]
    )
    for movie in top_rated:
        movie.reason = "Top rated" if movie.rating_count else "Now showing"
    return trending + top_rated


def compute(user):
    booked = list(
        Booking.objects.filter(user=user, status=Booking.Status.CONFIRMED)
        .values_list("show__movie_id", flat=True)
        .distinct()
    )
    viewed = list(
        RecentlyViewed.objects.filter(user=user).values_list("movie_id", flat=True)[:VIEWED_LIMIT]
    )
    if not booked and not viewed:
        return cold_start()

    genres = taste(GenreLink, "genre_id", booked, viewed)
    languages = taste(LanguageLink, "language_id", booked, viewed)
    cast = taste(MovieCast, "cast_member_id", booked, viewed)
    profile_score = (
        match_score(GenreLink, "genre_id", genres)
        + match_score(LanguageLink, "language_id", languages)
        + match_score(MovieCast, "cast_member_id", cast)
    )
    ranked = list(
        candidates()
        .exclude(pk__in=booked)
        .annotate(profile_score=profile_score)
        .filter(profile_score__gt=0)
        .annotate(
            score=Cast("profile_score", FloatField())
            + Cast("average_rating", FloatField()) / 5
            + Cast(Least("popularity", 20), FloatField()) / 20
        )
        .order_by("-score", "-average_rating", "-id")[:LIMIT]
    )
    add_reasons(ranked, booked, viewed, genres)
    if len(ranked) < LIMIT:
        ranked += cold_start(exclude=[*booked, *(m.pk for m in ranked)], limit=LIMIT - len(ranked))
    return ranked


def add_reasons(movies, booked, viewed, genre_weights):
    """Name the profile movie each pick shares the most genres with."""
    if not movies:
        return
    ids = {m.pk for m in movies} | set(booked) | set(viewed)
    genres_of, names = {}, {}
    for movie_id, genre_id, genre_name in GenreLink.objects.filter(movie_id__in=ids).values_list(
        "movie_id", "genre_id", "genre__name"
    ):
        genres_of.setdefault(movie_id, set()).add(genre_id)
        names[genre_id] = genre_name
    titles = dict(Movie.objects.filter(pk__in=set(booked) | set(viewed)).values_list("pk", "title"))
    sources = [(pk, "booked") for pk in booked] + [
        (pk, "viewed") for pk in viewed if pk not in booked
    ]
    for movie in movies:
        mine = genres_of.get(movie.pk, set())
        best = max(sources, key=lambda s: len(mine & genres_of.get(s[0], set())), default=None)
        if best and mine & genres_of.get(best[0], set()):
            movie.reason = f"Because you {best[1]} {titles[best[0]]}"
        elif mine:
            top = max(mine, key=lambda g: genre_weights.get(g, 0))
            movie.reason = f"Popular in {names[top]}"
        else:
            movie.reason = "Matches what you watch"


def recommended_for(user):
    if not user.is_authenticated:
        return cache.get_or_set("recommendations:popular", cold_start, CACHE_SECONDS)
    return cache.get_or_set(cache_key(user.pk), lambda: compute(user), CACHE_SECONDS)
