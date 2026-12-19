"""Streaming CSV reports. Row-level reports read the database in chunks, so memory stays
flat however many bookings match."""

import csv
from datetime import datetime

from django.db.models import F, OuterRef, Subquery
from django.http import StreamingHttpResponse
from django.utils import timezone

from bookings.models import Booking
from payments.models import Refund

from . import services

CHUNK = 2000
FORMULA_START = ("=", "+", "-", "@", "\t", "\r")


class Echo:
    def write(self, value):
        return value


def cell(value):
    if isinstance(value, datetime):
        return timezone.localtime(value).strftime("%Y-%m-%d %H:%M")
    if value is None:
        return ""
    if isinstance(value, str) and value.startswith(FORMULA_START):
        # Stops spreadsheet apps from running a cell as a formula (CSV injection).
        return "'" + value
    return value


def stream(filename, header, rows):
    writer = csv.writer(Echo())

    def lines():
        yield "﻿"  # lets Excel detect UTF-8
        yield writer.writerow(header)
        for row in rows:
            yield writer.writerow([cell(value) for value in row])

    response = StreamingHttpResponse(lines(), content_type="text/csv; charset=utf-8")
    response["Content-Disposition"] = f'attachment; filename="{filename}"'
    return response


def revenue(f):
    for point in services.revenue(f)["series"]:
        yield point["period"], point["gross"], point["refunds"], point["net"]


def bookings(f):
    """Every booking created in the range, whatever its status."""
    rows = (
        Booking.objects.filter(
            created_at__gte=f.start, created_at__lt=f.end, **f.show_filter("show__")
        )
        .order_by("created_at")
        .values_list(
            "booking_ref",
            "created_at",
            "confirmed_at",
            "cancelled_at",
            "status",
            "user__username",
            "show__movie__title",
            "show__screen__theater__name",
            "show__screen__name",
            "show__start_time",
            "seat_ids__len",
            "total_amount",
        )
    )
    for row in rows.iterator(chunk_size=CHUNK):
        yield (*row[:10], row[10] or 0, row[11])


def occupancy(f):
    for theater in services.occupancy(f)["theaters"]:
        for screen in theater["screens"]:
            yield (
                theater["name"],
                screen["name"],
                screen["shows"],
                screen["seats"],
                screen["booked"],
                screen["occupancy"],
            )


def movies(f):
    for rank, row in enumerate(services.movie_rows(f), start=1):
        yield rank, row["title"], row["bookings"], row["tickets"], row["revenue"]


def cancellations(f):
    """Each sold booking in the range that was cancelled, with its latest refund status."""
    latest_refund = Refund.objects.filter(payment__booking=OuterRef("pk")).order_by("-created_at")
    rows = (
        services.sold(f)
        .filter(status__in=services.CANCELLED)
        .annotate(
            refund_status=Subquery(latest_refund.values("status")[:1]),
            refund_amount=Subquery(latest_refund.values("amount")[:1]),
            delay=F("cancelled_at") - F("confirmed_at"),
        )
        .order_by("confirmed_at")
        .values_list(
            "booking_ref",
            "user__username",
            "show__movie__title",
            "show__screen__theater__name",
            "confirmed_at",
            "cancelled_at",
            "delay",
            "total_amount",
            "refund_status",
            "refund_amount",
        )
    )
    for row in rows.iterator(chunk_size=CHUNK):
        delay = round(row[6].total_seconds() / 3600, 1) if row[6] else None
        yield (*row[:6], delay, *row[7:])


def users(f):
    for point in services.user_growth(f)["series"]:
        yield point["period"], point["new_users"], point["total_users"]


REPORTS = {
    "revenue": (revenue, ["Period start", "Gross", "Refunds", "Net"]),
    "bookings": (
        bookings,
        [
            "Booking ref",
            "Created",
            "Confirmed",
            "Cancelled",
            "Status",
            "User",
            "Movie",
            "Theater",
            "Screen",
            "Show starts",
            "Tickets",
            "Amount",
        ],
    ),
    "occupancy": (
        occupancy,
        ["Theater", "Screen", "Shows", "Seats", "Booked seats", "Occupancy %"],
    ),
    "movies": (movies, ["Rank", "Movie", "Bookings", "Tickets", "Revenue"]),
    "cancellations": (
        cancellations,
        [
            "Booking ref",
            "User",
            "Movie",
            "Theater",
            "Confirmed",
            "Cancelled",
            "Hours to cancel",
            "Amount",
            "Refund status",
            "Refund amount",
        ],
    ),
    "users": (users, ["Period start", "New users", "Total users"]),
}


def export(name, f):
    rows, header = REPORTS[name]
    filename = f"{name}_{f.date_from}_to_{f.date_to}.csv"
    return stream(filename, header, rows(f))
