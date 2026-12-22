import csv
import io
from io import StringIO
from unittest import mock

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.core.management import call_command
from django.db import connection
from django.test import TestCase
from django.test.utils import CaptureQueriesContext
from django.urls import reverse

from analytics import exports, services
from analytics.management.commands.seed_bookings import THEATER_PREFIX, USER_PREFIX
from bookings.models import Booking
from movies.models import City, Theater
from movies.tests.factories import make_movie, make_user
from payments import services as payment_services
from payments.models import Refund

from .helpers import DashboardData, make_admin

RANGE = {"from": "2026-06-01", "to": "2026-06-15"}


def all_urls():
    urls = [reverse("analytics:dashboard")]
    urls += [reverse("analytics:widget", args=[name]) for name in services.WIDGETS]
    urls += [reverse("analytics:export", args=[name]) for name in exports.REPORTS]
    return urls


def read_csv(response):
    body = b"".join(response.streaming_content).decode("utf-8")
    return body, list(csv.reader(io.StringIO(body.lstrip("﻿"))))


class AccessTests(TestCase):
    def setUp(self):
        cache.clear()

    def test_anonymous_users_are_sent_to_login(self):
        for url in all_urls():
            with self.subTest(url):
                response = self.client.get(url)
                self.assertEqual(response.status_code, 302)
                self.assertTrue(response["Location"].startswith("/login/"))

    def test_users_without_the_permission_get_403(self):
        self.client.force_login(make_user("viewer", is_staff=True))
        for url in all_urls():
            with self.subTest(url):
                self.assertEqual(self.client.get(url).status_code, 403)

    def test_analytics_admin_group_has_access(self):
        self.client.force_login(make_admin())
        for url in all_urls():
            with self.subTest(url):
                self.assertEqual(self.client.get(url).status_code, 200)

    def test_superusers_have_access(self):
        get_user_model().objects.create_superuser("root", "root@example.com", "pass-12345")
        self.client.login(username="root", password="pass-12345")
        for url in all_urls():
            with self.subTest(url):
                self.assertEqual(self.client.get(url).status_code, 200)

    def test_nav_link_only_for_admins(self):
        self.client.force_login(make_user("plain"))
        self.assertNotContains(self.client.get("/profile/"), "/dashboard/")
        self.client.force_login(make_admin())
        self.assertContains(self.client.get("/profile/"), "/dashboard/")


