"""PDF ticket, drawn with ReportLab on one A4 page.

The canvas is created with invariant=1 and the issue time comes from the Ticket row, so
building the same ticket twice gives the same bytes.
"""

import io
import logging
from dataclasses import dataclass, field

import qrcode
from django.conf import settings
from django.core import signing
from django.db.models import Q
from django.urls import reverse
from django.utils import timezone
from PIL import Image
from reportlab.lib.colors import HexColor, white
from reportlab.lib.pagesizes import A4
from reportlab.lib.utils import ImageReader, simpleSplit
from reportlab.pdfgen import canvas

from bookings.models import ShowSeat
from payments.models import Payment

logger = logging.getLogger(__name__)

BRAND = HexColor("#d6336c")
INK = HexColor("#212529")
MUTED = HexColor("#6c757d")
LINE = HexColor("#ced4da")
PANEL = HexColor("#f8f9fa")
SIGNER_SALT = "tickets.verify"


def signature(booking_ref):
    """HMAC of the booking reference with the secret key; nothing personal is signed."""
    return signing.Signer(salt=SIGNER_SALT).sign(booking_ref).rsplit(":", 1)[1]


def signature_is_valid(booking_ref, value):
    try:
        signing.Signer(salt=SIGNER_SALT).unsign(f"{booking_ref}:{value}")
    except signing.BadSignature:
        return False
    return True


def verify_url(booking_ref):
    path = reverse("ticket_verify", args=[booking_ref, signature(booking_ref)])
    return settings.SITE_URL.rstrip("/") + path


@dataclass
class TicketData:
    booking_ref: str
    movie: str
    certification: str
    language: str
    duration: str
    theater: str
    address: str
    screen: str
    date: str
    time: str
    seats: str
    seat_count: int
    payment_ref: str
    amount: str
    customer: str
    issued: str
    verify_url: str
    poster: object = field(default=None, repr=False)


def seat_summary(booking):
    """'Gold: A5, A6 | Silver: C1', in row and seat order."""
    # seat_ids keeps the seats even after a cancellation frees them; older data only has
    # the link from ShowSeat to the booking.
    match = Q(pk__in=booking.seat_ids) if booking.seat_ids else Q(booking=booking)
    seats = (
        ShowSeat.objects.filter(match)
        .select_related("seat")
        .order_by("seat__row_label", "seat__number")
    )
    groups = {}
    for show_seat in seats:
        groups.setdefault(show_seat.seat.get_category_display(), []).append(show_seat.seat.label)
    return " | ".join(f"{name}: {', '.join(labels)}" for name, labels in groups.items()), len(seats)


def clock(moment):
    return moment.strftime("%I:%M %p").lstrip("0")


def ticket_data(booking, issued_at):
    show = booking.show
    movie = show.movie
    theater = show.screen.theater
    start = timezone.localtime(show.start_time)
    issued = timezone.localtime(issued_at)
    seats, count = seat_summary(booking)
    payment_ref = (
        booking.payments.filter(status__in=[Payment.Status.SUCCESS, Payment.Status.REFUNDED])
        .exclude(provider_payment_id=None)
        .order_by("-created_at")
        .values_list("provider_payment_id", flat=True)
        .first()
    )
    language = show.language.name if show.language else ", ".join(
        movie.languages.values_list("name", flat=True)
    )  # fmt: skip
    user = booking.user
    return TicketData(
        booking_ref=booking.booking_ref,
        movie=movie.title,
        certification=movie.get_age_certification_display(),
        language=language or "-",
        duration=movie.duration_display,
        theater=theater.name,
        address=", ".join(part for part in [theater.address.strip(), theater.city.name] if part),
        screen=show.screen.name,
        date=start.strftime("%a, %d %b %Y"),
        time=clock(start),
        seats=seats or "-",
        seat_count=count,
        payment_ref=payment_ref or "Not available",
        amount=f"INR {booking.total_amount:,.2f}",
        customer=user.get_full_name() or user.username,
        issued=f"{issued:%d %b %Y}, {clock(issued)} IST",
        verify_url=verify_url(booking.booking_ref),
        poster=movie.posters.first(),
    )


def poster_image(poster):
    """A small JPEG of the poster, or None if there is no poster or it cannot be read."""
    if poster is None:
        return None
    try:
        with poster.image.open("rb") as f:
            image = Image.open(f)
            image.thumbnail((240, 360))
            out = io.BytesIO()
            image.convert("RGB").save(out, "JPEG", quality=80)
    except Exception:  # a missing or unreadable file must not stop the ticket
        logger.warning("Poster %s could not be read for a ticket", poster.pk, exc_info=True)
        return None
    out.seek(0)
    return ImageReader(out)


def qr_image(url):
    qr = qrcode.QRCode(error_correction=qrcode.constants.ERROR_CORRECT_M, box_size=8, border=2)
    qr.add_data(url)
    qr.make(fit=True)
    out = io.BytesIO()
    qr.make_image(fill_color="black", back_color="white").save(out, "PNG")
    out.seek(0)
    return ImageReader(out)


def build_pdf(booking, issued_at):
    data = ticket_data(booking, issued_at)
    out = io.BytesIO()
    pdf = canvas.Canvas(out, pagesize=A4, invariant=1)
    pdf.setTitle(f"Ticket {data.booking_ref}")
    pdf.setAuthor("BookMySeat")
    draw(pdf, data)
    pdf.showPage()
    pdf.save()
    return out.getvalue()


