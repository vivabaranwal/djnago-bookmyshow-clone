from django.conf import settings
from django.core.exceptions import PermissionDenied
from django.db import IntegrityError, transaction
from django.db.models import Avg, Count, DecimalField, OuterRef, Subquery, Value
from django.db.models.functions import Coalesce
from django.utils import timezone

from bookings.models import Booking
from movies.models import Movie

from .models import Review, ReviewReport


class ReviewError(Exception):
    """A rule violation with a message that can be shown to the user."""


NOT_ELIGIBLE = "You can review this movie after you have booked and watched it."
ALREADY_REVIEWED = "You have already reviewed this movie. You can edit your review instead."


def qualifying_booking(user, movie):
    """The user's latest confirmed booking for a show of this movie that has already ended."""
    if not user.is_authenticated:
        return None
    return (
        Booking.objects.filter(
            user=user,
            show__movie=movie,
            status=Booking.Status.CONFIRMED,
            show__end_time__lt=timezone.now(),
        )
        .order_by("-show__end_time")
        .first()
    )


def create_review(user, movie, rating, title, body):
    booking = qualifying_booking(user, movie)
    if booking is None:
        raise ReviewError(NOT_ELIGIBLE)
    try:
        with transaction.atomic():
            return Review.objects.create(
                user=user,
                movie=movie,
                booking=booking,
                rating=rating,
                title=title,
                body=body,
                is_verified=True,
            )
    except IntegrityError as exc:
        raise ReviewError(ALREADY_REVIEWED) from exc


def update_review(review, user, rating, title, body):
    if review.user_id != user.id:
        raise PermissionDenied("You can only edit your own review.")
    review.rating = rating
    review.title = title
    review.body = body
    review.is_edited = True
    review.save()
    return review


def report_review(review, reporter, reason, details=""):
    """Record a report; auto-hide the review once it reaches the open-report threshold."""
    if review.user_id == reporter.id:
        raise ReviewError("You cannot report your own review.")
    with transaction.atomic():
        # Lock the review so two reports arriving together count each other.
        review = Review.objects.select_for_update().get(pk=review.pk)
        try:
            with transaction.atomic():
                report = ReviewReport.objects.create(
                    review=review, reporter=reporter, reason=reason, details=details
                )
        except IntegrityError as exc:
            raise ReviewError("You have already reported this review.") from exc
        open_reports = review.reports.filter(status=ReviewReport.Status.OPEN).count()
        if open_reports >= settings.REVIEW_AUTO_HIDE_REPORTS and not review.is_hidden:
            review.is_hidden = True
            review.save(update_fields=["is_hidden", "updated_at"])
    return report


def hide_review(review):
    with transaction.atomic():
        review.reports.filter(status=ReviewReport.Status.OPEN).update(
            status=ReviewReport.Status.REVIEWED
        )
        review.is_hidden = True
        review.save(update_fields=["is_hidden", "updated_at"])


def dismiss_reports(review):
    with transaction.atomic():
        review.reports.filter(status=ReviewReport.Status.OPEN).update(
            status=ReviewReport.Status.DISMISSED
        )
        review.is_hidden = False
        review.save(update_fields=["is_hidden", "updated_at"])


def recompute_movie_rating(movie_id):
    """Store the average and count of visible reviews on the movie in one UPDATE."""
    visible = Review.objects.filter(movie_id=OuterRef("pk"), is_hidden=False).values("movie_id")
    Movie.objects.filter(pk=movie_id).update(
        average_rating=Coalesce(
            Subquery(visible.annotate(avg=Avg("rating")).values("avg")),
            Value(0),
            output_field=DecimalField(max_digits=3, decimal_places=2),
        ),
        rating_count=Coalesce(Subquery(visible.annotate(n=Count("id")).values("n")), Value(0)),
    )
