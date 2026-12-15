from datetime import timedelta

from django.core.exceptions import ValidationError
from django.db.models import Count, Exists, OuterRef, Q, Subquery
from django.utils import timezone

from bookings.models import Booking

from .models import Movie, MoviePoster, Show

RECOMMENDATION_LIMIT = 8


def check_show_overlap(show):
    """Raise ValidationError if an active show on the same screen overlaps this one."""
    if not show.is_active:
        return
    clash = (
        Show.objects.filter(
            screen_id=show.screen_id,
            is_active=True,
            start_time__lt=show.end_time,
            end_time__gt=show.start_time,
        )
        .exclude(pk=show.pk)
        .select_related("movie")
        .first()
    )
    if clash:
        raise ValidationError(
            f"This screen already has {clash.movie.title} from "
            f"{timezone.localtime(clash.start_time):%d %b %H:%M} to "
            f"{timezone.localtime(clash.end_time):%H:%M}."
        )


def create_show(**fields):
    show = Show(**fields)
    show.full_clean()
    show.save()
    return show


def with_primary_poster(queryset):
    poster = MoviePoster.objects.filter(movie=OuterRef("pk"), is_primary=True).values("image")[:1]
    return queryset.annotate(primary_poster=Subquery(poster))


def active_movies():
    return with_primary_poster(Movie.objects.filter(is_active=True))


def similar_movies(movie, genre_ids, language_ids, limit=RECOMMENDATION_LIMIT):
    """Movies sharing a genre and a language, ranked by shared genres then rating."""
    if not genre_ids or not language_ids:
        return []
    same_language = Movie.languages.through.objects.filter(
        movie_id=OuterRef("pk"), language_id__in=language_ids
    )
    return list(
        active_movies()
        .exclude(pk=movie.pk)
        .filter(Exists(same_language))
        .annotate(shared_genres=Count("genres", filter=Q(genres__in=genre_ids), distinct=True))
        .filter(shared_genres__gte=1)
        .order_by("-shared_genres", "-average_rating", "-id")[:limit]
    )


def trending_movies(days=7, limit=RECOMMENDATION_LIMIT):
    """Movies with the most confirmed bookings in the last `days` days."""
    since = timezone.now() - timedelta(days=days)
    recent = Q(
        shows__bookings__status=Booking.Status.CONFIRMED,
        shows__bookings__confirmed_at__gte=since,
    )
    return list(
        active_movies()
        .annotate(recent_bookings=Count("shows__bookings", filter=recent, distinct=True))
        .filter(recent_bookings__gt=0)
        .order_by("-recent_bookings", "-average_rating", "-id")[:limit]
    )


def recently_released(days=30, limit=RECOMMENDATION_LIMIT):
    today = timezone.localdate()
    return list(
        active_movies()
        .filter(release_date__lte=today, release_date__gte=today - timedelta(days=days))
        .order_by("-release_date", "-id")[:limit]
    )
