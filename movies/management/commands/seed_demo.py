"""Create demo data: cities, theaters, screens, movies, shows, users, bookings and reviews.

Safe to run more than once: existing rows are reused and nothing is duplicated.
Release dates are set relative to today so the demo always has current and upcoming films.
"""

import io
import random
import secrets
from datetime import datetime, time, timedelta
from decimal import Decimal

import environ
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.core.files.base import ContentFile
from django.core.management.base import BaseCommand
from django.db import transaction
from django.utils import timezone
from django.utils.text import slugify
from PIL import Image, ImageDraw, ImageFont

from analytics.models import GROUP_NAME as ANALYTICS_GROUP
from bookings.models import Booking, ShowSeat
from bookings.services.layout import create_show_seats
from movies.models import (
    CastMember,
    City,
    Genre,
    Language,
    Movie,
    MovieCast,
    MoviePoster,
    Screen,
    Show,
    Theater,
)
from payments.models import Payment
from reviews.models import Review

User = get_user_model()

LANGUAGES = {
    "English": "en",
    "Hindi": "hi",
    "Telugu": "te",
    "Tamil": "ta",
    "Kannada": "kn",
    "Korean": "ko",
}

THEATERS = {
    "Mumbai": [
        ("Marine Drive Cinemas", "14 Netaji Subhash Road, Churchgate", 3),
        ("Andheri Screens", "Link Road, Andheri West", 2),
    ],
    "Delhi": [
        ("Connaught Talkies", "Block E, Connaught Place", 2),
        ("Saket Cineplex", "Press Enclave Road, Saket", 3),
    ],
    "Bengaluru": [
        ("Indiranagar Picture House", "100 Feet Road, Indiranagar", 2),
        ("Koramangala Cinemas", "80 Feet Road, Koramangala 4th Block", 3),
    ],
    "Hyderabad": [
        ("Banjara Hills Cinemas", "Road No. 1, Banjara Hills", 2),
        ("Hitech City Multiplex", "Madhapur Main Road, Hitech City", 3),
    ],
}

