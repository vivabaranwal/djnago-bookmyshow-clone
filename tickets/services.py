"""Ticket PDFs, confirmation emails and check-in.

Flow: confirm_payment marks the ticket email PENDING inside its transaction and, after
commit, queues generate_ticket_pdf then send_ticket_email. Queueing never raises: if the
broker is down the booking still succeeds and the sweep task picks the ticket up later.
"""

import logging
from datetime import timedelta

from django.conf import settings
from django.core.mail import EmailMultiAlternatives
from django.db import transaction
from django.db.models import F
from django.template.loader import render_to_string
from django.urls import reverse
from django.utils import timezone

from bookings.models import Booking

from . import pdf
from .models import Ticket

logger = logging.getLogger(__name__)

VALID = "VALID"
INVALID = "INVALID"
USED = "ALREADY USED"
CANCELLED = "CANCELLED"

SWEEP_WINDOW = timedelta(hours=24)
# A ticket is only swept when nothing has happened to it for this long, so the sweep does
# not race the first attempt or a retry that is still waiting.
SWEEP_IDLE = timedelta(minutes=10)
# Each queued chain retries 5 times; the sweep may start a new chain until this many sends.
MAX_TOTAL_ATTEMPTS = 18


def ticket_for(booking):
    ticket, _ = Ticket.objects.get_or_create(booking=booking)
    return ticket


def ensure_pdf(ticket):
    """Build and store the PDF if it is missing; returns the bytes."""
    if ticket.pdf_file:
        return bytes(ticket.pdf_file)
    booking = (
        Booking.objects.select_related(
            "user", "show__movie", "show__language", "show__screen__theater__city"
        )
        .prefetch_related("show__movie__posters")
        .get(pk=ticket.booking_id)
    )
    generated_at = ticket.generated_at or timezone.now()
    content = pdf.build_pdf(booking, generated_at)
    Ticket.objects.filter(pk=ticket.pk).update(pdf_file=content, generated_at=generated_at)
    ticket.pdf_file, ticket.generated_at = content, generated_at
    return content


def file_name(booking):
    return f"ticket-{booking.booking_ref}.pdf"


def request_email(booking):
    """Call inside the confirming transaction: mark the email PENDING and queue it on commit."""
    Ticket.objects.update_or_create(
        booking=booking, defaults={"email_status": Ticket.EmailStatus.PENDING}
    )
    transaction.on_commit(lambda: enqueue_ticket(booking.pk))


def enqueue_ticket(booking_id):
    """Queue PDF generation then the email. Never raises; returns whether it was queued."""
    from celery import chain

    from .tasks import generate_ticket_pdf, send_ticket_email

    try:
        chain(generate_ticket_pdf.si(booking_id), send_ticket_email.si(booking_id)).apply_async(
            retry=False
        )
    except Exception:  # broker down or misconfigured; the sweep task will retry
        logger.exception("Could not queue the ticket email for booking %s", booking_id)
        return False
    return True


def safe_delay(task, *args):
    try:
        task.apply_async(args=args, retry=False)
    except Exception:
        logger.exception("Could not queue %s%s", task.name, args)


def send_ticket_email(booking_id):
    """Send the ticket once. The row lock makes two workers sending together impossible."""
    with transaction.atomic():
        Ticket.objects.get_or_create(
            booking_id=booking_id, defaults={"email_status": Ticket.EmailStatus.PENDING}
        )
        ticket = Ticket.objects.select_for_update().get(booking_id=booking_id)
        if ticket.email_status == Ticket.EmailStatus.SENT:
            return False
        booking = Booking.objects.select_related("user", "show__movie").get(pk=booking_id)
        if booking.status != Booking.Status.CONFIRMED or not booking.user.email:
            Ticket.objects.filter(pk=ticket.pk).update(
                email_status=Ticket.EmailStatus.NOT_REQUESTED,
                last_error="Booking not confirmed or the user has no email address.",
            )
            return False
        content = ensure_pdf(ticket)
        ticket_email(booking, content).send()
        Ticket.objects.filter(pk=ticket.pk).update(
            email_status=Ticket.EmailStatus.SENT,
            email_attempts=F("email_attempts") + 1,
            sent_at=timezone.now(),
            last_error="",
        )
    return True


