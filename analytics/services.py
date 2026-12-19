"""Dashboard metrics. Every number is aggregated in PostgreSQL; Python only reshapes the
few grouped rows that come back.

Definitions used throughout:
- A booking is "sold" once payment confirmed it (confirmed_at is set). Revenue, booking
  counts, peak hours and cancellation rates are counted by confirmed_at.
- Refunds are the amounts of sold bookings that were later cancelled (cancellation is
  always a full refund), so net revenue = gross - refunds.
- Rankings (movies, theaters) use bookings that are still confirmed.
- Occupancy uses shows that start inside the range: booked seats / all seats.
"""

from datetime import timedelta
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.db.models import Avg, Count, DecimalField, DurationField, F, Q, Sum
from django.db.models.functions import Coalesce, ExtractHour, ExtractIsoWeekDay, Trunc
from django.utils import timezone

from bookings.models import Booking, ShowSeat
from movies.models import Show
from payments.models import Refund

from .filters import local_midnight

ZERO = Decimal("0")
CANCELLED = [Booking.Status.CANCELLED, Booking.Status.REFUNDED]
WEEKDAYS = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]


def money(value):
    return float(round(value or ZERO, 2))


def growth(current, previous):
    """Percent change, or None when there is nothing to compare with."""
    if not previous:
        return None
    return round((float(current) - float(previous)) / float(previous) * 100, 1)


def percent(part, whole):
    return round(part / whole * 100, 1) if whole else 0.0


def total(field, condition=None):
    return Coalesce(Sum(field, filter=condition), ZERO, output_field=DecimalField())


def tickets(condition=None):
    # array_length() of seat_ids; empty arrays give NULL, so count those as 0.
    return Coalesce(Sum("seat_ids__len", filter=condition), 0)


def sold(f, start=None, end=None):
    return Booking.objects.filter(
        confirmed_at__gte=start or f.start,
        confirmed_at__lt=end or f.end,
        **f.show_filter("show__"),
    )


def bucket_starts(f):
    """Every period start in the range, so charts show empty periods as zero."""
    step, current = f.granularity, f.date_from
    if step == "week":
        current -= timedelta(days=current.weekday())
    elif step == "month":
        current = current.replace(day=1)
    elif step == "year":
        current = current.replace(month=1, day=1)
    starts = []
    while current <= f.date_to:
        starts.append(current)
        if step == "day":
            current += timedelta(days=1)
        elif step == "week":
            current += timedelta(days=7)
        elif step == "month":
            current = (current.replace(day=28) + timedelta(days=4)).replace(day=1)
        else:
            current = current.replace(year=current.year + 1)
    return starts


def by_bucket(rows):
    return {timezone.localtime(row["bucket"]).date(): row for row in rows}


def summary(f):
    """KPI cards: calendar-period revenue plus totals for the range and the period before."""
    now = timezone.localtime()
    today = now.date()
    periods = [
        ("today", "Today", today),
        ("week", "This week", today - timedelta(days=today.weekday())),
        ("month", "This month", today.replace(day=1)),
        ("year", "This year", today.replace(month=1, day=1)),
    ]
    earliest = min(local_midnight(periods[-1][2]), f.prev_start)
    windows = {key: Q(confirmed_at__gte=local_midnight(day)) for key, _, day in periods}
    windows["range"] = Q(confirmed_at__gte=f.start, confirmed_at__lt=f.end)
    windows["previous"] = Q(confirmed_at__gte=f.prev_start, confirmed_at__lt=f.start)

    aggregates = {}
    for key, window in windows.items():
        aggregates[f"{key}_gross"] = total("total_amount", window)
        aggregates[f"{key}_refunds"] = total("total_amount", window & Q(status__in=CANCELLED))
        aggregates[f"{key}_bookings"] = Count("id", filter=window)
    for key in ("range", "previous"):
        aggregates[f"{key}_tickets"] = tickets(windows[key])
    row = sold(f, start=earliest, end=max(f.end, now + timedelta(seconds=1))).aggregate(
        **aggregates
    )

    def block(key):
        gross, refunds = row[f"{key}_gross"], row[f"{key}_refunds"]
        return {
            "gross": money(gross),
            "refunds": money(refunds),
            "net": money(gross - refunds),
            "bookings": row[f"{key}_bookings"],
        }

    current, previous = block("range"), block("previous")
    current["tickets"] = row["range_tickets"]
    previous["tickets"] = row["previous_tickets"]
    current["avg_ticket_price"] = (
        round(current["gross"] / current["tickets"], 2) if current["tickets"] else 0
    )
    return {
        "periods": [{"key": key, "label": label, **block(key)} for key, label, _ in periods],
        "range": current,
        "previous": previous,
        "growth": {
            "net": growth(current["net"], previous["net"]),
            "bookings": growth(current["bookings"], previous["bookings"]),
        },
    }