class EndpointTests(DashboardData, TestCase):
    def setUp(self):
        super().setUp()
        cache.clear()
        self.client.force_login(make_admin())

    def test_widget_json(self):
        response = self.client.get(reverse("analytics:widget", args=["summary"]), RANGE)
        self.assertEqual(response.json()["range"]["net"], 1400.0)

    def test_unknown_widget_and_report_are_404(self):
        self.assertEqual(self.client.get("/dashboard/api/nope/").status_code, 404)
        self.assertEqual(self.client.get("/dashboard/export/nope.csv").status_code, 404)

    def test_bad_filters_are_rejected(self):
        bad = {"from": "2026-06-10", "to": "2026-06-01"}
        response = self.client.get(reverse("analytics:widget", args=["summary"]), bad)
        self.assertEqual(response.status_code, 400)
        self.assertIn("errors", response.json())
        response = self.client.get(reverse("analytics:export", args=["revenue"]), bad)
        self.assertEqual(response.status_code, 400)
        page = self.client.get(reverse("analytics:dashboard"), bad)
        self.assertContains(page, "start date must be on or before")

    def test_widget_results_are_cached_per_filter_set(self):
        url = reverse("analytics:widget", args=["theaters"])
        self.client.get(url, RANGE)
        with CaptureQueriesContext(connection) as first_repeat:
            self.client.get(url, RANGE)
        with CaptureQueriesContext(connection) as other_filters:
            self.client.get(url, {**RANGE, "theater": self.alpha.pk})
        # Only session, user and permission lookups on a cache hit; the widget runs again
        # (3 queries) when the filters change.
        self.assertLessEqual(len(first_repeat), 4)
        self.assertGreaterEqual(len(other_filters), len(first_repeat) + 3)

    def test_dashboard_view_query_budget(self):
        for name in services.WIDGETS:
            cache.clear()
            with self.subTest(name), CaptureQueriesContext(connection) as ctx:
                self.client.get(reverse("analytics:widget", args=[name]), RANGE)
            self.assertLessEqual(len(ctx), 8)

    def test_revenue_csv(self):
        response = self.client.get(reverse("analytics:export", args=["revenue"]), RANGE)
        self.assertEqual(response["Content-Type"], "text/csv; charset=utf-8")
        self.assertIn(
            'filename="revenue_2026-06-01_to_2026-06-15.csv"', response["Content-Disposition"]
        )
        body, rows = read_csv(response)
        self.assertTrue(body.startswith("﻿"))
        self.assertEqual(rows[0], ["Period start", "Gross", "Refunds", "Net"])
        self.assertEqual(len(rows), 16)
        self.assertIn(["2026-06-12", "800.0", "200.0", "600.0"], rows)

    def test_bookings_csv_streams_rows_and_respects_filters(self):
        url = reverse("analytics:export", args=["bookings"])
        _, rows = read_csv(self.client.get(url, RANGE))
        self.assertEqual(len(rows) - 1, Booking.objects.count())
        _, rows = read_csv(self.client.get(url, {**RANGE, "theater": self.beta.pk}))
        self.assertEqual({row[7] for row in rows[1:]}, {"Beta"})
        self.assertEqual(len(rows) - 1, 3)

    def test_every_report_has_header_and_rows(self):
        expected_rows = {"occupancy": 2, "movies": 2, "cancellations": 1, "users": 15}
        for name, count in expected_rows.items():
            with self.subTest(name):
                _, rows = read_csv(self.client.get(f"/dashboard/export/{name}.csv", RANGE))
                self.assertEqual(rows[0], exports.REPORTS[name][1])
                self.assertEqual(len(rows) - 1, count)

    def test_cancellation_csv_includes_refund_status(self):
        _, rows = read_csv(self.client.get("/dashboard/export/cancellations.csv", RANGE))
        self.assertEqual(rows[1][0], self.b3.booking_ref)
        self.assertEqual(rows[1][6], "6.0")
        self.assertEqual(rows[1][8], "PROCESSED")

    def test_csv_cells_cannot_start_a_formula(self):
        self.mosaic.title = '=HYPERLINK("http://evil.example","click")'
        self.mosaic.save()
        _, rows = read_csv(self.client.get("/dashboard/export/movies.csv", RANGE))
        self.assertEqual(rows[1][1], "'" + self.mosaic.title)
        for value, expected in [("+1", "'+1"), ("-2", "'-2"), ("@x", "'@x"), ("ok", "ok")]:
            self.assertEqual(exports.cell(value), expected)
        self.assertEqual(exports.cell(-5), -5)  # numbers stay numbers


class SeedBookingsTests(TestCase):
    def test_seed_load_data_and_reset(self):
        City.objects.create(name="Seedville", slug="seedville")
        make_movie("Seed Movie")
        call_command("seed_bookings", count=300, months=3, stdout=StringIO())

        loadtest = Booking.objects.filter(show__screen__theater__name__startswith=THEATER_PREFIX)
        self.assertEqual(loadtest.count(), 300)
        self.assertEqual(loadtest.exclude(payments__isnull=False).count(), 0)
        self.assertTrue(loadtest.filter(status=Booking.Status.REFUNDED).exists())
        self.assertFalse(Theater.objects.filter(name__startswith=THEATER_PREFIX, is_active=True))

        # Seeded refunds are fake, so reconcile must never send them to Razorpay.
        self.assertTrue(loadtest.filter(status=Booking.Status.CANCELLED).exists())
        self.assertFalse(Refund.objects.filter(provider_refund_id__isnull=True).exists())
        with mock.patch("payments.gateway.refund_payment") as refund_payment:
            result = payment_services.reconcile_payments()
        refund_payment.assert_not_called()
        self.assertEqual(result["refunds_retried"], 0)

        out = StringIO()
        call_command("seed_bookings", count=300, stdout=out)
        self.assertIn("already exists", out.getvalue())

        self.client.force_login(make_admin())
        query = {"preset": "year"}
        for name in services.WIDGETS:
            with self.subTest(name):
                self.assertEqual(self.client.get(f"/dashboard/api/{name}/", query).status_code, 200)

        call_command("seed_bookings", reset=True, count=0, stdout=StringIO())
        self.assertFalse(loadtest.exists())
        self.assertFalse(get_user_model().objects.filter(username__startswith=USER_PREFIX))