def record_failure(booking_id, error, final):
    """Count a failed send; after the last retry the status becomes FAILED."""
    Ticket.objects.get_or_create(booking_id=booking_id)
    Ticket.objects.filter(booking_id=booking_id).update(
        email_attempts=F("email_attempts") + 1,
        last_error=f"{type(error).__name__}: {error}"[:1000],
        email_status=Ticket.EmailStatus.FAILED if final else Ticket.EmailStatus.PENDING,
    )


def absolute(path):
    return settings.SITE_URL.rstrip("/") + path


def ticket_email(booking, content):
    data = pdf.ticket_data(booking, timezone.now())
    context = {
        "data": data,
        "booking_url": absolute(reverse("booking_detail", args=[booking.booking_ref])),
        "download_url": absolute(reverse("ticket_download", args=[booking.booking_ref])),
    }
    message = EmailMultiAlternatives(
        subject=f"Your ticket for {data.movie} | {booking.booking_ref}",
        body=render_to_string("tickets/email/ticket.txt", context),
        to=[booking.user.email],
    )
    message.attach_alternative(render_to_string("tickets/email/ticket.html", context), "text/html")
    message.attach(file_name(booking), content, "application/pdf")
    return message


def send_cancellation_email(booking_id):
    booking = Booking.objects.select_related("user", "show__movie").get(pk=booking_id)
    if booking.status not in (Booking.Status.CANCELLED, Booking.Status.REFUNDED):
        return False
    if not booking.user.email:
        return False
    context = {
        "booking": booking,
        "start": timezone.localtime(booking.show.start_time),
        "booking_url": absolute(reverse("booking_detail", args=[booking.booking_ref])),
    }
    EmailMultiAlternatives(
        subject=f"Booking cancelled: {booking.show.movie.title} | {booking.booking_ref}",
        body=render_to_string("tickets/email/cancelled.txt", context),
        to=[booking.user.email],
    ).send()
    return True


def sweep():
    """Queue again every recent ticket email that is still PENDING or FAILED."""
    now = timezone.now()
    booking_ids = list(
        Ticket.objects.filter(
            email_status__in=[Ticket.EmailStatus.PENDING, Ticket.EmailStatus.FAILED],
            email_attempts__lt=MAX_TOTAL_ATTEMPTS,
            updated_at__lt=now - SWEEP_IDLE,
            booking__status=Booking.Status.CONFIRMED,
            booking__confirmed_at__gte=now - SWEEP_WINDOW,
        ).values_list("booking_id", flat=True)
    )
    for booking_id in booking_ids:
        # Touch the row so the next sweep waits for this attempt.
        Ticket.objects.filter(booking_id=booking_id).update(updated_at=now)
        enqueue_ticket(booking_id)
    return len(booking_ids)


def resend(tickets):
    """Admin action: send again, even if the email was already sent."""
    ids = list(tickets.values_list("booking_id", flat=True))
    Ticket.objects.filter(booking_id__in=ids).update(
        email_status=Ticket.EmailStatus.PENDING, last_error=""
    )
    for booking_id in ids:
        enqueue_ticket(booking_id)
    return len(ids)


def status_of(booking):
    if booking is None:
        return INVALID
    if booking.status in (Booking.Status.CANCELLED, Booking.Status.REFUNDED):
        return CANCELLED
    if booking.status != Booking.Status.CONFIRMED:
        return INVALID
    if booking.checked_in_at:
        return USED
    return VALID


def check_in(booking_ref):
    """Mark a valid ticket as used. Returns the status before the scan."""
    with transaction.atomic():
        booking = Booking.objects.select_for_update().filter(booking_ref=booking_ref).first()
        status = status_of(booking)
        if status == VALID:
            booking.checked_in_at = timezone.now()
            booking.save(update_fields=["checked_in_at"])
    return status
