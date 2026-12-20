from django.contrib import messages
from django.contrib.admin.views.decorators import staff_member_required
from django.contrib.auth.decorators import login_required
from django.http import Http404, HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_POST

from bookings.models import Booking

from . import pdf, services


@login_required
def ticket_download(request, booking_ref):
    """The owner (or staff) downloads the PDF; anyone else gets 404, not 403."""
    bookings = Booking.objects.filter(status=Booking.Status.CONFIRMED)
    if not request.user.is_staff:
        bookings = bookings.filter(user=request.user)
    booking = get_object_or_404(bookings, booking_ref=booking_ref)
    content = services.ensure_pdf(services.ticket_for(booking))
    response = HttpResponse(content, content_type="application/pdf")
    response["Content-Disposition"] = f'attachment; filename="{services.file_name(booking)}"'
    response["Cache-Control"] = "private, no-store"
    return response


def find_booking(booking_ref, signature):
    if not pdf.signature_is_valid(booking_ref, signature):
        return None
    return (
        Booking.objects.select_related("show__movie", "show__screen__theater__city")
        .filter(booking_ref=booking_ref)
        .first()
    )


@never_cache
def ticket_verify(request, booking_ref, signature):
    """Public page the QR code opens. Shows the show and seats, never the customer."""
    booking = find_booking(booking_ref, signature)
    status = services.status_of(booking)
    context = {"status": status, "booking": booking, "signature": signature}
    if booking is not None:
        context["start"] = timezone.localtime(booking.show.start_time)
        context["seats"], context["seat_count"] = pdf.seat_summary(booking)
    return render(request, "tickets/verify.html", context, status=404 if booking is None else 200)


@require_POST
@staff_member_required
def ticket_check_in(request, booking_ref, signature):
    if find_booking(booking_ref, signature) is None:
        raise Http404
    status = services.check_in(booking_ref)
    if status == services.VALID:
        messages.success(request, f"{booking_ref} checked in. Let the customer in.")
    else:
        messages.error(request, f"Not checked in: the ticket is {status.lower()}.")
    return redirect("ticket_verify", booking_ref, signature)
