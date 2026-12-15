from django.conf import settings
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.paginator import Paginator
from django.db import transaction
from django.db.models import Prefetch
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone

from bookings.models import Booking
from reviews.forms import ReportForm, ReviewForm
from reviews.models import Review
from reviews.services import qualifying_booking

from . import services
from .models import Movie, MovieCast, Seat, SeatBooking, Show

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


@login_required
def book_seats(request, show_id):
    show = get_object_or_404(
        Show.objects.select_related("movie", "screen__theater"), id=show_id, is_active=True
    )
    seats = Seat.objects.filter(show=show).order_by("id")
    context = {"show": show, "seats": seats}
    if request.method != "POST":
        return render(request, "movies/seat_selection.html", context)

    try:
        seat_ids = {int(value) for value in request.POST.getlist("seats")}
    except ValueError:
        seat_ids = set()
    if not seat_ids:
        context["error"] = "Please select at least one seat."
        return render(request, "movies/seat_selection.html", context)

    with transaction.atomic():
        locked = list(
            Seat.objects.select_for_update().filter(show=show, id__in=seat_ids).order_by("id")
        )
        taken = [seat.seat_number for seat in locked if seat.is_booked]
        if len(locked) != len(seat_ids) or taken:
            context["error"] = (
                f"These seats are no longer available: {', '.join(taken)}"
                if taken
                else "Some selected seats do not belong to this show."
            )
            return render(request, "movies/seat_selection.html", context)

        booking = Booking.objects.create(
            user=request.user,
            show=show,
            status=Booking.Status.CONFIRMED,
            confirmed_at=timezone.now(),
        )
        for seat in locked:
            SeatBooking.objects.create(
                user=request.user, seat=seat, movie=show.movie, show=show, booking=booking
            )
            seat.is_booked = True
            seat.save(update_fields=["is_booked"])

    messages.success(request, f"Booking {booking.booking_ref} confirmed.")
    return redirect("profile")