# title, release offset (days from today), minutes, certificate, genres, languages, trailer id,
# description, credits as (name, role, character)
MOVIES = [
    (
        "Dune: Part Two",
        -4,
        166,
        "UA13+",
        ["Sci-Fi", "Adventure", "Action"],
        ["English"],
        "Way9Dexny3w",
        "Paul Atreides joins the Fremen and seeks revenge against those who destroyed his family.",
        [
            ("Denis Villeneuve", "director", ""),
            ("Timothee Chalamet", "actor", "Paul Atreides"),
            ("Zendaya", "actor", "Chani"),
            ("Rebecca Ferguson", "actor", "Lady Jessica"),
        ],
    ),
    (
        "Kantara",
        -9,
        150,
        "UA13+",
        ["Action", "Drama", "Thriller"],
        ["Kannada", "Hindi"],
        "8mrVmf239GU",
        "A village bound to a forest deity clashes with a forest officer over its land.",
        [
            ("Rishab Shetty", "director", ""),
            ("Rishab Shetty", "actor", "Shiva"),
            ("Sapthami Gowda", "actor", "Leela"),
            ("Kishore", "actor", "Murali"),
        ],
    ),
    (
        "Inside Out 2",
        -14,
        96,
        "U",
        ["Animation", "Comedy", "Family"],
        ["English", "Hindi"],
        "LEjhY15eCx0",
        "Riley becomes a teenager and new emotions, led by Anxiety, move into headquarters.",
        [
            ("Kelsey Mann", "director", ""),
            ("Amy Poehler", "actor", "Joy (voice)"),
            ("Maya Hawke", "actor", "Anxiety (voice)"),
            ("Kensington Tallman", "actor", "Riley (voice)"),
        ],
    ),
    (
        "Jawan",
        -20,
        169,
        "UA16+",
        ["Action", "Thriller"],
        ["Hindi", "Tamil"],
        "COv52Qyctws",
        "A man leads a team of women on a mission to expose corruption, with a past he must face.",
        [
            ("Atlee", "director", ""),
            ("Shah Rukh Khan", "actor", "Azad / Vikram Rathore"),
            ("Nayanthara", "actor", "Narmada Rai"),
            ("Vijay Sethupathi", "actor", "Kaalie Gaikwad"),
        ],
    ),
    (
        "Oppenheimer",
        -27,
        180,
        "UA16+",
        ["Drama", "Biography", "History"],
        ["English", "Hindi"],
        "uYPbbksJxIg",
        "The physicist J. Robert Oppenheimer leads the race to build the first atomic bomb.",
        [
            ("Christopher Nolan", "director", ""),
            ("Cillian Murphy", "actor", "J. Robert Oppenheimer"),
            ("Emily Blunt", "actor", "Kitty Oppenheimer"),
            ("Robert Downey Jr.", "actor", "Lewis Strauss"),
        ],
    ),
    (
        "RRR",
        -45,
        187,
        "UA13+",
        ["Action", "Drama", "Period"],
        ["Telugu", "Hindi"],
        "f_vbAtFSEc0",
        "Two revolutionaries in 1920s India become friends while fighting on opposite sides.",
        [
            ("S. S. Rajamouli", "director", ""),
            ("N. T. Rama Rao Jr.", "actor", "Komaram Bheem"),
            ("Ram Charan", "actor", "Alluri Sitarama Raju"),
            ("Alia Bhatt", "actor", "Sita"),
        ],
    ),
    (
        "Pathaan",
        -60,
        146,
        "UA13+",
        ["Action", "Thriller"],
        ["Hindi"],
        "vqu4z34wENw",
        "An exiled agent returns to stop a rogue group planning an attack on India.",
        [
            ("Siddharth Anand", "director", ""),
            ("Shah Rukh Khan", "actor", "Pathaan"),
            ("Deepika Padukone", "actor", "Rubina Mohsin"),
            ("John Abraham", "actor", "Jim"),
        ],
    ),
    (
        "Top Gun: Maverick",
        -75,
        131,
        "UA13+",
        ["Action", "Drama"],
        ["English"],
        "giXco2jaZ_4",
        "Maverick returns to train a group of young pilots for a dangerous mission.",
        [
            ("Joseph Kosinski", "director", ""),
            ("Tom Cruise", "actor", "Pete 'Maverick' Mitchell"),
            ("Miles Teller", "actor", "Bradley 'Rooster' Bradshaw"),
            ("Jennifer Connelly", "actor", "Penny Benjamin"),
        ],
    ),
    (
        "K.G.F: Chapter 2",
        -90,
        168,
        "UA16+",
        ["Action", "Crime", "Drama"],
        ["Kannada", "Hindi"],
        "JKa05nyUmuQ",
        "Rocky rules the gold fields of Kolar while enemies and the government close in.",
        [
            ("Prashanth Neel", "director", ""),
            ("Yash", "actor", "Rocky"),
            ("Sanjay Dutt", "actor", "Adheera"),
            ("Raveena Tandon", "actor", "Ramika Sen"),
        ],
    ),
    (
        "Avatar: The Way of Water",
        -110,
        192,
        "UA13+",
        ["Sci-Fi", "Adventure", "Action"],
        ["English", "Hindi"],
        "d9MyW72ELq0",
        "Jake Sully and his family take refuge with an ocean clan on Pandora.",
        [
            ("James Cameron", "director", ""),
            ("Sam Worthington", "actor", "Jake Sully"),
            ("Zoe Saldana", "actor", "Neytiri"),
            ("Sigourney Weaver", "actor", "Kiri"),
        ],
    ),
    (
        "Interstellar",
        -130,
        169,
        "UA13+",
        ["Sci-Fi", "Drama", "Adventure"],
        ["English"],
        "zSWdZVtXT7E",
        "A former pilot travels through a wormhole to find a new home for humanity.",
        [
            ("Christopher Nolan", "director", ""),
            ("Matthew McConaughey", "actor", "Cooper"),
            ("Anne Hathaway", "actor", "Brand"),
            ("Jessica Chastain", "actor", "Murph"),
        ],
    ),
    (
        "Inception",
        -150,
        148,
        "UA13+",
        ["Sci-Fi", "Action", "Thriller"],
        ["English"],
        "YoHD9XEInc0",
        "A thief who steals secrets from dreams is asked to plant an idea instead.",
        [
            ("Christopher Nolan", "director", ""),
            ("Leonardo DiCaprio", "actor", "Cobb"),
            ("Joseph Gordon-Levitt", "actor", "Arthur"),
            ("Elliot Page", "actor", "Ariadne"),
        ],
    ),
    (
        "Dangal",
        -170,
        161,
        "U",
        ["Drama", "Sports", "Biography"],
        ["Hindi"],
        "x_7YlGv9u1g",
        "A former wrestler trains his daughters to compete at the highest level.",
        [
            ("Nitesh Tiwari", "director", ""),
            ("Aamir Khan", "actor", "Mahavir Singh Phogat"),
            ("Fatima Sana Shaikh", "actor", "Geeta Phogat"),
            ("Sanya Malhotra", "actor", "Babita Kumari"),
        ],
    ),
    (
        "Baahubali 2: The Conclusion",
        -190,
        167,
        "UA13+",
        ["Action", "Fantasy", "Drama"],
        ["Telugu", "Hindi"],
        "G62HrubdD6o",
        "Shivudu learns the story of his father and the betrayal that cost him the throne.",
        [
            ("S. S. Rajamouli", "director", ""),
            ("Prabhas", "actor", "Amarendra Baahubali"),
            ("Rana Daggubati", "actor", "Bhallaladeva"),
            ("Anushka Shetty", "actor", "Devasena"),
        ],
    ),
    (
        "Joker",
        -210,
        122,
        "A",
        ["Crime", "Drama", "Thriller"],
        ["English"],
        "zAGVQLHvwOY",
        "A struggling comedian in Gotham City slowly turns to violence.",
        [
            ("Todd Phillips", "director", ""),
            ("Joaquin Phoenix", "actor", "Arthur Fleck"),
            ("Robert De Niro", "actor", "Murray Franklin"),
            ("Zazie Beetz", "actor", "Sophie Dumond"),
        ],
    ),
    (
        "Parasite",
        -230,
        132,
        "A",
        ["Thriller", "Drama", "Comedy"],
        ["Korean"],
        "5xH0HfJHsaY",
        "A poor family slowly works its way into the household of a rich one.",
        [
            ("Bong Joon Ho", "director", ""),
            ("Song Kang-ho", "actor", "Kim Ki-taek"),
            ("Choi Woo-shik", "actor", "Kim Ki-woo"),
            ("Park So-dam", "actor", "Kim Ki-jung"),
        ],
    ),
    (
        "The Dark Knight",
        5,
        152,
        "UA13+",
        ["Action", "Crime", "Drama"],
        ["English", "Hindi"],
        "EXeTwQWrcwY",
        "Batman faces the Joker, who wants to push Gotham City into chaos. Re-release.",
        [
            ("Christopher Nolan", "director", ""),
            ("Christian Bale", "actor", "Bruce Wayne"),
            ("Heath Ledger", "actor", "Joker"),
            ("Aaron Eckhart", "actor", "Harvey Dent"),
        ],
    ),
    (
        "Avengers: Endgame",
        10,
        181,
        "UA13+",
        ["Action", "Sci-Fi", "Adventure"],
        ["English", "Hindi"],
        "TcMBFSGVi1c",
        "The remaining Avengers try to undo the damage caused by Thanos. Re-release.",
        [
            ("Anthony Russo", "director", ""),
            ("Joe Russo", "director", ""),
            ("Robert Downey Jr.", "actor", "Tony Stark"),
            ("Chris Evans", "actor", "Steve Rogers"),
        ],
    ),
]