def label_value(pdf, x, y, label, value, width, size=11):
    """A small grey label with the value under it; returns the y below the value."""
    pdf.setFont("Helvetica", 7.5)
    pdf.setFillColor(MUTED)
    pdf.drawString(x, y, label.upper())
    pdf.setFont("Helvetica-Bold", size)
    pdf.setFillColor(INK)
    y -= size + 3
    for line in simpleSplit(value, "Helvetica-Bold", size, width):
        pdf.drawString(x, y, line)
        y -= size + 3
    return y - 6


def draw(pdf, data):
    page_w, page_h = A4
    left, right = 40, page_w - 40
    width = right - left

    # Brand header
    pdf.setFillColor(BRAND)
    pdf.rect(0, page_h - 70, page_w, 70, stroke=0, fill=1)
    pdf.setFillColor(white)
    pdf.setFont("Helvetica-Bold", 22)
    pdf.drawString(left, page_h - 44, "BookMySeat")
    pdf.setFont("Helvetica", 11)
    pdf.drawRightString(right, page_h - 44, "E-TICKET")

    # Ticket body; its height follows the content, so the border is drawn after it.
    top = page_h - 100
    pdf.setStrokeColor(LINE)
    pdf.setLineWidth(1)

    # Poster and title
    x, y = left + 20, top - 20
    poster = poster_image(data.poster)
    if poster:
        pdf.drawImage(poster, x, y - 135, 90, 135, preserveAspectRatio=True, anchor="n")
    else:
        pdf.setFillColor(PANEL)
        pdf.rect(x, y - 135, 90, 135, stroke=0, fill=1)
        pdf.setFillColor(MUTED)
        pdf.setFont("Helvetica", 8)
        pdf.drawCentredString(x + 45, y - 70, "No poster")
    text_x = x + 110
    text_w = right - 20 - text_x
    pdf.setFillColor(INK)
    pdf.setFont("Helvetica-Bold", 20)
    title_y = y - 18
    for line in simpleSplit(data.movie, "Helvetica-Bold", 20, text_w)[:3]:
        pdf.drawString(text_x, title_y, line)
        title_y -= 24
    pdf.setFont("Helvetica", 10.5)
    pdf.setFillColor(MUTED)
    pdf.drawString(
        text_x, title_y - 2, f"{data.certification}  |  {data.language}  |  {data.duration}"
    )
    label_value(pdf, text_x, title_y - 30, "Theater", data.theater, text_w, size=12)
    pdf.setFont("Helvetica", 9.5)
    pdf.setFillColor(MUTED)
    address_y = title_y - 62
    for line in simpleSplit(data.address, "Helvetica", 9.5, text_w)[:2]:
        pdf.drawString(text_x, address_y, line)
        address_y -= 12

    # Show details grid
    grid_top = y - 160
    col = (width - 40) / 3
    for i, (label, value) in enumerate(
        [("Date", data.date), ("Time", data.time), ("Screen", data.screen)]
    ):
        label_value(pdf, x + i * col, grid_top, label, value, col - 10, size=13)
    seats_label = f"Seats ({data.seat_count})"
    y = label_value(pdf, x, grid_top - 45, seats_label, data.seats, width - 40, size=13)
    half = (width - 40) / 2
    row_y = y - 2
    label_value(pdf, x, row_y, "Booking ID", data.booking_ref, half - 10)
    label_value(pdf, x + half, row_y, "Payment reference", data.payment_ref, half - 10)
    end = min(
        label_value(pdf, x, row_y - 38, "Amount paid", data.amount, half - 10),
        label_value(pdf, x + half, row_y - 38, "Booked by", data.customer, half - 10),
    )
    divider = end - 14
    bottom = divider - 160
    pdf.roundRect(left, bottom, width, top - bottom, 12, stroke=1, fill=0)

    # Perforation: dashed line with a notch cut into each side
    pdf.setDash(4, 4)
    pdf.line(left + 14, divider, right - 14, divider)
    pdf.setDash()
    # A circle on each edge, then the half outside the card painted over, leaves a notch.
    pdf.setFillColor(white)
    pdf.circle(left, divider, 10, stroke=1, fill=1)
    pdf.circle(right, divider, 10, stroke=1, fill=1)
    pdf.rect(left - 11, divider - 11, 11, 22, stroke=0, fill=1)
    pdf.rect(right, divider - 11, 11, 22, stroke=0, fill=1)

    # Stub with QR code
    qr_size = 120
    qr_y = divider - 20 - qr_size
    pdf.drawImage(qr_image(data.verify_url), left + 20, qr_y, qr_size, qr_size)
    stub_x = left + 20 + qr_size + 20
    pdf.setFillColor(INK)
    pdf.setFont("Helvetica-Bold", 12)
    pdf.drawString(stub_x, divider - 40, "Show this QR code at the entrance")
    pdf.setFont("Helvetica", 10)
    pdf.setFillColor(MUTED)
    pdf.drawString(stub_x, divider - 58, "Staff scan it to check the ticket in.")
    pdf.setFont("Helvetica-Bold", 16)
    pdf.setFillColor(INK)
    pdf.drawString(stub_x, divider - 90, data.booking_ref)
    pdf.setFont("Helvetica", 9)
    pdf.setFillColor(MUTED)
    pdf.drawString(stub_x, divider - 108, f"Issued {data.issued}")

    # Terms
    terms = (
        "Valid only for the show, date and seats above. Each ticket can be scanned once. "
        f"Cancel from My Bookings up to {settings.BOOKING_CANCEL_CUTOFF_HOURS} hours before "
        "the show for a full refund. Please arrive 15 minutes early."
    )
    pdf.setFont("Helvetica", 8.5)
    pdf.setFillColor(MUTED)
    terms_y = bottom - 25
    for line in simpleSplit(terms, "Helvetica", 8.5, width):
        pdf.drawString(left, terms_y, line)
        terms_y -= 11
