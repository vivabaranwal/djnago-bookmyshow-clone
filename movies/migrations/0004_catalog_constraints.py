import django.contrib.postgres.constraints
import django.contrib.postgres.fields.ranges
import django.db.models.deletion
from django.contrib.postgres.operations import BtreeGistExtension
from django.db import migrations, models

import movies.models


class Migration(migrations.Migration):
    """Stage 3: drop the legacy columns and add constraints now that the data is in place."""

    dependencies = [
        ("movies", "0003_move_legacy_data"),
    ]

    operations = [
        BtreeGistExtension(),
        migrations.RemoveField(model_name="movie", name="image"),
        migrations.RemoveField(model_name="movie", name="rating"),
        migrations.RemoveField(model_name="movie", name="legacy_cast"),
        migrations.RemoveField(model_name="show", name="name"),
        migrations.AlterField(
            model_name="movie",
            name="slug",
            field=models.SlugField(blank=True, max_length=255, unique=True),
        ),
        migrations.AlterField(
            model_name="movie",
            name="description",
            field=models.TextField(blank=True),
        ),
        migrations.AlterField(
            model_name="show",
            name="screen",
            field=models.ForeignKey(
                on_delete=django.db.models.deletion.PROTECT,
                related_name="shows",
                to="movies.screen",
            ),
        ),
        migrations.AlterField(
            model_name="show",
            name="end_time",
            field=models.DateTimeField(
                blank=True, help_text="Leave empty to use the movie duration."
            ),
        ),
        migrations.AlterModelOptions(
            name="movie", options={"ordering": ["-release_date", "title"]}
        ),
        migrations.AlterModelOptions(name="show", options={"ordering": ["start_time"]}),
        migrations.AddIndex(
            model_name="movie",
            index=models.Index(fields=["release_date"], name="movie_release_date_idx"),
        ),
        migrations.AddIndex(
            model_name="show",
            index=models.Index(fields=["start_time"], name="show_start_time_idx"),
        ),
        migrations.AddIndex(
            model_name="show",
            index=models.Index(fields=["screen", "start_time"], name="show_screen_start_idx"),
        ),
        migrations.AddConstraint(
            model_name="movieposter",
            constraint=models.UniqueConstraint(
                condition=models.Q(("is_primary", True)),
                fields=("movie",),
                name="one_primary_poster_per_movie",
            ),
        ),
        migrations.AddConstraint(
            model_name="theater",
            constraint=models.UniqueConstraint(
                fields=("name", "city"), name="unique_theater_per_city"
            ),
        ),
        migrations.AddConstraint(
            model_name="screen",
            constraint=models.UniqueConstraint(
                fields=("theater", "name"), name="unique_screen_per_theater"
            ),
        ),
        migrations.AddConstraint(
            model_name="show",
            constraint=models.CheckConstraint(
                condition=models.Q(("end_time__gt", models.F("start_time"))),
                name="show_ends_after_start",
            ),
        ),
        migrations.AddConstraint(
            model_name="show",
            constraint=django.contrib.postgres.constraints.ExclusionConstraint(
                condition=models.Q(("is_active", True)),
                expressions=[
                    (
                        movies.models.TsTzRange(
                            "start_time",
                            "end_time",
                            django.contrib.postgres.fields.ranges.RangeBoundary(),
                        ),
                        "&&",
                    ),
                    ("screen", "="),
                ],
                name="no_overlapping_shows_per_screen",
            ),
        ),
    ]
