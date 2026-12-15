from django.core.management.base import BaseCommand

from bookings.models import ShowSeat
from bookings.services.layout import create_show_seats, ensure_screen_seats
from movies.models import Screen, Show


class Command(BaseCommand):
    help = "Create missing seats for every screen and missing seat rows for every show."

    def handle(self, *args, **options):
        for screen in Screen.objects.all():
            ensure_screen_seats(screen)
        before = ShowSeat.objects.count()
        create_show_seats(Show.objects.only("id", "screen_id"))
        self.stdout.write(f"Created {ShowSeat.objects.count() - before} show seats.")
