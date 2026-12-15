from django.db.models.signals import post_delete, post_save
from django.dispatch import receiver

from .models import Review
from .services import recompute_movie_rating


@receiver(post_save, sender=Review)
@receiver(post_delete, sender=Review)
def update_movie_rating(sender, instance, **kwargs):
    recompute_movie_rating(instance.movie_id)
