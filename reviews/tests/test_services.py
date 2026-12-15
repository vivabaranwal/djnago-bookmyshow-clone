from datetime import timedelta
from decimal import Decimal

from django.core.exceptions import PermissionDenied
from django.test import TestCase, override_settings
from django.utils import timezone

from bookings.models import Booking
from movies.tests.factories import make_booking, make_movie, make_show, make_user, watched_booking
from reviews import services
from reviews.models import Review, ReviewReport


class EligibilityTests(TestCase):
    def setUp(self):
        self.user = make_user()
        self.movie = make_movie()

    def test_no_booking(self):
        with self.assertRaisesMessage(services.ReviewError, services.NOT_ELIGIBLE):
            services.create_review(self.user, self.movie, 5, "t", "b")

    def test_booked_but_show_not_finished(self):
        running = make_show(self.movie, start=timezone.now() - timedelta(minutes=30))
        make_booking(self.user, running)
        upcoming = make_show(self.movie, start=timezone.now() + timedelta(days=1))
        make_booking(self.user, upcoming)
        with self.assertRaises(services.ReviewError):
            services.create_review(self.user, self.movie, 5, "t", "b")

    def test_unconfirmed_booking_does_not_count(self):
        show = make_show(self.movie, start=timezone.now() - timedelta(hours=5))
        for status in (Booking.Status.PENDING, Booking.Status.CANCELLED, Booking.Status.FAILED):
            make_booking(self.user, show, status=status)
        with self.assertRaises(services.ReviewError):
            services.create_review(self.user, self.movie, 5, "t", "b")

    def test_booking_for_other_movie_does_not_count(self):
        watched_booking(self.user, make_movie())
        with self.assertRaises(services.ReviewError):
            services.create_review(self.user, self.movie, 5, "t", "b")

    def test_watched_is_allowed_and_verified(self):
        booking = watched_booking(self.user, self.movie)
        review = services.create_review(self.user, self.movie, 4, "Good", "Liked it")
        self.assertTrue(review.is_verified)
        self.assertEqual(review.booking, booking)

    def test_one_review_per_movie(self):
        watched_booking(self.user, self.movie)
        services.create_review(self.user, self.movie, 4, "t", "b")
        with self.assertRaisesMessage(services.ReviewError, services.ALREADY_REVIEWED):
            services.create_review(self.user, self.movie, 2, "t", "b")
        self.assertEqual(Review.objects.count(), 1)


class EditTests(TestCase):
    def test_only_author_can_edit_and_edit_is_marked(self):
        author, other = make_user(), make_user()
        movie = make_movie()
        watched_booking(author, movie)
        review = services.create_review(author, movie, 2, "Meh", "ok")
        with self.assertRaises(PermissionDenied):
            services.update_review(review, other, 5, "hacked", "x")
        services.update_review(review, author, 5, "Changed my mind", "Great on rewatch")
        review.refresh_from_db()
        self.assertEqual((review.rating, review.is_edited), (5, True))


class AverageRatingTests(TestCase):
    def setUp(self):
        self.movie = make_movie()
        self.users = [make_user() for _ in range(3)]
        for user in self.users:
            watched_booking(user, self.movie)

    def assert_rating(self, average, count):
        self.movie.refresh_from_db()
        self.assertEqual(self.movie.average_rating, Decimal(average))
        self.assertEqual(self.movie.rating_count, count)

    def test_recalculated_on_every_change(self):
        a = services.create_review(self.users[0], self.movie, 5, "t", "b")
        self.assert_rating("5.00", 1)
        b = services.create_review(self.users[1], self.movie, 4, "t", "b")
        services.create_review(self.users[2], self.movie, 4, "t", "b")
        self.assert_rating("4.33", 3)

        services.update_review(b, self.users[1], 1, "t", "b")
        self.assert_rating("3.33", 3)

        services.hide_review(a)
        self.assert_rating("2.50", 2)

        services.dismiss_reports(a)
        self.assert_rating("3.33", 3)

        b.delete()
        self.assert_rating("4.50", 2)

    def test_queryset_delete_also_recalculates(self):
        services.create_review(self.users[0], self.movie, 5, "t", "b")
        Review.objects.all().delete()
        self.assert_rating("0.00", 0)


@override_settings(REVIEW_AUTO_HIDE_REPORTS=3)
class ReportTests(TestCase):
    def setUp(self):
        self.author = make_user()
        self.movie = make_movie()
        watched_booking(self.author, self.movie)
        self.review = services.create_review(self.author, self.movie, 5, "t", "b")

    def test_cannot_report_own_review(self):
        with self.assertRaisesMessage(services.ReviewError, "your own review"):
            services.report_review(self.review, self.author, ReviewReport.Reason.SPAM)

    def test_cannot_report_twice(self):
        reporter = make_user()
        services.report_review(self.review, reporter, ReviewReport.Reason.SPAM)
        with self.assertRaisesMessage(services.ReviewError, "already reported"):
            services.report_review(self.review, reporter, ReviewReport.Reason.ABUSIVE)

    def test_auto_hidden_after_threshold_of_open_reports(self):
        for _ in range(2):
            services.report_review(self.review, make_user(), ReviewReport.Reason.SPOILER)
        self.review.refresh_from_db()
        self.assertFalse(self.review.is_hidden)
        services.report_review(self.review, make_user(), ReviewReport.Reason.ABUSIVE, "rude")
        self.review.refresh_from_db()
        self.assertTrue(self.review.is_hidden)
        self.movie.refresh_from_db()
        self.assertEqual(self.movie.rating_count, 0)

    def test_dismissed_reports_do_not_count(self):
        for _ in range(2):
            services.report_review(self.review, make_user(), ReviewReport.Reason.SPAM)
        services.dismiss_reports(self.review)
        services.report_review(self.review, make_user(), ReviewReport.Reason.SPAM)
        self.review.refresh_from_db()
        self.assertFalse(self.review.is_hidden)

    def test_hide_marks_open_reports_reviewed(self):
        services.report_review(self.review, make_user(), ReviewReport.Reason.SPAM)
        services.hide_review(self.review)
        self.assertEqual(self.review.reports.get().status, ReviewReport.Status.REVIEWED)
