import datetime

import django.core.validators
import django.db.models.deletion
import django.utils.timezone
from django.db import migrations, models

import movies.validators

image_validators = [
    django.core.validators.FileExtensionValidator(["jpg", "jpeg", "png", "webp"]),
    movies.validators.validate_image_size,
]


class Migration(migrations.Migration):
    """Stage 1: the old Theater model was really a showtime, so it becomes Show.

    New tables and nullable columns are added here; data is moved in 0003 and the
    columns are tightened in 0004.
    """

    dependencies = [
        ("movies", "0001_initial"),
    ]

    operations = [
        migrations.RenameModel("Theater", "Show"),
        migrations.RenameField("show", "time", "start_time"),
        migrations.AlterField(
            model_name="show",
            name="movie",
            field=models.ForeignKey(
                on_delete=django.db.models.deletion.CASCADE,
                related_name="shows",
                to="movies.movie",
            ),
        ),
        migrations.RenameModel("Booking", "SeatBooking"),
        migrations.RenameField("seat", "theater", "show"),
        migrations.AlterField(
            model_name="seat",
            name="show",
            field=models.ForeignKey(
                on_delete=django.db.models.deletion.CASCADE,
                related_name="seats",
                to="movies.show",
            ),
        ),
        migrations.RenameField("seatbooking", "theater", "show"),
        migrations.RenameField("movie", "name", "title"),
        migrations.RenameField("movie", "cast", "legacy_cast"),
        migrations.CreateModel(
            name="City",
            fields=[
                (
                    "id",
                    models.BigAutoField(
                        auto_created=True, primary_key=True, serialize=False, verbose_name="ID"
                    ),
                ),
                ("name", models.CharField(max_length=100, unique=True)),
                ("slug", models.SlugField(max_length=120, unique=True)),
            ],
            options={"ordering": ["name"], "verbose_name_plural": "cities"},
        ),
        migrations.CreateModel(
            name="Genre",
            fields=[
                (
                    "id",
                    models.BigAutoField(
                        auto_created=True, primary_key=True, serialize=False, verbose_name="ID"
                    ),
                ),
                ("name", models.CharField(max_length=50, unique=True)),
                ("slug", models.SlugField(max_length=60, unique=True)),
            ],
            options={"ordering": ["name"]},
        ),
        migrations.CreateModel(
            name="Language",
            fields=[
                (
                    "id",
                    models.BigAutoField(
                        auto_created=True, primary_key=True, serialize=False, verbose_name="ID"
                    ),
                ),
                ("name", models.CharField(max_length=50, unique=True)),
                ("code", models.CharField(max_length=10, unique=True)),
            ],
            options={"ordering": ["name"]},
        ),
        migrations.CreateModel(
            name="CastMember",
            fields=[
                (
                    "id",
                    models.BigAutoField(
                        auto_created=True, primary_key=True, serialize=False, verbose_name="ID"
                    ),
                ),
                ("name", models.CharField(max_length=120)),
                (
                    "role_type",
                    models.CharField(
                        choices=[
                            ("actor", "Actor"),
                            ("director", "Director"),
                            ("producer", "Producer"),
                            ("music", "Music"),
                            ("writer", "Writer"),
                        ],
                        default="actor",
                        max_length=10,
                    ),
                ),
                (
                    "photo",
                    models.ImageField(blank=True, upload_to="cast/", validators=image_validators),
                ),
                ("bio", models.TextField(blank=True)),
            ],
            options={"ordering": ["name"]},
        ),
        migrations.CreateModel(
            name="Theater",
            fields=[
                (
                    "id",
                    models.BigAutoField(
                        auto_created=True, primary_key=True, serialize=False, verbose_name="ID"
                    ),
                ),
                ("name", models.CharField(max_length=150)),
                ("address", models.TextField(blank=True)),
                ("is_active", models.BooleanField(default=True)),
                (
                    "city",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="theaters",
                        to="movies.city",
                    ),
                ),
            ],
            options={"ordering": ["name"]},
        ),
        migrations.CreateModel(
            name="Screen",
            fields=[
                (
                    "id",
                    models.BigAutoField(
                        auto_created=True, primary_key=True, serialize=False, verbose_name="ID"
                    ),
                ),
                ("name", models.CharField(max_length=50)),
                (
                    "rows",
                    models.PositiveSmallIntegerField(
                        validators=[
                            django.core.validators.MinValueValidator(1),
                            django.core.validators.MaxValueValidator(26),
                        ]
                    ),
                ),
                (
                    "seats_per_row",
                    models.PositiveSmallIntegerField(
                        validators=[
                            django.core.validators.MinValueValidator(1),
                            django.core.validators.MaxValueValidator(50),
                        ]
                    ),
                ),
                (
                    "theater",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.CASCADE,
                        related_name="screens",
                        to="movies.theater",
                    ),
                ),
            ],
            options={"ordering": ["theater__name", "name"]},
        ),
        migrations.AddField(
            model_name="movie",
            name="slug",
            field=models.SlugField(max_length=255, null=True),
        ),
        migrations.AddField(
            model_name="movie",
            name="duration_minutes",
            field=models.PositiveSmallIntegerField(
                default=120,
                validators=[
                    django.core.validators.MinValueValidator(1),
                    django.core.validators.MaxValueValidator(600),
                ],
            ),
            preserve_default=False,
        ),
        migrations.AddField(
            model_name="movie",
            name="age_certification",
            field=models.CharField(
                choices=[
                    ("U", "U"),
                    ("UA7+", "UA 7+"),
                    ("UA13+", "UA 13+"),
                    ("UA16+", "UA 16+"),
                    ("A", "A"),
                ],
                default="UA13+",
                max_length=5,
            ),
            preserve_default=False,
        ),
        migrations.AddField(
            model_name="movie",
            name="release_date",
            field=models.DateField(default=datetime.date.today),
            preserve_default=False,
        ),
        migrations.AddField(
            model_name="movie",
            name="genres",
            field=models.ManyToManyField(related_name="movies", to="movies.genre"),
        ),
        migrations.AddField(
            model_name="movie",
            name="languages",
            field=models.ManyToManyField(related_name="movies", to="movies.language"),
        ),
        migrations.AddField(
            model_name="movie",
            name="trailer_url",
            field=models.URLField(blank=True, validators=[movies.validators.validate_youtube_url]),
        ),
        migrations.AddField(
            model_name="movie",
            name="is_active",
            field=models.BooleanField(default=True),
        ),
        migrations.AddField(
            model_name="movie",
            name="created_at",
            field=models.DateTimeField(auto_now_add=True, default=django.utils.timezone.now),
            preserve_default=False,
        ),
        migrations.AddField(
            model_name="movie",
            name="average_rating",
            field=models.DecimalField(decimal_places=2, default=0, editable=False, max_digits=3),
        ),
        migrations.AddField(
            model_name="movie",
            name="rating_count",
            field=models.PositiveIntegerField(default=0, editable=False),
        ),
        migrations.CreateModel(
            name="MovieCast",
            fields=[
                (
                    "id",
                    models.BigAutoField(
                        auto_created=True, primary_key=True, serialize=False, verbose_name="ID"
                    ),
                ),
                ("character_name", models.CharField(blank=True, max_length=120)),
                ("order", models.PositiveSmallIntegerField(default=0)),
                (
                    "cast_member",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.CASCADE,
                        related_name="credits",
                        to="movies.castmember",
                    ),
                ),
                (
                    "movie",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.CASCADE,
                        related_name="credits",
                        to="movies.movie",
                    ),
                ),
            ],
            options={"ordering": ["order", "id"], "verbose_name": "cast credit"},
        ),
        migrations.AddField(
            model_name="movie",
            name="cast",
            field=models.ManyToManyField(
                related_name="movies", through="movies.MovieCast", to="movies.castmember"
            ),
        ),
        migrations.CreateModel(
            name="MoviePoster",
            fields=[
                (
                    "id",
                    models.BigAutoField(
                        auto_created=True, primary_key=True, serialize=False, verbose_name="ID"
                    ),
                ),
                ("image", models.ImageField(upload_to="posters/", validators=image_validators)),
                ("is_primary", models.BooleanField(default=False)),
                ("order", models.PositiveSmallIntegerField(default=0)),
                (
                    "movie",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.CASCADE,
                        related_name="posters",
                        to="movies.movie",
                    ),
                ),
            ],
            options={"ordering": ["-is_primary", "order", "id"]},
        ),
        migrations.AddField(
            model_name="show",
            name="screen",
            field=models.ForeignKey(
                null=True,
                on_delete=django.db.models.deletion.PROTECT,
                related_name="shows",
                to="movies.screen",
            ),
        ),
        migrations.AddField(
            model_name="show",
            name="end_time",
            field=models.DateTimeField(null=True),
        ),
        migrations.AddField(
            model_name="show",
            name="language",
            field=models.ForeignKey(
                blank=True,
                null=True,
                on_delete=django.db.models.deletion.PROTECT,
                related_name="shows",
                to="movies.language",
            ),
        ),
        migrations.AddField(
            model_name="show",
            name="base_price",
            field=models.DecimalField(
                decimal_places=2,
                default=0,
                max_digits=8,
                validators=[django.core.validators.MinValueValidator(0)],
            ),
            preserve_default=False,
        ),
        migrations.AddField(
            model_name="show",
            name="is_active",
            field=models.BooleanField(default=True),
        ),
    ]
