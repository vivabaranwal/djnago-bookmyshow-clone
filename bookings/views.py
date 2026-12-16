from django.conf import settings
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.paginator import Paginator
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.http import require_POST

from movies.models import Show
from payments import services as payment_services
from payments.models import Payment

from .models import Booking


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
        "paymentStartUrl": reverse("api_payment_start"),
        "paymentVerifyUrl": reverse("api_payment_verify"),
        "paymentFailedUrl": reverse("api_payment_failed"),
        "paymentCancelUrl": reverse("api_payment_cancel"),
        "releaseBookingUrl": reverse("api_booking_release", args=["BOOKING_REF"]),
    }
    context = {
        "show": show,
        "hold_seconds": settings.SEAT_HOLD_SECONDS,
        "max_seats": settings.MAX_SEATS_PER_BOOKING,
        "seat_config": seat_config,
    }
    return render(request, "bookings/seat_map.html", context)


BOOKING_FILTERS = {
    "upcoming": lambda qs, now: qs.filter(show__start_time__gte=now),
    "past": lambda qs, now: qs.filter(show__start_time__lt=now),
}


@login_required
def history(request):
    """My Bookings and Payment History tabs, both paginated and filterable by status."""
    tab = "payments" if request.GET.get("tab") == "payments" else "bookings"
    status = request.GET.get("status", "")
    if tab == "bookings":
        items = (
            Booking.objects.filter(user=request.user)
            .select_related("show__movie", "show__screen__theater")
            .prefetch_related("show_seats__seat")
        )
        statuses = Booking.Status.choices
        when = request.GET.get("when", "")
        if when in BOOKING_FILTERS:
            items = BOOKING_FILTERS[when](items, timezone.now())
    else:
        items = Payment.objects.filter(booking__user=request.user).select_related(
            "booking__show__movie"
        )
        statuses = Payment.Status.choices
        when = ""
    if status in dict(statuses):
        items = items.filter(status=status)
    page = Paginator(items, 10).get_page(request.GET.get("page"))
    context = {
        "tab": tab,
        "page": page,
        "statuses": statuses,
        "status": status,
        "when": when,
    }
    return render(request, "bookings/history.html", context)


@login_required
def booking_detail(request, booking_ref):
    booking = get_object_or_404(
        Booking.objects.select_related("show__movie", "show__screen__theater__city"),
        booking_ref=booking_ref,
        user=request.user,
    )
    context = {
        "booking": booking,
        "seats": booking.show_seats.select_related("seat").order_by(
            "seat__row_label", "seat__number"
        ),
        "payments": booking.payments.prefetch_related("refunds"),
        "can_cancel": payment_services.can_cancel(booking),
        "cutoff_hours": settings.BOOKING_CANCEL_CUTOFF_HOURS,
    }
    return render(request, "bookings/booking_detail.html", context)


@login_required
@require_POST
def cancel_booking(request, booking_ref):
    try:
        booking = payment_services.cancel_booking(request.user, booking_ref)
    except payment_services.PaymentError as exc:
        messages.error(request, str(exc))
    else:
        messages.success(
            request,
            f"Booking {booking.booking_ref} was cancelled. A full refund of Rs "
            f"{booking.total_amount} has been started.",
        )
    return redirect("booking_detail", booking_ref=booking_ref)