SAMPLE_REVIEWS = [
    (5, "Worth every rupee", "Great story and the big screen experience made it even better."),
    (
        4,
        "Really enjoyed it",
        "Strong performances. The second half drags a little but still very good.",
    ),
    (3, "Decent watch", "Good visuals, but the story was predictable in places."),
    (5, "Must watch", "Watched it with family and everyone loved it. The music is fantastic."),
    (2, "Not for me", "Too long and the pacing did not work for me, though the acting was fine."),
]

PAST_DAYS = 7
FUTURE_DAYS = 14


def poster_image(title, variant):
    """A simple generated poster so the demo does not depend on copyrighted artwork."""
    rng = random.Random(f"{title}-{variant}")
    top = tuple(rng.randint(20, 120) for _ in range(3))
    bottom = tuple(rng.randint(120, 230) for _ in range(3))
    width, height = 400, 600
    image = Image.new("RGB", (width, height))
    draw = ImageDraw.Draw(image)
    for y in range(height):
        mix = y / height
        draw.line(
            [(0, y), (width, y)],
            fill=tuple(int(t + (b - t) * mix) for t, b in zip(top, bottom, strict=True)),
        )
    font = ImageFont.load_default(size=34)
    words, lines, line = title.split(), [], ""
    for word in words:
        trial = f"{line} {word}".strip()
        if draw.textlength(trial, font=font) > width - 60 and line:
            lines.append(line)
            line = word
        else:
            line = trial
    lines.append(line)
    y = height // 2 - len(lines) * 22
    for text in lines:
        draw.text(
            ((width - draw.textlength(text, font=font)) / 2, y), text, font=font, fill="white"
        )
        y += 44
    draw.text((20, height - 40), "BookMySeat", font=ImageFont.load_default(size=18), fill="white")
    buffer = io.BytesIO()
    image.save(buffer, format="JPEG", quality=85)
    return ContentFile(buffer.getvalue())


