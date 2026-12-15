from django.conf import settings
from django.core.paginator import Paginator
from django.db.models import Prefetch
from django.shortcuts import get_object_or_404, render
from django.utils import timezone

from reviews.forms import ReportForm, ReviewForm
from reviews.models import Review
from reviews.services import qualifying_booking

from . import services
from .models import Movie, MovieCast, Show

REVIEW_SORTS = {
    "newest": ["-created_at", "-id"],
    "highest": ["-rating", "-created_at", "-id"],
    "lowest": ["rating", "-created_at", "-id"],
}


def movie_list(request):
    query = request.GET.get("search", "").strip()
    movies = services.active_movies()
    if query:
        movies = movies.filter(title__icontains=query)
    return render(request, "movies/movie_list.html", {"movies": movies, "search": query})


def movie_detail(request, slug):
    movie = get_object_or_404(
        Movie.objects.filter(is_active=True).prefetch_related(
            "genres",
            "languages",
            "posters",
            Prefetch("credits", queryset=MovieCast.objects.select_related("cast_member")),
        ),
        slug=slug,
    )
    sort = request.GET.get("sort", "newest")
    if sort not in REVIEW_SORTS:
        sort = "newest"
    reviews = (
        Review.objects.filter(movie=movie, is_hidden=False)
        .select_related("user")
        .order_by(*REVIEW_SORTS[sort])
    )
    page = Paginator(reviews, settings.REVIEWS_PER_PAGE).get_page(request.GET.get("page"))

    user_review = None
    can_review = False
    if request.user.is_authenticated:
        user_review = Review.objects.filter(movie=movie, user=request.user).first()
        can_review = user_review is None and qualifying_booking(request.user, movie) is not None

    genre_ids = [g.id for g in movie.genres.all()]
    language_ids = [lang.id for lang in movie.languages.all()]
    context = {
        "movie": movie,
        "page": page,
        "sort": sort,
        "user_review": user_review,
        "can_review": can_review,
        "review_form": ReviewForm() if can_review else None,
        "report_form": ReportForm(),
        "similar": services.similar_movies(movie, genre_ids, language_ids),
        "trending": services.trending_movies(),
        "recent": services.recently_released(),
    }
    return render(request, "movies/movie_detail.html", context)


def theater_list(request, movie_id):
    movie = get_object_or_404(Movie, id=movie_id, is_active=True)
    shows = (
        Show.objects.filter(movie=movie, is_active=True, start_time__gte=timezone.now())
        .select_related("screen__theater__city", "language")
        .order_by("screen__theater__city__name", "screen__theater__name", "start_time")
    )
    return render(request, "movies/theater_list.html", {"movie": movie, "shows": shows})
