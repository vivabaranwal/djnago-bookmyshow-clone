import json
import secrets
import threading
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor

from django.conf import settings
from django.contrib.auth import BACKEND_SESSION_KEY, HASH_SESSION_KEY, SESSION_KEY, get_user_model
from django.contrib.sessions.backends.db import SessionStore
from django.core.management.base import BaseCommand, CommandError
from django.utils import timezone

from bookings.models import SeatHold, ShowSeat
from bookings.services import seat_service
from movies.models import Show

User = get_user_model()


class Command(BaseCommand):
    help = (
        "Fire concurrent hold requests for the same seats at a running server and check the result."
    )

    def add_arguments(self, parser):
        parser.add_argument("--users", type=int, default=50)
        parser.add_argument("--seats", type=int, default=5)
        parser.add_argument("--url", default="http://127.0.0.1:8000")
        parser.add_argument("--show", type=int, help="Show id (default: next upcoming show)")

    def handle(self, *args, **opts):
        show = self.pick_show(opts["show"])
        seats = list(
            ShowSeat.objects.filter(show=show, status=ShowSeat.Status.AVAILABLE)
            .order_by("seat__row_label", "seat__number")
            .values_list("pk", flat=True)[: opts["seats"]]
        )
        if len(seats) < opts["seats"]:
            raise CommandError("Not enough free seats on that show.")

        users = [
            User.objects.create_user(f"stress_{secrets.token_hex(4)}", password=None)
            for _ in range(opts["users"])
        ]
        session_keys = [self.login(u) for u in users]
        try:
            results = self.fire(opts["url"], show, seats, session_keys)
            self.report(show, seats, results)
        finally:
            for hold in SeatHold.objects.filter(user__in=users, status=SeatHold.Status.ACTIVE):
                seat_service.release_hold(hold.user, hold.pk)
            SessionStore.get_model_class().objects.filter(session_key__in=session_keys).delete()
            User.objects.filter(pk__in=[u.pk for u in users]).delete()

    def pick_show(self, show_id):
        shows = Show.objects.filter(is_active=True, start_time__gt=timezone.now())
        show = shows.filter(pk=show_id).first() if show_id else shows.order_by("start_time").first()
        if show is None:
            raise CommandError("No upcoming active show found.")
        return show

    def login(self, user):
        session = SessionStore()
        session[SESSION_KEY] = str(user.pk)
        session[BACKEND_SESSION_KEY] = settings.AUTHENTICATION_BACKENDS[0]
        session[HASH_SESSION_KEY] = user.get_session_auth_hash()
        session.create()
        return session.session_key

    def fire(self, base_url, show, seats, session_keys):
        url = f"{base_url}/api/shows/{show.pk}/hold/"
        body = json.dumps({"seat_ids": seats}).encode()
        barrier = threading.Barrier(len(session_keys))

        def request(session_key):
            csrf = secrets.token_hex(16)
            req = urllib.request.Request(url, data=body, method="POST")
            req.add_header("Content-Type", "application/json")
            req.add_header("X-CSRFToken", csrf)
            req.add_header(
                "Cookie", f"{settings.SESSION_COOKIE_NAME}={session_key}; csrftoken={csrf}"
            )
            barrier.wait()
            try:
                with urllib.request.urlopen(req, timeout=30) as response:
                    return response.status
            except urllib.error.HTTPError as exc:
                return exc.code
            except urllib.error.URLError as exc:
                raise CommandError(f"Could not reach {base_url}: {exc.reason}") from exc

        with ThreadPoolExecutor(max_workers=len(session_keys)) as pool:
            return list(pool.map(request, session_keys))

    def report(self, show, seats, results):
        counts = {code: results.count(code) for code in sorted(set(results))}
        reserved = ShowSeat.objects.filter(pk__in=seats, status=ShowSeat.Status.RESERVED)
        holders = set(reserved.values_list("hold_id", flat=True))
        winners = results.count(201)

        self.stdout.write(f"Show {show.pk}: {len(results)} users racing for {len(seats)} seats")
        self.stdout.write(f"Responses: {counts}")
        self.stdout.write(f"Seats reserved: {reserved.count()} by {len(holders)} hold(s)")
        ok = winners == 1 and reserved.count() == len(seats) and len(holders) == 1
        if ok:
            self.stdout.write(self.style.SUCCESS("PASS: exactly one user got the seats"))
        else:
            raise CommandError("FAIL: seats were not reserved by exactly one user")