class Command(BaseCommand):
    help = "Create demo cities, theaters, movies, shows, users, bookings and reviews."

    def handle(self, *args, **options):
        self.rng = random.Random(42)
        self.credentials = []
        with transaction.atomic():
            self.seed_catalog()
            screens = self.seed_venues()
            self.seed_shows(screens)
            self.seed_users_and_activity()
        self.stdout.write(self.style.SUCCESS("Demo data ready."))
        for line in self.credentials:
            self.stdout.write(line)

    def seed_catalog(self):
        self.languages = {
            name: Language.objects.get_or_create(name=name, defaults={"code": code})[0]
            for name, code in LANGUAGES.items()
        }
        self.movies = []
        today = timezone.localdate()
        for (
            title,
            offset,
            minutes,
            cert,
            genres,
            languages,
            trailer,
            description,
            credits,
        ) in MOVIES:
            movie, created = Movie.objects.get_or_create(
                slug=slugify(title),
                defaults={
                    "title": title,
                    "description": description,
                    "duration_minutes": minutes,
                    "age_certification": cert,
                    "release_date": today + timedelta(days=offset),
                    "trailer_url": f"https://www.youtube.com/watch?v={trailer}",
                },
            )
            self.movies.append(movie)
            if not created:
                continue
            movie.genres.set(
                Genre.objects.get_or_create(name=g, defaults={"slug": slugify(g)})[0]
                for g in genres
            )
            movie.languages.set(self.languages[name] for name in languages)
            for order, (name, role, character) in enumerate(credits):
                member, _ = CastMember.objects.get_or_create(name=name, role_type=role)
                MovieCast.objects.create(
                    movie=movie, cast_member=member, character_name=character, order=order
                )
            for variant in (1, 2):
                poster = MoviePoster(movie=movie, is_primary=variant == 1, order=variant)
                poster.image.save(
                    f"{movie.slug}-{variant}.jpg", poster_image(title, variant), save=False
                )
                poster.save()
        self.movie_languages = {
            movie.id: list(movie.languages.all())
            for movie in Movie.objects.filter(pk__in=[m.pk for m in self.movies]).prefetch_related(
                "languages"
            )
        }
        self.stdout.write(f"Movies: {len(self.movies)}")

    def seed_venues(self):
        screens = []
        for city_name, theaters in THEATERS.items():
            city, _ = City.objects.get_or_create(
                name=city_name, defaults={"slug": slugify(city_name)}
            )
            for name, address, screen_count in theaters:
                theater, _ = Theater.objects.get_or_create(
                    name=name, city=city, defaults={"address": address}
                )
                for number in range(1, screen_count + 1):
                    screen, _ = Screen.objects.get_or_create(
                        theater=theater,
                        name=f"Screen {number}",
                        defaults={"rows": 10, "seats_per_row": 12},
                    )
                    screens.append(screen)
        self.stdout.write(f"Screens: {len(screens)}")
        return screens

    def seed_shows(self, screens):
        today = timezone.localdate()
        filled = set(
            Show.objects.filter(
                start_time__date__gte=today - timedelta(days=PAST_DAYS),
                start_time__date__lt=today + timedelta(days=FUTURE_DAYS),
            ).values_list("screen_id", "start_time__date")
        )
        new_shows = []
        for screen_index, screen in enumerate(screens):
            for day_offset in range(-PAST_DAYS, FUTURE_DAYS):
                day = today + timedelta(days=day_offset)
                if (screen.id, day) in filled:
                    continue
                playing = [m for m in self.movies if m.release_date <= day]
                new_shows.extend(self.day_schedule(screen, screen_index, day, playing))
        Show.objects.bulk_create(new_shows, batch_size=1000)
        create_show_seats(new_shows)
        self.stdout.write(f"Shows created: {len(new_shows)}")

    def day_schedule(self, screen, screen_index, day, playing):
        """Back-to-back shows from 9:30 with a 20 minute gap, so a screen never overlaps itself."""
        shows = []
        start = timezone.make_aware(datetime.combine(day, time(9, 30)))
        last_start = timezone.make_aware(datetime.combine(day, time(22, 30)))
        slot = 0
        while start <= last_start and playing:
            movie = playing[(screen_index * 3 + day.toordinal() + slot) % len(playing)]
            languages = self.movie_languages[movie.id]
            end = start + timedelta(minutes=movie.duration_minutes)
            price = Decimal(150 + 50 * (screen_index % 3) + (50 if start.hour >= 17 else 0))
            shows.append(
                Show(
                    movie=movie,
                    screen=screen,
                    start_time=start,
                    end_time=end,
                    language=languages[slot % len(languages)],
                    base_price=price,
                )
            )
            gap_end = end + timedelta(minutes=20)
            start = gap_end + timedelta(minutes=(15 - gap_end.minute % 15) % 15)
            start = start.replace(second=0, microsecond=0)
            slot += 1
        return shows

    def demo_user(self, username, *, password=None, staff=False):
        user = User.objects.filter(username=username).first()
        if user:
            return user
        # A password from the environment is never echoed, so it stays out of hosting logs.
        shown = "password from environment" if password else None
        password = password or secrets.token_urlsafe(9)
        user = User(
            username=username, email=f"{username}@example.com", is_staff=staff, is_superuser=staff
        )
        user.set_password(password)
        user.save()
        kind = "admin" if staff else "user"
        self.credentials.append(f"Created {kind} {username} / {shown or password}")
        return user

    def seed_users_and_activity(self):
        env = environ.Env()
        admin = self.demo_user(
            env("DEMO_ADMIN_USERNAME", default="demo_admin"),
            password=env("DEMO_ADMIN_PASSWORD", default=None),
            staff=True,
        )
        Group.objects.get(name=ANALYTICS_GROUP).user_set.add(admin)
        demo = self.demo_user("demo_user", password=env("DEMO_USER_PASSWORD", default=None))
        viewers = [self.demo_user(f"viewer{i}") for i in range(1, 7)]

        now = timezone.now()
        ended = list(
            Show.objects.filter(end_time__lt=now, start_time__gte=now - timedelta(days=PAST_DAYS))
            .select_related("movie")
            .order_by("start_time")
        )
        if not ended or Booking.objects.filter(user__in=[demo, *viewers]).exists():
            return

        for user in [demo, *viewers]:
            for show in self.rng.sample(ended, k=min(4, len(ended))):
                seats = list(
                    ShowSeat.objects.filter(show=show, status=ShowSeat.Status.AVAILABLE)
                    .select_related("seat")
                    .order_by("seat__row_label", "seat__number")[40:42]
                )
                booking = Booking.objects.create(
                    user=user,
                    show=show,
                    status=Booking.Status.CONFIRMED,
                    total_amount=sum(show.base_price * s.seat.price_multiplier for s in seats),
                    seat_ids=[s.pk for s in seats],
                    confirmed_at=show.start_time - timedelta(hours=self.rng.randint(2, 48)),
                )
                # Demo records only: these ids never existed at Razorpay.
                Payment.objects.create(
                    booking=booking,
                    provider_order_id=f"order_demo_{booking.pk}",
                    provider_payment_id=f"pay_demo_{booking.pk}",
                    amount=booking.total_amount,
                    status=Payment.Status.SUCCESS,
                    signature_verified=True,
                )
                ShowSeat.objects.filter(pk__in=[s.pk for s in seats]).update(
                    status=ShowSeat.Status.BOOKED, booking=booking
                )

        # Viewers review what they watched; demo_user is left free to write the first review.
        for viewer in viewers:
            for booking in viewer.bookings.select_related("show__movie"):
                if self.rng.random() < 0.7:
                    rating, title, body = self.rng.choice(SAMPLE_REVIEWS)
                    Review.objects.get_or_create(
                        user=viewer,
                        movie=booking.show.movie,
                        defaults={
                            "booking": booking,
                            "rating": rating,
                            "title": title,
                            "body": body,
                            "is_verified": True,
                        },
                    )
        self.stdout.write(f"Bookings: {Booking.objects.count()}, reviews: {Review.objects.count()}")
