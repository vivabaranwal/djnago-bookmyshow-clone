from django.conf import settings
from django.shortcuts import get_object_or_404, render
from django.urls import reverse

from movies.models import Show


def seat_map(request, show_id):
    show = get_object_or_404(
        Show.objects.select_related("movie", "screen__theater__city", "language"),
        pk=show_id,
        is_active=True,
    )
    seat_config = {
        "seatsUrl": reverse("api_show_seats", args=[show.pk]),
        "holdUrl": reverse("api_hold_create", args=[show.pk]),
        "holdDetailUrl": reverse("api_hold_detail", args=["00000000-0000-0000-0000-000000000000"]),
        "loginUrl": f"{reverse('login')}?next={request.path}",
        "loggedIn": request.user.is_authenticated,
        "maxSeats": settings.MAX_SEATS_PER_BOOKING,
    }
    context = {
        "show": show,
        "hold_seconds": settings.SEAT_HOLD_SECONDS,
        "max_seats": settings.MAX_SEATS_PER_BOOKING,
        "seat_config": seat_config,
    }
    return render(request, "bookings/seat_map.html", context)
