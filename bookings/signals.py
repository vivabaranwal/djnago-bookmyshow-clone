from django.db.models.signals import post_save
from django.dispatch import receiver

from movies.models import Screen, Show

from .services.layout import create_show_seats, ensure_screen_seats


@receiver(post_save, sender=Screen)
def build_seat_grid(sender, instance, **kwargs):
    ensure_screen_seats(instance)


@receiver(post_save, sender=Show)
def add_show_seats(sender, instance, created, **kwargs):
    if created:
        create_show_seats([instance])
