from django.contrib import admin
from django.test import TestCase
from django.urls import reverse

from movies.models import Movie
from reviews.models import Review

from .factories import make_movie, make_show, make_user, watched_booking


class AdminSmokeTests(TestCase):
    def setUp(self):
        self.admin_user = make_user("boss", is_staff=True, is_superuser=True)
        self.client.force_login(self.admin_user)
        movie = make_movie(genres=["Action"], languages=["Hindi"])
        make_show(movie)
        viewer = make_user()
        Review.objects.create(
            user=viewer,
            movie=movie,
            booking=watched_booking(viewer, movie),
            rating=4,
            title="t",
            body="b",
        )

    def test_changelist_and_add_pages_load(self):
        request = self.client.get("/admin/").wsgi_request
        for model, model_admin in admin.site._registry.items():
            if model._meta.app_label not in {"movies", "bookings", "reviews"}:
                continue
            opts = model._meta
            for view in ("changelist", "add"):
                url = reverse(f"admin:{opts.app_label}_{opts.model_name}_{view}")
                expected = 200
                if view == "add" and not model_admin.has_add_permission(request):
                    expected = 403
                with self.subTest(url=url):
                    self.assertEqual(self.client.get(url).status_code, expected)

    def test_change_pages_load(self):
        for obj in [Movie.objects.first(), Review.objects.first()]:
            opts = obj._meta
            url = reverse(f"admin:{opts.app_label}_{opts.model_name}_change", args=[obj.pk])
            self.assertEqual(self.client.get(url).status_code, 200)

    def test_bulk_deactivate_and_activate(self):
        url = reverse("admin:movies_movie_changelist")
        ids = list(Movie.objects.values_list("pk", flat=True))
        self.client.post(url, {"action": "deactivate", "_selected_action": ids})
        self.assertFalse(Movie.objects.filter(is_active=True).exists())
        self.client.post(url, {"action": "activate", "_selected_action": ids})
        self.assertFalse(Movie.objects.filter(is_active=False).exists())
