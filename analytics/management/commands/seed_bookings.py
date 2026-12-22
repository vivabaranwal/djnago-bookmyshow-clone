"""Generate a large booking history for dashboard load testing.

Everything is created in separate, inactive "Loadtest Cinema" theaters with past shows
only and "loadtest_" users who cannot log in, so the demo data and booking pages are not
affected. Run with --reset to remove it again.
"""

import bisect
import math
import random
from contextlib import contextmanager
from datetime import datetime, time, timedelta
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.contrib.auth.hashers import make_password
from django.core.management.base import BaseCommand, CommandError
from django.db import connection, transaction
from django.utils import timezone

from bookings.models import Booking, SeatHold, ShowSeat
from bookings.services.layout import create_show_seats, ensure_screen_seats
from movies.models import City, Genre, Language, Movie, Screen, Show, Theater
from payments.models import Payment, Refund

THEATER_PREFIX = "Loadtest Cinema"
USER_PREFIX = "loadtest_"
BATCH = 5000
SLOTS = [time(9, 30), time(13, 0), time(16, 30), time(20, 0)]
MAX_MINUTES = 205  # longest movie that fits between two slots
PRICES = [Decimal(p) for p in ("180", "220", "250", "300")]
TICKETS = [1, 2, 3, 4, 5, 6]
TICKET_WEIGHTS = [10, 40, 20, 18, 7, 5]
DAYS_BEFORE_WEIGHTS = [30, 20, 15, 12, 10, 8, 5]
HOUR_WEIGHTS = [1, 0.5, 0.3, 0.2, 0.2, 0.3, 0.8, 1.5, 2.5, 3.5, 4.5, 5,
                5.5, 5, 4.5, 4.5, 5, 6, 7.5, 8.5, 8, 6, 4, 2]  # fmt: skip
TARGET_OCCUPANCY = 0.5
FILM_SLUG = "loadtest-film-"
TITLE_WORDS = [
    "Silent",
    "River",
    "Last",
    "Kingdom",
    "Shadow",
    "Monsoon",
    "Station",
    "Echo",
    "Iron",
    "Garden",
    "Midnight",
    "Empire",
    "Frontier",
    "Little",
    "Storm",
    "Signal",
    "Desert",
    "Mirror",
    "Paper",
    "Tiger",
    "Lantern",
    "Harbour",
    "Crimson",
    "Orbit",
]


@contextmanager
def keep_created_at(*models):
    """Let bulk_create store our own created_at instead of the current time."""
    fields = [m._meta.get_field("created_at") for m in models]
    for field in fields:
        field.auto_now_add = False
    try:
        yield
    finally:
        for field in fields:
            field.auto_now_add = True