def revenue(f):
    """Gross, refunds and net revenue per period."""
    rows = by_bucket(
        sold(f)
        .annotate(bucket=Trunc("confirmed_at", f.granularity))
        .values("bucket")
        .annotate(
            gross=total("total_amount"),
            refunds=total("total_amount", Q(status__in=CANCELLED)),
        )
        .order_by("bucket")
    )
    series = []
    for start in bucket_starts(f):
        row = rows.get(start, {})
        gross, refunds = row.get("gross", ZERO), row.get("refunds", ZERO)
        series.append(
            {
                "period": start.isoformat(),
                "gross": money(gross),
                "refunds": money(refunds),
                "net": money(gross - refunds),
            }
        )
    return {"granularity": f.granularity, "series": series}


def bookings(f):
    """Bookings and tickets per period, each period's growth, and the range against the
    period before it."""
    rows = by_bucket(
        sold(f)
        .annotate(bucket=Trunc("confirmed_at", f.granularity))
        .values("bucket")
        .annotate(bookings=Count("id"), tickets=tickets())
        .order_by("bucket")
    )
    series, previous = [], None
    for start in bucket_starts(f):
        row = rows.get(start, {})
        count = row.get("bookings", 0)
        series.append(
            {
                "period": start.isoformat(),
                "bookings": count,
                "tickets": row.get("tickets", 0),
                "growth": growth(count, previous) if previous is not None else None,
            }
        )
        previous = count
    totals = sold(f, start=f.prev_start).aggregate(
        current=Count("id", filter=Q(confirmed_at__gte=f.start)),
        previous=Count("id", filter=Q(confirmed_at__lt=f.start)),
    )
    return {
        "granularity": f.granularity,
        "series": series,
        "total": totals["current"],
        "previous_total": totals["previous"],
        "growth": growth(totals["current"], totals["previous"]),
    }


def occupancy_rows(f):
    """Seats and booked seats per screen for shows starting in the range.

    The seat counts group by screen id only, so PostgreSQL can hash-aggregate the seat
    rows; names and show counts come from the much smaller show table."""
    shows = Show.objects.filter(
        start_time__gte=f.start, start_time__lt=f.end, is_active=True, **f.show_filter("")
    )
    screens = (
        shows.values(
            "screen_id",
            screen_name=F("screen__name"),
            theater_id=F("screen__theater_id"),
            theater_name=F("screen__theater__name"),
        )
        .annotate(shows=Count("id"))
        .order_by()
    )
    seats = {
        row["screen_id"]: row
        for row in ShowSeat.objects.filter(show__in=shows.values("id"))
        .values(screen_id=F("show__screen_id"))
        .annotate(
            seats=Count("id"),
            booked=Count("id", filter=Q(status=ShowSeat.Status.BOOKED)),
        )
        .order_by()
    }
    return [
        {**row, **{k: seats.get(row["screen_id"], {}).get(k, 0) for k in ("seats", "booked")}}
        for row in screens
    ]


def theater_occupancy(rows):
    theaters = {}
    for row in rows:
        theater = theaters.setdefault(
            row["theater_id"],
            {
                "id": row["theater_id"],
                "name": row["theater_name"],
                "shows": 0,
                "seats": 0,
                "booked": 0,
                "screens": [],
            },
        )
        for key in ("shows", "seats", "booked"):
            theater[key] += row[key]
        theater["screens"].append(
            {
                "id": row["screen_id"],
                "name": row["screen_name"],
                "shows": row["shows"],
                "seats": row["seats"],
                "booked": row["booked"],
                "occupancy": percent(row["booked"], row["seats"]),
            }
        )
    result = []
    for theater in theaters.values():
        theater["occupancy"] = percent(theater["booked"], theater["seats"])
        theater["screens"].sort(key=lambda s: s["name"])
        result.append(theater)
    result.sort(key=lambda t: (-t["occupancy"], t["name"]))
    return result


def occupancy(f):
    theaters = theater_occupancy(occupancy_rows(f))
    seats = sum(t["seats"] for t in theaters)
    booked = sum(t["booked"] for t in theaters)
    return {"overall": percent(booked, seats), "theaters": theaters}


def movie_rows(f):
    return list(
        sold(f)
        .filter(status=Booking.Status.CONFIRMED)
        .values(movie_id=F("show__movie_id"), title=F("show__movie__title"))
        .annotate(bookings=Count("id"), tickets=tickets(), revenue=total("total_amount"))
        .order_by("-tickets", "title")
    )


