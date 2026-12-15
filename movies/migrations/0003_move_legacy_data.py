from datetime import timedelta

from django.db import migrations
from django.utils.text import slugify


def unique_slug(value, taken):
    base = slugify(value)[:240] or "movie"
    slug, n = base, 2
    while slug in taken:
        slug = f"{base}-{n}"
        n += 1
    taken.add(slug)
    return slug


def move_movies(apps):
    Movie = apps.get_model("movies", "Movie")
    MoviePoster = apps.get_model("movies", "MoviePoster")
    CastMember = apps.get_model("movies", "CastMember")
    MovieCast = apps.get_model("movies", "MovieCast")

    taken = set()
    for movie in Movie.objects.order_by("id"):
        movie.slug = unique_slug(movie.title, taken)
        movie.description = movie.description or ""
        movie.save(update_fields=["slug", "description"])
        if movie.image:
            MoviePoster.objects.create(movie=movie, image=movie.image.name, is_primary=True)
        names = [n.strip() for n in (movie.legacy_cast or "").split(",") if n.strip()]
        for order, name in enumerate(names):
            member, _ = CastMember.objects.get_or_create(name=name, role_type="actor")
            MovieCast.objects.create(movie=movie, cast_member=member, order=order)


def move_shows(apps):
    """Turn each old showtime's free-text theater name into a venue with screens.

    Old rows have no city, so they go under "Unspecified". A show is put on the first
    screen of its venue that is free at that time, so the new overlap rule holds.
    """
    Show = apps.get_model("movies", "Show")
    City = apps.get_model("movies", "City")
    Theater = apps.get_model("movies", "Theater")
    Screen = apps.get_model("movies", "Screen")

    shows = list(Show.objects.select_related("movie").order_by("start_time", "id"))
    if not shows:
        return
    city, _ = City.objects.get_or_create(name="Unspecified", defaults={"slug": "unspecified"})
    busy = {}
    for show in shows:
        show.end_time = show.start_time + timedelta(minutes=show.movie.duration_minutes)
        theater, _ = Theater.objects.get_or_create(name=show.name or "Unnamed theater", city=city)
        screens = busy.setdefault(theater.id, [])
        for screen, ranges in screens:
            if all(show.end_time <= s or show.start_time >= e for s, e in ranges):
                break
        else:
            screen = Screen.objects.create(
                theater=theater, name=f"Screen {len(screens) + 1}", rows=10, seats_per_row=12
            )
            ranges = []
            screens.append((screen, ranges))
        ranges.append((show.start_time, show.end_time))
        show.screen = screen
        show.save(update_fields=["end_time", "screen"])


def forwards(apps, schema_editor):
    move_movies(apps)
    move_shows(apps)


class Migration(migrations.Migration):
    dependencies = [
        ("movies", "0002_catalog_schema"),
    ]

    operations = [
        migrations.RunPython(forwards, migrations.RunPython.noop),
    ]
