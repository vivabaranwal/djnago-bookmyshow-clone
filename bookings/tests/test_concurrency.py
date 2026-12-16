import threading

from django.db import close_old_connections, connection
from django.test import TransactionTestCase

from bookings.models import SeatHold, ShowSeat
from bookings.services import seat_service
from movies.tests.factories import make_movie, make_show, make_user


class ConcurrentHoldTests(TransactionTestCase):
    """Real threads with their own connections, so the row locks are actually exercised."""

    def race(self, jobs):
        barrier = threading.Barrier(len(jobs))
        results = [None] * len(jobs)

        def run(index, user, ids):
            try:
                barrier.wait(timeout=30)
                seat_service.hold_seats(user, self.show, ids)
                results[index] = "ok"
            except seat_service.SeatError as exc:
                results[index] = type(exc).__name__
            finally:
                connection.close()

        threads = [
            threading.Thread(target=run, args=(i, user, ids)) for i, (user, ids) in enumerate(jobs)
        ]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=60)
            self.assertFalse(thread.is_alive(), "a worker thread is stuck")
        close_old_connections()
        return results

    def setUp(self):
        self.show = make_show(make_movie())
        self.ids = {
            r.seat.label: r.pk
            for r in ShowSeat.objects.filter(show=self.show).select_related("seat")
        }

    def test_twenty_users_same_three_seats(self):
        users = [make_user() for _ in range(20)]
        wanted = [self.ids["E5"], self.ids["E6"], self.ids["E7"]]
        results = self.race([(u, wanted) for u in users])
        self.assertEqual(results.count("ok"), 1)
        reserved = ShowSeat.objects.filter(show=self.show, status=ShowSeat.Status.RESERVED)
        self.assertEqual(reserved.count(), 3)
        self.assertEqual(len({r.reserved_by_id for r in reserved}), 1)
        self.assertEqual(SeatHold.objects.count(), 1)

    def test_overlapping_selections_never_split(self):
        users = [make_user() for _ in range(10)]
        jobs = []
        for i, user in enumerate(users):
            # Every request wants E5 plus one seat nobody else asks for.
            jobs.append((user, [self.ids["E5"], self.ids[f"F{i + 1}"]]))
        jobs.reverse()
        results = self.race(jobs)
        self.assertEqual(results.count("ok"), 1)
        reserved = ShowSeat.objects.filter(show=self.show, status=ShowSeat.Status.RESERVED)
        self.assertEqual(reserved.count(), 2)
        self.assertEqual(len({r.hold_id for r in reserved}), 1)

    def test_a1_a3_against_a3_a5(self):
        for _ in range(5):
            ShowSeat.objects.update(
                status=ShowSeat.Status.AVAILABLE, reserved_by=None, reserved_until=None, hold=None
            )
            SeatHold.objects.all().delete()
            a, b = make_user(), make_user()
            jobs = [
                (a, [self.ids[f"A{n}"] for n in (3, 2, 1)]),
                (b, [self.ids[f"A{n}"] for n in (3, 4, 5)]),
            ]
            self.assertEqual(sorted(self.race(jobs)), ["SeatsUnavailable", "ok"])
            reserved = ShowSeat.objects.filter(status=ShowSeat.Status.RESERVED)
            self.assertEqual(reserved.count(), 3)
            self.assertEqual(len({r.hold_id for r in reserved}), 1)
