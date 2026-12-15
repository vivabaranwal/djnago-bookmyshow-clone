import io
import shutil
import tempfile
from datetime import timedelta

from django.core.exceptions import ValidationError
from django.core.files.uploadedfile import SimpleUploadedFile
from django.db import IntegrityError, transaction
from django.forms import inlineformset_factory
from django.test import TestCase, override_settings
from django.utils import timezone
from PIL import Image

from movies.admin import PosterFormSet
from movies.models import Movie, MoviePoster, Show
from movies.services import create_show

from .factories import make_movie, make_screen, make_show

MEDIA = tempfile.mkdtemp()


def jpeg(name="poster.jpg"):
    buffer = io.BytesIO()
    Image.new("RGB", (10, 15), "red").save(buffer, format="JPEG")
    return SimpleUploadedFile(name, buffer.getvalue(), content_type="image/jpeg")


@override_settings(MEDIA_ROOT=MEDIA)
class PosterTests(TestCase):
    @classmethod
    def tearDownClass(cls):
        super().tearDownClass()
        shutil.rmtree(MEDIA, ignore_errors=True)

    def test_movie_can_have_multiple_posters(self):
        movie = make_movie()
        for i in range(3):
            MoviePoster.objects.create(movie=movie, image=jpeg(), is_primary=i == 0, order=i)
        self.assertEqual(movie.posters.count(), 3)
        self.assertEqual(movie.posters.first().is_primary, True)

    def test_new_primary_replaces_old_primary(self):
        movie = make_movie()
        first = MoviePoster.objects.create(movie=movie, image=jpeg(), is_primary=True)
        second = MoviePoster.objects.create(movie=movie, image=jpeg(), is_primary=True)
        first.refresh_from_db()
        self.assertFalse(first.is_primary)
        self.assertTrue(second.is_primary)

    def test_database_allows_only_one_primary(self):
        movie = make_movie()
        MoviePoster.objects.create(movie=movie, image=jpeg(), is_primary=True)
        with self.assertRaises(IntegrityError), transaction.atomic():
            MoviePoster.objects.bulk_create(
                [MoviePoster(movie=movie, image="x.jpg", is_primary=True)]
            )

    def test_admin_formset_rejects_two_primaries(self):
        movie = make_movie()
        FormSet = inlineformset_factory(
            Movie,
            MoviePoster,
            formset=PosterFormSet,
            fields=["image", "is_primary", "order"],
            extra=2,
        )
        data = {
            "posters-TOTAL_FORMS": "2",
            "posters-INITIAL_FORMS": "0",
            "posters-0-is_primary": "on",
            "posters-0-order": "0",
            "posters-1-is_primary": "on",
            "posters-1-order": "1",
        }
        files = {"posters-0-image": jpeg("a.jpg"), "posters-1-image": jpeg("b.jpg")}
        formset = FormSet(data, files, instance=movie, prefix="posters")
        self.assertFalse(formset.is_valid())
        self.assertIn("Only one poster", str(formset.non_form_errors()))


class MovieTests(TestCase):
    def test_slug_is_generated_and_unique(self):
        a = make_movie("Same Title")
        b = make_movie("Same Title")
        self.assertEqual(a.slug, "same-title")
        self.assertEqual(b.slug, "same-title-2")

    def test_duration_validators_and_display(self):
        movie = make_movie(duration_minutes=135)
        self.assertEqual(movie.duration_display, "2h 15m")
        movie.duration_minutes = 601
        with self.assertRaises(ValidationError):
            movie.full_clean()
        self.assertEqual(Movie(duration_minutes=45).duration_display, "45m")
        self.assertEqual(Movie(duration_minutes=180).duration_display, "3h")


class ShowScheduleTests(TestCase):
    def setUp(self):
        self.movie = make_movie(duration_minutes=120)
        self.screen = make_screen()
        self.start = timezone.now().replace(microsecond=0) + timedelta(days=2)

    def test_end_time_defaults_to_movie_duration(self):
        show = make_show(self.movie, self.start, self.screen)
        self.assertEqual(show.end_time, self.start + timedelta(minutes=120))

    def test_overlap_is_rejected_by_validation(self):
        make_show(self.movie, self.start, self.screen)
        with self.assertRaises(ValidationError):
            create_show(
                movie=self.movie,
                screen=self.screen,
                start_time=self.start + timedelta(hours=1),
                base_price=100,
            )

    def test_overlap_is_rejected_by_database(self):
        make_show(self.movie, self.start, self.screen)
        with self.assertRaises(IntegrityError), transaction.atomic():
            Show.objects.create(
                movie=self.movie,
                screen=self.screen,
                start_time=self.start + timedelta(minutes=30),
                base_price=100,
            )

    def test_back_to_back_and_other_screen_are_allowed(self):
        make_show(self.movie, self.start, self.screen)
        create_show(
            movie=self.movie,
            screen=self.screen,
            start_time=self.start + timedelta(hours=2),
            base_price=100,
        )
        create_show(
            movie=self.movie,
            screen=make_screen("Screen 2", self.screen.theater),
            start_time=self.start,
            base_price=100,
        )
        self.assertEqual(Show.objects.count(), 3)

    def test_inactive_show_does_not_block_the_slot(self):
        make_show(self.movie, self.start, self.screen, is_active=False)
        create_show(movie=self.movie, screen=self.screen, start_time=self.start, base_price=100)

    def test_end_must_be_after_start(self):
        show = Show(
            movie=self.movie,
            screen=self.screen,
            start_time=self.start,
            end_time=self.start,
            base_price=1,
        )
        with self.assertRaises(ValidationError):
            show.full_clean()
