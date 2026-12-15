from django.test import TestCase
from django.urls import reverse

from movies.tests.factories import make_movie, make_user, watched_booking
from reviews import services
from reviews.models import Review, ReviewReport


class ReviewPageTests(TestCase):
    def setUp(self):
        self.user = make_user()
        self.movie = make_movie()
        self.client.force_login(self.user)
        self.create_url = reverse("review_create", args=[self.movie.slug])

    def test_ineligible_user_cannot_post(self):
        response = self.client.post(self.create_url, {"rating": 5, "title": "t", "body": "b"})
        self.assertRedirects(response, self.movie.get_absolute_url())
        self.assertFalse(Review.objects.exists())
        page = self.client.get(self.movie.get_absolute_url())
        self.assertNotContains(page, "Rate and review this movie")

    def test_eligible_user_posts_and_sees_verified_badge(self):
        watched_booking(self.user, self.movie)
        self.assertContains(
            self.client.get(self.movie.get_absolute_url()), "Rate and review this movie"
        )
        self.client.post(self.create_url, {"rating": 4, "title": "Nice", "body": "Good film"})
        page = self.client.get(self.movie.get_absolute_url())
        self.assertContains(page, "Verified viewer")
        self.assertContains(page, "4.0 / 5 (1)")

    def test_invalid_rating_rejected(self):
        watched_booking(self.user, self.movie)
        response = self.client.post(self.create_url, {"rating": 9, "title": "t", "body": "b"})
        self.assertEqual(response.status_code, 200)
        self.assertFalse(Review.objects.exists())

    def test_edit_own_review_and_other_users_get_404(self):
        watched_booking(self.user, self.movie)
        review = services.create_review(self.user, self.movie, 3, "t", "b")
        url = reverse("review_edit", args=[review.pk])
        self.client.post(url, {"rating": 5, "title": "Better", "body": "b"})
        self.assertContains(self.client.get(self.movie.get_absolute_url()), "edited")

        self.client.force_login(make_user())
        self.assertEqual(self.client.get(url).status_code, 404)

    def test_report_from_page(self):
        author = make_user()
        watched_booking(author, self.movie)
        review = services.create_review(author, self.movie, 3, "t", "b")
        self.client.post(
            reverse("review_report", args=[review.pk]), {"reason": "SPAM", "details": ""}
        )
        self.assertEqual(ReviewReport.objects.get().reporter, self.user)

    def test_login_required(self):
        self.client.logout()
        response = self.client.post(self.create_url, {})
        self.assertEqual(response.status_code, 302)
        self.assertIn(reverse("login"), response["Location"])


class ReviewListTests(TestCase):
    def setUp(self):
        self.movie = make_movie()
        for rating in [1, 5, 3] + [4] * 9:
            user = make_user()
            watched_booking(user, self.movie)
            services.create_review(user, self.movie, rating, f"rated {rating}", "body")

    def titles(self, **params):
        response = self.client.get(self.movie.get_absolute_url(), params)
        return [r.title for r in response.context["page"]]

    def test_paginated_ten_per_page(self):
        self.assertEqual(len(self.titles()), 10)
        self.assertEqual(len(self.titles(page=2)), 2)

    def test_sorting(self):
        self.assertEqual(self.titles(sort="highest")[0], "rated 5")
        self.assertEqual(self.titles(sort="lowest")[0], "rated 1")
        self.assertEqual(self.titles(sort="newest")[0], "rated 4")

    def test_hidden_reviews_not_listed(self):
        services.hide_review(Review.objects.get(rating=5))
        self.assertNotIn("rated 5", self.titles(sort="highest"))


class ReviewApiTests(TestCase):
    def setUp(self):
        self.user = make_user()
        self.movie = make_movie()
        self.url = reverse("api_movie_reviews", args=[self.movie.slug])
        self.client.force_login(self.user)

    def test_api_enforces_eligibility(self):
        response = self.client.post(self.url, {"rating": 5, "title": "t", "body": "b"})
        self.assertEqual(response.status_code, 400)
        watched_booking(self.user, self.movie)
        response = self.client.post(self.url, {"rating": 5, "title": "t", "body": "b"})
        self.assertEqual(response.status_code, 201)
        self.assertTrue(response.json()["is_verified"])

    def test_api_edit_only_own(self):
        watched_booking(self.user, self.movie)
        review = services.create_review(self.user, self.movie, 2, "t", "b")
        url = reverse("api_review_detail", args=[review.pk])
        response = self.client.patch(url, {"rating": 4}, content_type="application/json")
        self.assertEqual(response.json()["rating"], 4)
        self.assertTrue(response.json()["is_edited"])
        self.client.force_login(make_user())
        response = self.client.patch(url, {"rating": 1}, content_type="application/json")
        self.assertEqual(response.status_code, 404)

    def test_anonymous_can_read_not_write(self):
        self.client.logout()
        self.assertEqual(self.client.get(self.url).status_code, 200)
        self.assertEqual(self.client.post(self.url, {"rating": 5}).status_code, 403)
