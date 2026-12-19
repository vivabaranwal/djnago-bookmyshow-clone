from datetime import timedelta

from django.conf import settings
from django.contrib.postgres.constraints import ExclusionConstraint
from django.contrib.postgres.fields import DateTimeRangeField, RangeBoundary, RangeOperators
from django.contrib.postgres.indexes import GinIndex, OpClass
from django.contrib.postgres.search import SearchVector
from django.core.exceptions import ValidationError
from django.core.validators import FileExtensionValidator, MaxValueValidator, MinValueValidator
from django.db import models, transaction
from django.db.models import F, Func, Q
from django.db.models.functions import Upper
from django.urls import reverse
from django.utils import timezone
from django.utils.text import slugify

from .validators import (
    IMAGE_EXTENSIONS,
    validate_image_size,
    validate_youtube_url,
    youtube_video_id,
)

image_validators = [FileExtensionValidator(IMAGE_EXTENSIONS), validate_image_size]


def unique_slug(model, value, instance_pk=None):
    base = slugify(value)[:240] or "item"
    slug, n = base, 2
    while model.objects.filter(slug=slug).exclude(pk=instance_pk).exists():
        slug = f"{base}-{n}"
        n += 1
    return slug


class City(models.Model):
    name = models.CharField(max_length=100, unique=True)
    slug = models.SlugField(max_length=120, unique=True)

    class Meta:
        ordering = ["name"]
        verbose_name_plural = "cities"

    def __str__(self):
        return self.name


class Genre(models.Model):
    name = models.CharField(max_length=50, unique=True)
    slug = models.SlugField(max_length=60, unique=True)

    class Meta:
        ordering = ["name"]

    def __str__(self):
        return self.name


class Language(models.Model):
    name = models.CharField(max_length=50, unique=True)
    code = models.CharField(max_length=10, unique=True)

    class Meta:
        ordering = ["name"]

    def __str__(self):
        return self.name


class CastMember(models.Model):
    class Role(models.TextChoices):
        ACTOR = "actor", "Actor"
        DIRECTOR = "director", "Director"
        PRODUCER = "producer", "Producer"
        MUSIC = "music", "Music"
        WRITER = "writer", "Writer"

    name = models.CharField(max_length=120)
    role_type = models.CharField(max_length=10, choices=Role.choices, default=Role.ACTOR)
    photo = models.ImageField(upload_to="cast/", blank=True, validators=image_validators)
    bio = models.TextField(blank=True)

    class Meta:
        ordering = ["name"]

    def __str__(self):
        return f"{self.name} ({self.get_role_type_display()})"


# Full-text document for movie search; the GIN index below is built on this exact expression.
SEARCH_VECTOR = SearchVector("title", "description", config="english")


class Movie(models.Model):
    class Certification(models.TextChoices):
        U = "U", "U"
        UA7 = "UA7+", "UA 7+"
        UA13 = "UA13+", "UA 13+"
        UA16 = "UA16+", "UA 16+"
        A = "A", "A"

    title = models.CharField(max_length=255)
    slug = models.SlugField(max_length=255, unique=True, blank=True)
    description = models.TextField(blank=True)
    duration_minutes = models.PositiveSmallIntegerField(
        validators=[MinValueValidator(1), MaxValueValidator(600)]
    )
    age_certification = models.CharField(max_length=5, choices=Certification.choices)
    release_date = models.DateField()
    genres = models.ManyToManyField(Genre, related_name="movies")
    languages = models.ManyToManyField(Language, related_name="movies")
    cast = models.ManyToManyField(CastMember, through="MovieCast", related_name="movies")
    trailer_url = models.URLField(blank=True, validators=[validate_youtube_url])
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)
    average_rating = models.DecimalField(max_digits=3, decimal_places=2, default=0, editable=False)
    rating_count = models.PositiveIntegerField(default=0, editable=False)

    class Meta:
        ordering = ["-release_date", "title"]
        indexes = [
            models.Index(fields=["release_date"], name="movie_release_date_idx"),
            GinIndex(SEARCH_VECTOR, name="movie_search_vector_idx"),
            GinIndex(OpClass(Upper("title"), name="gin_trgm_ops"), name="movie_title_trgm_idx"),
            models.Index(
                F("average_rating").desc(),
                F("rating_count").desc(),
                F("id").desc(),
                condition=Q(is_active=True),
                name="movie_rating_sort_idx",
            ),
        ]

    def __str__(self):
        return self.title

    def save(self, *args, **kwargs):
        if not self.slug:
            self.slug = unique_slug(Movie, self.title, self.pk)
        video_id = youtube_video_id(self.trailer_url)
        # Only the extracted ID is kept, so nothing an admin pastes ends up in the iframe as-is.
        self.trailer_url = f"https://www.youtube.com/watch?v={video_id}" if video_id else ""
        super().save(*args, **kwargs)

    def get_absolute_url(self):
        return reverse("movie_detail", args=[self.slug])

    @property
    def trailer_id(self):
        return youtube_video_id(self.trailer_url)

    @property
    def duration_display(self):
        hours, minutes = divmod(self.duration_minutes, 60)
        if not hours:
            return f"{minutes}m"
        return f"{hours}h {minutes}m" if minutes else f"{hours}h"