class Command(BaseCommand):
    help = "Create a large booking history (default 100,000 bookings) for load testing."

    def add_arguments(self, parser):
        parser.add_argument("--count", type=int, default=100_000)
        parser.add_argument("--months", type=int, default=15)
        parser.add_argument("--seed", type=int, default=42)
        parser.add_argument("--reset", action="store_true", help="Delete earlier load data first")
        parser.add_argument(
            "--movies",
            type=int,
            default=0,
            help="Also add generated movies",
        )

    def handle(self, *args, **options):
        if options["reset"]:
            self.reset()
        self.rng = random.Random(options["seed"])
        if options["movies"]:
            self.create_films(options["movies"])
        if Theater.objects.filter(name__startswith=THEATER_PREFIX).exists():
            self.stdout.write("Load test data already exists; use --reset to rebuild it.")
            return
        if options["count"] < 1:
            return
        self.count = options["count"]
        today = timezone.localdate()
        self.first_day = today - timedelta(days=round(options["months"] * 30.4))
        self.last_day = today - timedelta(days=1)

        movies = list(
            Movie.objects.filter(duration_minutes__lte=MAX_MINUTES).exclude(
                slug__startswith=FILM_SLUG
            )
        )
        cities = list(City.objects.all())
        if not movies or not cities:
            raise CommandError(
                "Run `python manage.py seed_demo` first to create movies and cities."
            )

        started = timezone.now()
        screens = self.create_theaters(cities)
        users = self.create_users()
        shows = self.create_shows(screens, movies)
        self.create_bookings(shows, users)
        self.analyze()
        seconds = (timezone.now() - started).total_seconds()
        self.stdout.write(
            self.style.SUCCESS(
                f"Created {self.count} bookings, {len(shows)} shows and {len(users)} users "
                f"in {seconds:.0f} s."
            )
        )

    def reset(self):
        theaters = Theater.objects.filter(name__startswith=THEATER_PREFIX)
        shows = Show.objects.filter(screen__theater__in=theaters)
        bookings = Booking.objects.filter(show__in=shows)
        Refund.objects.filter(payment__booking__in=bookings).delete()
        Payment.objects.filter(booking__in=bookings).delete()
        ShowSeat.objects.filter(show__in=shows).delete()
        SeatHold.objects.filter(show__in=shows).delete()
        deleted, _ = bookings.delete()
        shows.delete()
        theaters.delete()
        get_user_model().objects.filter(username__startswith=USER_PREFIX).delete()
        Movie.objects.filter(slug__startswith=FILM_SLUG).delete()
        self.stdout.write(f"Removed earlier load test data ({deleted} rows with bookings).")

    def create_films(self, count):
        """Generated catalogue entries with genres, languages, ratings and release dates."""
        if Movie.objects.filter(slug__startswith=FILM_SLUG).exists():
            self.stdout.write("Generated movies already exist.")
            return
        rng, today = self.rng, timezone.localdate()
        genres = list(Genre.objects.values_list("pk", flat=True))
        languages = list(Language.objects.values_list("pk", flat=True))
        if not genres or not languages:
            raise CommandError("Run `python manage.py seed_demo` first to create genres.")
        films = []
        for i in range(count):
            words = " ".join(rng.sample(TITLE_WORDS, rng.randint(2, 3)))
            films.append(
                Movie(
                    title=f"{words} {i:05d}",
                    slug=f"{FILM_SLUG}{i:05d}",
                    description=f"A generated film about the {words.lower()}.",
                    duration_minutes=rng.randint(90, 180),
                    age_certification=rng.choice(Movie.Certification.values),
                    release_date=today - timedelta(days=rng.randint(-60, 1100)),
                    average_rating=Decimal(rng.randint(0, 500)) / 100,
                    rating_count=rng.randint(0, 400),
                )
            )
        Movie.objects.bulk_create(films, batch_size=BATCH)
        Movie.genres.through.objects.bulk_create(
            [Movie.genres.through(movie_id=f.pk, genre_id=g) for f in films
             for g in rng.sample(genres, rng.randint(1, 3))],
            batch_size=BATCH,
        )  # fmt: skip
        Movie.languages.through.objects.bulk_create(
            [Movie.languages.through(movie_id=f.pk, language_id=lang) for f in films
             for lang in rng.sample(languages, rng.randint(1, 2))],
            batch_size=BATCH,
        )  # fmt: skip
        self.stdout.write(f"Movies: {count}")

    def create_theaters(self, cities):
        screens = []
        for i in range(1, 9):
            theater = Theater.objects.create(
                name=f"{THEATER_PREFIX} {i}",
                city=cities[i % len(cities)],
                address="Generated for load testing",
                is_active=False,
            )
            for n in (1, 2):
                screen = Screen.objects.create(
                    theater=theater, name=f"Screen {n}", rows=10, seats_per_row=12
                )
                ensure_screen_seats(screen)
                screens.append(screen)
        return screens

    def create_users(self):
        """Users who joined over the period, more of them recently; a few joined earlier."""
        rng, span = self.rng, (self.last_day - self.first_day).days
        password = make_password(None)
        users = []
        for i in range(max(50, self.count // 20)):
            if rng.random() < 0.1:
                day = self.first_day - timedelta(days=rng.randint(1, 300))
            else:
                day = self.first_day + timedelta(days=int(span * rng.random() ** 0.7))
            joined = timezone.make_aware(
                datetime.combine(day, time(rng.randint(0, 23), rng.randint(0, 59)))
            )
            users.append(
                get_user_model()(
                    username=f"{USER_PREFIX}{i:06d}",
                    email=f"{USER_PREFIX}{i}@example.com",
                    password=password,
                    date_joined=joined,
                )
            )
        users.sort(key=lambda u: u.date_joined)
        get_user_model().objects.bulk_create(users, batch_size=BATCH)
        self.stdout.write(f"Users: {len(users)}")
        return users

    def create_shows(self, screens, movies):
        """Spread shows over the period: busier on weekends and growing over time."""
        rng = self.rng
        avg_tickets = sum(t * w for t, w in zip(TICKETS, TICKET_WEIGHTS, strict=True)) / sum(
            TICKET_WEIGHTS
        )
        capacity = screens[0].rows * screens[0].seats_per_row
        wanted = math.ceil(self.count * 0.86 * avg_tickets / (capacity * TARGET_OCCUPANCY))
        days = [
            self.first_day + timedelta(days=d)
            for d in range((self.last_day - self.first_day).days + 1)
        ]
        weights = [
            (0.35 + 0.65 * i / len(days)) * (1.35 if day.weekday() >= 5 else 1.0)
            for i, day in enumerate(days)
        ]
        scale = wanted / sum(weights)
        movie_weight = {m.pk: rng.uniform(0.5, 2.0) for m in movies}
        slots = [(screen, slot) for screen in screens for slot in SLOTS]

        shows = []
        for day, weight in zip(days, weights, strict=True):
            per_day = min(len(slots), round(weight * scale + rng.random() - 0.5))
            for screen, slot in rng.sample(slots, per_day):
                movie = rng.choices(movies, weights=[movie_weight[m.pk] for m in movies])[0]
                start = timezone.make_aware(datetime.combine(day, slot))
                shows.append(
                    Show(
                        movie=movie,
                        screen=screen,
                        start_time=start,
                        end_time=start + timedelta(minutes=movie.duration_minutes),
                        base_price=rng.choice(PRICES),
                    )
                )
        Show.objects.bulk_create(shows, batch_size=BATCH)
        for i in range(0, len(shows), 200):
            create_show_seats(shows[i : i + 200])

        seats = {}
        rows = (
            ShowSeat.objects.filter(show__in=[s.pk for s in shows])
            .order_by("show_id", "seat__row_label", "seat__number")
            .values_list("show_id", "id", "seat__price_multiplier")
        )
        for show_id, seat_id, multiplier in rows.iterator(chunk_size=20000):
            seats.setdefault(show_id, []).append((seat_id, multiplier))
        for show in shows:
            show.seat_rows = seats[show.pk]
            show.next_free = 0
            show.popularity = rng.lognormvariate(0, 0.5) * movie_weight[show.movie_id]
        self.stdout.write(f"Shows: {len(shows)}")
        return shows

    def booking_times(self, show):
        """When the user paid: mostly in the last days before the show, by hour of day."""
        rng = self.rng
        days_before = rng.choices(range(7), weights=DAYS_BEFORE_WEIGHTS)[0]
        day = timezone.localtime(show.start_time).date() - timedelta(days=days_before)
        hour = rng.choices(range(24), weights=HOUR_WEIGHTS)[0]
        paid = timezone.make_aware(datetime.combine(day, time(hour, rng.randint(0, 59))))
        if paid > show.start_time - timedelta(minutes=20):
            paid = show.start_time - timedelta(minutes=rng.randint(20, 120))
        return paid - timedelta(minutes=rng.randint(1, 9)), paid

    def pick_seats(self, show, wanted, consume):
        rows = show.seat_rows
        start = show.next_free if consume else min(show.next_free, len(rows) - wanted)
        picked = rows[start : start + wanted]
        if consume:
            show.next_free += len(picked)
        return picked

    def create_bookings(self, shows, users):
        rng = self.rng
        joined = [u.date_joined for u in users]
        picks = rng.choices(shows, weights=[s.popularity for s in shows], k=self.count)
        made = 0
        with keep_created_at(Booking, Payment, Refund):
            for offset in range(0, self.count, BATCH):
                batch = []
                for i, show in enumerate(picks[offset : offset + BATCH], start=offset):
                    batch.append(self.new_booking(i, show, shows, users, joined))
                with transaction.atomic():
                    self.save_batch(batch)
                made += len(batch)
                self.stdout.write(f"Bookings: {made}/{self.count}")

    def new_booking(self, i, show, shows, users, joined):
        rng = self.rng
        roll = rng.random()
        if roll < 0.05:
            status = Booking.Status.FAILED
        elif roll < 0.08:
            status = Booking.Status.EXPIRED
        elif roll < 0.145:
            status = Booking.Status.REFUNDED if rng.random() < 0.85 else Booking.Status.CANCELLED
        else:
            status = Booking.Status.CONFIRMED

        wanted = rng.choices(TICKETS, weights=TICKET_WEIGHTS)[0]
        consume = status == Booking.Status.CONFIRMED
        for _ in range(20):
            if not consume or len(show.seat_rows) - show.next_free >= wanted:
                break
            show = rng.choice(shows)
        else:
            consume, status = False, Booking.Status.EXPIRED
        seats = self.pick_seats(show, wanted, consume)

        created, paid = self.booking_times(show)
        position = bisect.bisect_right(joined, created)
        user = users[rng.randrange(position)] if position else users[0]
        booking = Booking(
            booking_ref=f"LT-{created:%Y%m%d}-{i:07d}",
            user=user,
            show=show,
            status=status,
            total_amount=sum(show.base_price * m for _, m in seats),
            seat_ids=[seat_id for seat_id, _ in seats],
            created_at=created,
        )
        if status not in (Booking.Status.FAILED, Booking.Status.EXPIRED):
            booking.confirmed_at = paid
        if status in (Booking.Status.CANCELLED, Booking.Status.REFUNDED):
            latest = show.start_time - timedelta(hours=2)
            window = max(10, int((latest - paid).total_seconds() // 60))
            booking.cancelled_at = paid + timedelta(minutes=rng.randint(10, window))
        return booking

    def save_batch(self, batch):
        Booking.objects.bulk_create(batch, batch_size=BATCH)
        payments, refunds, booked = [], [], []
        status_map = {
            Booking.Status.CONFIRMED: Payment.Status.SUCCESS,
            Booking.Status.CANCELLED: Payment.Status.SUCCESS,
            Booking.Status.REFUNDED: Payment.Status.REFUNDED,
            Booking.Status.FAILED: Payment.Status.FAILED,
            Booking.Status.EXPIRED: Payment.Status.CANCELLED,
        }
        for booking in batch:
            paid = booking.confirmed_at is not None
            payments.append(
                Payment(
                    booking=booking,
                    provider_order_id=f"order_lt_{booking.pk}",
                    provider_payment_id=f"pay_lt_{booking.pk}" if paid else None,
                    amount=booking.total_amount,
                    status=status_map[booking.status],
                    signature_verified=paid,
                    created_at=booking.created_at,
                )
            )
            if booking.status == Booking.Status.CONFIRMED:
                booked.extend((seat_id, booking.pk) for seat_id in booking.seat_ids)
        Payment.objects.bulk_create(payments, batch_size=BATCH)
        for payment in payments:
            booking = payment.booking
            if booking.cancelled_at:
                processed = booking.status == Booking.Status.REFUNDED
                # A provider id marks the refund as already sent, so reconcile never retries
                # these fake payments against Razorpay.
                refunds.append(
                    Refund(
                        payment=payment,
                        amount=payment.amount,
                        status=Refund.Status.PROCESSED if processed else Refund.Status.PENDING,
                        provider_refund_id=f"rfnd_lt_{payment.pk}",
                        reason="Cancelled by user",
                        created_at=booking.cancelled_at,
                        processed_at=booking.cancelled_at + timedelta(minutes=30)
                        if processed
                        else None,
                    )
                )
        Refund.objects.bulk_create(refunds, batch_size=BATCH)
        if booked:
            seat_ids, booking_ids = zip(*booked, strict=True)
            with connection.cursor() as cursor:
                cursor.execute(
                    "UPDATE bookings_showseat AS s SET status = 'BOOKED', booking_id = v.b "
                    "FROM unnest(%s::bigint[], %s::bigint[]) AS v(id, b) WHERE s.id = v.id",
                    [list(seat_ids), list(booking_ids)],
                )

    def analyze(self):
        """Refresh planner statistics and the visibility map so timings are realistic."""
        tables = ["auth_user", "movies_show", "bookings_booking", "bookings_showseat",
                  "payments_payment", "payments_refund"]  # fmt: skip
        # VACUUM cannot run inside a transaction (as in tests); ANALYZE alone can.
        statement = "ANALYZE" if connection.in_atomic_block else "VACUUM (ANALYZE)"
        with connection.cursor() as cursor:
            for table in tables:
                cursor.execute(f"{statement} {table}")