def top_movies(f, limit=10):
    rows = [{**row, "revenue": money(row["revenue"])} for row in movie_rows(f)]
    return {
        "by_tickets": rows[:limit],
        "by_revenue": sorted(rows, key=lambda r: (-r["revenue"], r["title"]))[:limit],
    }


def top_theaters(f, limit=10):
    revenue_rows = (
        sold(f)
        .filter(status=Booking.Status.CONFIRMED)
        .values(theater_id=F("show__screen__theater_id"), name=F("show__screen__theater__name"))
        .annotate(bookings=Count("id"), tickets=tickets(), revenue=total("total_amount"))
        .order_by("-revenue", "name")[:limit]
    )
    by_revenue = [{**row, "revenue": money(row["revenue"])} for row in revenue_rows]
    by_occupancy = [
        {key: t[key] for key in ("id", "name", "shows", "seats", "booked", "occupancy")}
        for t in theater_occupancy(occupancy_rows(f))
        if t["seats"]
    ][:limit]
    return {"by_revenue": by_revenue, "by_occupancy": by_occupancy}


def peak_hours(f):
    """Sold bookings by hour of day and weekday (local time)."""
    rows = (
        sold(f)
        .annotate(weekday=ExtractIsoWeekDay("confirmed_at"), hour=ExtractHour("confirmed_at"))
        .values("weekday", "hour")
        .annotate(bookings=Count("id"))
        .order_by()
    )
    grid = [[0] * 24 for _ in WEEKDAYS]
    for row in rows:
        grid[row["weekday"] - 1][row["hour"]] = row["bookings"]
    hours = [sum(day[h] for day in grid) for h in range(24)]
    days = [sum(day) for day in grid]
    has_data = any(hours)
    return {
        "weekdays": WEEKDAYS,
        "grid": grid,
        "by_hour": hours,
        "by_weekday": days,
        "peak_hour": hours.index(max(hours)) if has_data else None,
        "peak_weekday": WEEKDAYS[days.index(max(days))] if has_data else None,
    }


def cancellations(f):
    """Cancellation rate of bookings sold in the range, and the refunds raised for them."""
    cancelled = Q(status__in=CANCELLED)
    row = sold(f).aggregate(
        sold=Count("id"),
        cancelled=Count("id", filter=cancelled),
        cancelled_amount=total("total_amount", cancelled),
        avg_delay=Avg(
            F("cancelled_at") - F("confirmed_at"),
            filter=cancelled & Q(cancelled_at__isnull=False),
            output_field=DurationField(),
        ),
    )
    refunds = {
        r["status"]: r
        for r in Refund.objects.filter(
            payment__booking__confirmed_at__gte=f.start,
            payment__booking__confirmed_at__lt=f.end,
            **f.show_filter("payment__booking__show__"),
        )
        .values("status")
        .annotate(count=Count("id"), amount=total("amount"))
        .order_by()
    }
    by_status = [
        {
            "status": label,
            "count": refunds.get(value, {}).get("count", 0),
            "amount": money(refunds.get(value, {}).get("amount")),
        }
        for value, label in Refund.Status.choices
    ]
    delay = row["avg_delay"]
    return {
        "sold": row["sold"],
        "cancelled": row["cancelled"],
        "rate": percent(row["cancelled"], row["sold"]),
        "cancelled_amount": money(row["cancelled_amount"]),
        "avg_hours_to_cancel": round(delay.total_seconds() / 3600, 1) if delay else None,
        "refund_count": sum(s["count"] for s in by_status),
        "refund_amount": money(sum(Decimal(str(s["amount"])) for s in by_status)),
        "refunds_by_status": by_status,
    }


def user_growth(f):
    """New registrations per period, running total of users, and active bookers.
    Registrations ignore the theater and movie filters; active bookers respect them."""
    User = get_user_model()
    before = User.objects.filter(date_joined__lt=f.start).count()
    rows = by_bucket(
        User.objects.filter(date_joined__gte=f.start, date_joined__lt=f.end)
        .annotate(bucket=Trunc("date_joined", f.granularity))
        .values("bucket")
        .annotate(users=Count("id"))
        .order_by("bucket")
    )
    series, running = [], before
    for start in bucket_starts(f):
        new = rows.get(start, {}).get("users", 0)
        running += new
        series.append({"period": start.isoformat(), "new_users": new, "total_users": running})
    active = sold(f).aggregate(n=Count("user_id", distinct=True))["n"]
    return {
        "granularity": f.granularity,
        "series": series,
        "new_users": running - before,
        "total_users": running,
        "active_bookers": active,
    }


WIDGETS = {
    "summary": summary,
    "revenue": revenue,
    "bookings": bookings,
    "occupancy": occupancy,
    "movies": top_movies,
    "theaters": top_theaters,
    "peak": peak_hours,
    "cancellations": cancellations,
    "users": user_growth,
}