class MovieCast(models.Model):
    movie = models.ForeignKey(Movie, on_delete=models.CASCADE, related_name="credits")
    cast_member = models.ForeignKey(CastMember, on_delete=models.CASCADE, related_name="credits")
    character_name = models.CharField(max_length=120, blank=True)
    order = models.PositiveSmallIntegerField(default=0)

    class Meta:
        ordering = ["order", "id"]
        verbose_name = "cast credit"

    def __str__(self):
        return f"{self.cast_member.name} in {self.movie.title}"


class MoviePoster(models.Model):
    movie = models.ForeignKey(Movie, on_delete=models.CASCADE, related_name="posters")
    image = models.ImageField(upload_to="posters/", validators=image_validators)
    is_primary = models.BooleanField(default=False)
    order = models.PositiveSmallIntegerField(default=0)

    class Meta:
        ordering = ["-is_primary", "order", "id"]
        constraints = [
            models.UniqueConstraint(
                fields=["movie"], condition=Q(is_primary=True), name="one_primary_poster_per_movie"
            )
        ]

    def __str__(self):
        return f"Poster for {self.movie.title}"

    def save(self, *args, **kwargs):
        with transaction.atomic():
            if self.is_primary:
                MoviePoster.objects.filter(movie_id=self.movie_id, is_primary=True).exclude(
                    pk=self.pk
                ).update(is_primary=False)
            super().save(*args, **kwargs)


class Theater(models.Model):
    name = models.CharField(max_length=150)
    city = models.ForeignKey(City, on_delete=models.PROTECT, related_name="theaters")
    address = models.TextField(blank=True)
    is_active = models.BooleanField(default=True)

    class Meta:
        ordering = ["name"]
        constraints = [
            models.UniqueConstraint(fields=["name", "city"], name="unique_theater_per_city")
        ]

    def __str__(self):
        return f"{self.name}, {self.city.name}"


class Screen(models.Model):
    theater = models.ForeignKey(Theater, on_delete=models.CASCADE, related_name="screens")
    name = models.CharField(max_length=50)
    rows = models.PositiveSmallIntegerField(
        validators=[MinValueValidator(1), MaxValueValidator(26)]
    )
    seats_per_row = models.PositiveSmallIntegerField(
        validators=[MinValueValidator(1), MaxValueValidator(50)]
    )

    class Meta:
        ordering = ["theater__name", "name"]
        constraints = [
            models.UniqueConstraint(fields=["theater", "name"], name="unique_screen_per_theater")
        ]

    def __str__(self):
        return f"{self.theater.name} - {self.name}"


class TsTzRange(Func):
    function = "TSTZRANGE"
    output_field = DateTimeRangeField()


class Show(models.Model):
    movie = models.ForeignKey(Movie, on_delete=models.CASCADE, related_name="shows")
    screen = models.ForeignKey(Screen, on_delete=models.PROTECT, related_name="shows")
    start_time = models.DateTimeField()
    end_time = models.DateTimeField(blank=True, help_text="Leave empty to use the movie duration.")
    language = models.ForeignKey(
        Language, on_delete=models.PROTECT, null=True, blank=True, related_name="shows"
    )
    base_price = models.DecimalField(
        max_digits=8, decimal_places=2, validators=[MinValueValidator(0)]
    )
    is_active = models.BooleanField(default=True)

    class Meta:
        ordering = ["start_time"]
        indexes = [
            models.Index(fields=["start_time"], name="show_start_time_idx"),
            models.Index(fields=["screen", "start_time"], name="show_screen_start_idx"),
            models.Index(
                fields=["movie", "start_time"],
                condition=Q(is_active=True),
                name="show_movie_upcoming_idx",
            ),
        ]
        constraints = [
            models.CheckConstraint(
                condition=Q(end_time__gt=F("start_time")), name="show_ends_after_start"
            ),
            # Half-open ranges, so back-to-back shows on one screen are allowed.
            ExclusionConstraint(
                name="no_overlapping_shows_per_screen",
                expressions=[
                    (TsTzRange("start_time", "end_time", RangeBoundary()), RangeOperators.OVERLAPS),
                    ("screen", RangeOperators.EQUAL),
                ],
                condition=Q(is_active=True),
            ),
        ]

    def __str__(self):
        return f"{self.movie.title} @ {self.screen} {self.start_time:%d %b %H:%M}"

    def save(self, *args, **kwargs):
        self.fill_end_time()
        super().save(*args, **kwargs)

    def fill_end_time(self):
        if self.start_time and not self.end_time and self.movie_id:
            self.end_time = self.start_time + timedelta(minutes=self.movie.duration_minutes)

    def clean(self):
        from .services import check_show_overlap

        self.fill_end_time()
        if self.start_time and self.end_time and self.end_time <= self.start_time:
            raise ValidationError({"end_time": "End time must be after the start time."})
        if self.screen_id and self.start_time and self.end_time:
            check_show_overlap(self)


class RecentlyViewed(models.Model):
    """Movies a logged-in user opened, newest first; trimmed to the last 30 per user."""

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="recently_viewed"
    )
    movie = models.ForeignKey(Movie, on_delete=models.CASCADE, related_name="viewed_by")
    viewed_at = models.DateTimeField(default=timezone.now)

    class Meta:
        ordering = ["-viewed_at"]
        constraints = [
            models.UniqueConstraint(fields=["user", "movie"], name="one_view_row_per_user_movie")
        ]
        indexes = [models.Index(fields=["user", "-viewed_at"], name="viewed_user_recent_idx")]

    def __str__(self):
        return f"{self.user} viewed {self.movie}"
