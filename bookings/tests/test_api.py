from datetime import timedelta

from django.test import TestCase
from django.urls import reverse
from django.utils import timezone
from rest_framework.test import APIClient

from bookings.models import SeatHold, ShowSeat
from movies.tests.factories import make_movie, make_show, make_user


class SeatApiTests(TestCase):
    def setUp(self):
        self.show = make_show(make_movie())
        self.ids = {
            r.seat.label: r.pk
            for r in ShowSeat.objects.filter(show=self.show).select_related("seat")
        }
        self.user = make_user("alice")
        self.client = APIClient()
        self.seats_url = reverse("api_show_seats", args=[self.show.pk])
        self.hold_url = reverse("api_hold_create", args=[self.show.pk])

    def test_seat_list_is_public_and_query_count_is_constant(self):
        with self.assertNumQueries(7):
            response = self.client.get(self.seats_url)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(len(response.data["seats"]), 120)
        first = response.data["seats"][0]
        self.assertEqual(
            (first["label"], first["status"], first["category"]), ("A1", "available", "Silver")
        )

    def test_etag_returns_304_until_something_changes(self):
        first = self.client.get(self.seats_url)
        etag = first["ETag"]
        self.assertEqual(self.client.get(self.seats_url, HTTP_IF_NONE_MATCH=etag).status_code, 304)

        other = APIClient()
        other.force_authenticate(make_user("bob"))
        other.post(self.hold_url, {"seat_ids": [self.ids["A1"]]}, format="json")
        changed = self.client.get(self.seats_url, HTTP_IF_NONE_MATCH=etag)
        self.assertEqual(changed.status_code, 200)
        statuses = {s["label"]: s["status"] for s in changed.data["seats"]}
        self.assertEqual(statuses["A1"], "reserved")

    def test_hold_requires_login(self):
        response = self.client.post(self.hold_url, {"seat_ids": [self.ids["A1"]]}, format="json")
        self.assertIn(response.status_code, (401, 403))

    def test_hold_flow(self):
        self.client.force_authenticate(self.user)
        response = self.client.post(
            self.hold_url, {"seat_ids": [self.ids["A1"], self.ids["J1"]]}, format="json"
        )
        self.assertEqual(response.status_code, 201)
        self.assertEqual(response.data["seats"], ["A1", "J1"])
        self.assertEqual(str(response.data["total"]), "520.00")

        seats = self.client.get(self.seats_url).data
        mine = [s["label"] for s in seats["seats"] if s["status"] == "selected_by_me"]
        self.assertEqual(mine, ["A1", "J1"])
        self.assertEqual(seats["my_hold"]["id"], response.data["id"])

        detail = reverse("api_hold_detail", args=[response.data["id"]])
        changed = self.client.put(detail, {"seat_ids": [self.ids["A2"]]}, format="json")
        self.assertEqual(changed.data["seats"], ["A2"])
        self.assertEqual(self.client.delete(detail).status_code, 204)
        self.assertFalse(ShowSeat.objects.filter(status=ShowSeat.Status.RESERVED).exists())

    def test_conflict_returns_409_with_seat_labels(self):
        bob = APIClient()
        bob.force_authenticate(make_user("bob"))
        bob.post(self.hold_url, {"seat_ids": [self.ids["A1"]]}, format="json")
        self.client.force_authenticate(self.user)
        response = self.client.post(
            self.hold_url, {"seat_ids": [self.ids["A1"], self.ids["A2"]]}, format="json"
        )
        self.assertEqual(response.status_code, 409)
        self.assertEqual(response.data["unavailable"], ["A1"])

    def test_other_users_hold_is_404(self):
        self.client.force_authenticate(self.user)
        hold_id = self.client.post(
            self.hold_url, {"seat_ids": [self.ids["A1"]]}, format="json"
        ).data["id"]
        bob = APIClient()
        bob.force_authenticate(make_user("bob"))
        detail = reverse("api_hold_detail", args=[hold_id])
        self.assertEqual(bob.get(detail).status_code, 404)
        self.assertEqual(bob.delete(detail).status_code, 404)
        self.assertEqual(SeatHold.objects.get().status, SeatHold.Status.ACTIVE)

    def test_cannot_hold_for_started_show(self):
        past = make_show(make_movie(), start=timezone.now() - timedelta(minutes=5))
        self.client.force_authenticate(self.user)
        url = reverse("api_hold_create", args=[past.pk])
        ids = list(ShowSeat.objects.filter(show=past).values_list("pk", flat=True)[:1])
        self.assertEqual(self.client.post(url, {"seat_ids": ids}, format="json").status_code, 400)


class SeatPageTests(TestCase):
    def test_page_renders_with_config(self):
        show = make_show(make_movie(title="Seat Page Movie"))
        response = self.client.get(reverse("seat_map", args=[show.pk]))
        self.assertContains(response, "Seat Page Movie")
        self.assertContains(response, 'id="seat-config"')
        self.assertContains(response, reverse("api_show_seats", args=[show.pk]))
