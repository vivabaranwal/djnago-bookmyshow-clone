from django.contrib.auth.signals import user_logged_in
from django.db.backends.signals import connection_created
from django.db.models.signals import post_save
from django.dispatch import receiver

from bookings.models import Booking

from . import recommendations


@receiver(user_logged_in)
def merge_viewed_movies(sender, request, user, **kwargs):
    if request is not None and hasattr(request, "session"):
        recommendations.merge_session_views(request, user)


@receiver(post_save, sender=Booking)
def refresh_recommendations(sender, instance, **kwargs):
    if instance.status == Booking.Status.CONFIRMED:
        recommendations.forget(instance.user_id)


@receiver(connection_created)
def tune_postgres_session(sender, connection, **kwargs):
    """JIT compilation costs about 0.2 s per query and only pays off for long reports, so
    it is turned off. The trigram threshold makes "Inseption" still find "Inception".
    These are session settings, so the database must not sit behind a transaction pooler."""
    if connection.vendor == "postgresql":
        with connection.cursor() as cursor:
            cursor.execute("SET jit = off; SET pg_trgm.word_similarity_threshold = 0.4")
