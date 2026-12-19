from django.conf import settings
from django.core.paginator import Paginator
from django.db.models import Prefetch
from django.http import JsonResponse
from django.shortcuts import get_object_or_404, render
from django.template.loader import render_to_string
from django.utils import timezone

from reviews.forms import ReportForm, ReviewForm
from reviews.models import Review
from reviews.services import qualifying_booking

from . import discovery, recommendations, services
from .models import City, Movie, MovieCast, Show, Theater

REVIEW_SORTS = {
    "newest": ["-created_at", "-id"],
    "highest": ["-rating", "-created_at", "-id"],
    "lowest": ["rating", "-created_at", "-id"],
}


def movie_list(request):
    """Search, filter, sort and paginate movies. With ?partial=1 it returns only the
    results block and counts as JSON, which the page uses to update without reloading."""
    filterset = discovery.MovieFilter(request.GET, queryset=Movie.objects.all())
    valid = filterset.is_valid()
    data = filterset.form.cleaned_data  # invalid fields are left out and reported
    movies = discovery.apply(Movie.objects.all(), data)
    page_size = discovery.page_size(request.GET.get("page_size"))
    page = Paginator(movies, page_size).get_page(request.GET.get("page"))
    facets = discovery.facet_counts(data)
    context = {
        "errors": [] if valid else [e for errors in filterset.errors.values() for e in errors],
        "page": page,
        "data": data,
        "facets": facets,
        "chips": discovery.active_chips(request.GET, data, facets),
        "sorts": discovery.SORTS,
        "page_sizes": discovery.PAGE_SIZES,
        "page_size": page_size,
        "time_slots": discovery.TIME_SLOTS,
        "cities": City.objects.order_by("name"),
        "theaters": Theater.objects.filter(is_active=True).select_related("city"),
        "query_string": discovery.without(request.GET, "page", "partial"),
    }
    if request.GET.get("partial") == "1":
        return JsonResponse(
            {
                "count": page.paginator.count,
                "html": render_to_string("movies/_results.html", context, request),
                "facets": {
                    "genre": {g["slug"]: g["n"] for g in facets["genres"]},
                    "language": {lang["code"]: lang["n"] for lang in facets["languages"]},
                },
            }
        )
    if request.user.is_authenticated:
        context["recommended"] = recommendations.recommended_for(request.user)
    return render(request, "movies/movie_list.html", context)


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
    recommendations.record_view(request, movie)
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
