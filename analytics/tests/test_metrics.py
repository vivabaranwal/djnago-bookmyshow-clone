from datetime import date

from django.test import TestCase

from analytics import services
from analytics.filters import FilterForm, Filters, auto_granularity

from .helpers import DashboardData


class MetricTests(DashboardData, TestCase):
    def test_summary_totals_and_growth(self):
        data = services.summary(self.filters())
        self.assertEqual(
            data["range"],
            {
                "gross": 1600.0,
                "refunds": 200.0,
                "net": 1400.0,
                "bookings": 4,
                "tickets": 8,
                "avg_ticket_price": 200.0,
            },
        )
        self.assertEqual(data["previous"]["net"], 200.0)
        self.assertEqual(data["previous"]["bookings"], 1)
        self.assertEqual(data["growth"], {"net": 600.0, "bookings": 300.0})

    def test_calendar_periods(self):
        periods = {p["key"]: p for p in services.summary(self.filters())["periods"]}
        self.assertEqual((periods["today"]["net"], periods["today"]["bookings"]), (400.0, 1))
        self.assertEqual((periods["week"]["net"], periods["week"]["bookings"]), (400.0, 1))
        self.assertEqual(
            (periods["month"]["gross"], periods["month"]["refunds"], periods["month"]["net"]),
            (1600.0, 200.0, 1400.0),
        )
        self.assertEqual((periods["year"]["net"], periods["year"]["bookings"]), (1600.0, 5))

    def test_revenue_series_fills_every_day(self):
        series = services.revenue(self.filters())["series"]
        self.assertEqual(len(series), 15)
        by_day = {p["period"]: p for p in series}
        self.assertEqual(by_day["2026-06-10"]["gross"], 400.0)
        self.assertEqual(
            (by_day["2026-06-12"]["gross"], by_day["2026-06-12"]["refunds"]), (800.0, 200.0)
        )
        self.assertEqual(by_day["2026-06-12"]["net"], 600.0)
        self.assertEqual(by_day["2026-06-11"]["net"], 0.0)
        self.assertEqual(sum(p["net"] for p in series), 1400.0)

    def test_revenue_by_month(self):
        f = Filters(date(2026, 5, 1), date(2026, 6, 15), "month")
        series = services.revenue(f)["series"]
        self.assertEqual([p["period"] for p in series], ["2026-05-01", "2026-06-01"])
        self.assertEqual([p["net"] for p in series], [200.0, 1400.0])

    def test_booking_trend_growth(self):
        data = services.bookings(self.filters())
        by_day = {p["period"]: p for p in data["series"]}
        self.assertEqual(
            (by_day["2026-06-12"]["bookings"], by_day["2026-06-12"]["tickets"]), (2, 4)
        )
        self.assertIsNone(by_day["2026-06-12"]["growth"])  # previous day had none
        self.assertEqual(by_day["2026-06-13"]["growth"], -100.0)
        self.assertIsNone(by_day["2026-06-01"]["growth"])
        self.assertEqual((data["total"], data["previous_total"], data["growth"]), (4, 1, 300.0))

    def test_occupancy_per_theater_and_screen(self):
        data = services.occupancy(self.filters())
        theaters = {t["name"]: t for t in data["theaters"]}
        self.assertEqual((theaters["Alpha"]["booked"], theaters["Alpha"]["seats"]), (6, 120))
        self.assertEqual(theaters["Alpha"]["occupancy"], 5.0)
        self.assertEqual((theaters["Beta"]["booked"], theaters["Beta"]["occupancy"]), (2, 1.7))
        self.assertEqual(theaters["Alpha"]["screens"][0]["shows"], 1)
        self.assertEqual(data["overall"], 3.3)
        self.assertEqual([t["name"] for t in data["theaters"]], ["Alpha", "Beta"])

    def test_top_movies_count_only_confirmed(self):
        data = services.top_movies(self.filters())
        self.assertEqual(
            [(m["title"], m["tickets"], m["revenue"]) for m in data["by_tickets"]],
            [("Mosaic", 5, 1000.0), ("Orbit", 2, 400.0)],
        )
        self.assertEqual(data["by_revenue"][0]["title"], "Mosaic")

    def test_top_theaters(self):
        data = services.top_theaters(self.filters())
        self.assertEqual(
            [(t["name"], t["revenue"]) for t in data["by_revenue"]],
            [("Alpha", 1000.0), ("Beta", 400.0)],
        )
        self.assertEqual(
            [(t["name"], t["occupancy"]) for t in data["by_occupancy"]],
            [("Alpha", 5.0), ("Beta", 1.7)],
        )

    def test_peak_hours_in_local_time(self):
        data = services.peak_hours(self.filters())
        self.assertEqual(data["peak_hour"], 19)
        self.assertEqual(data["peak_weekday"], "Fri")
        self.assertEqual(data["grid"][4][19], 2)  # Friday 19:00
        self.assertEqual(data["grid"][2][10], 1)  # Wednesday 10:00
        self.assertEqual(data["grid"][0][9], 1)  # Monday 09:00
        self.assertEqual(sum(data["by_hour"]), 4)

    def test_cancellations_and_refunds(self):
        data = services.cancellations(self.filters())
        self.assertEqual((data["sold"], data["cancelled"], data["rate"]), (4, 1, 25.0))
        self.assertEqual(data["avg_hours_to_cancel"], 6.0)
        self.assertEqual(data["cancelled_amount"], 200.0)
        self.assertEqual((data["refund_count"], data["refund_amount"]), (1, 200.0))
        statuses = {s["status"]: s["count"] for s in data["refunds_by_status"]}
        self.assertEqual(statuses, {"Pending": 0, "Processed": 1, "Failed": 0})

    def test_user_growth(self):
        data = services.user_growth(self.filters())
        self.assertEqual(
            (data["new_users"], data["total_users"], data["active_bookers"]), (2, 3, 3)
        )
        by_day = {p["period"]: p for p in data["series"]}
        self.assertEqual(by_day["2026-06-01"]["total_users"], 1)
        self.assertEqual(by_day["2026-06-03"]["new_users"], 1)
        self.assertEqual(by_day["2026-06-15"]["total_users"], 3)

    def test_theater_filter_applies_to_every_widget(self):
        f = self.filters(theater_id=self.alpha.pk)
        self.assertEqual(services.summary(f)["range"]["gross"], 1000.0)
        self.assertEqual([t["name"] for t in services.occupancy(f)["theaters"]], ["Alpha"])
        self.assertEqual([m["title"] for m in services.top_movies(f)["by_tickets"]], ["Mosaic"])
        self.assertEqual(services.cancellations(f)["cancelled"], 0)
        self.assertEqual(sum(services.peak_hours(f)["by_hour"]), 2)
        self.assertEqual(services.user_growth(f)["active_bookers"], 2)

    def test_movie_filter(self):
        f = self.filters(movie_id=self.orbit.pk)
        self.assertEqual(services.summary(f)["range"]["net"], 400.0)
        self.assertEqual(services.cancellations(f)["refund_count"], 1)

    def test_each_widget_uses_a_fixed_number_of_queries(self):
        expected = {
            "summary": 1,
            "revenue": 1,
            "bookings": 2,
            "occupancy": 2,
            "movies": 1,
            "theaters": 3,
            "peak": 1,
            "cancellations": 2,
            "users": 3,
        }
        for name, widget in services.WIDGETS.items():
            with self.subTest(name), self.assertNumQueries(expected[name]):
                widget(self.filters())


class FilterFormTests(TestCase):
    def test_default_is_last_30_days(self):
        form = FilterForm({})
        self.assertTrue(form.is_valid())
        f = form.filters()
        self.assertEqual(f.days, 30)
        self.assertEqual(f.granularity, "day")

    def test_presets(self):
        form = FilterForm({"preset": "year", "from": "2020-01-01", "to": "2020-01-02"})
        self.assertTrue(form.is_valid())
        self.assertEqual(form.filters().date_from.month, 1)
        self.assertEqual(form.filters().date_from.day, 1)

    def test_rejects_reversed_and_half_ranges(self):
        self.assertFalse(FilterForm({"from": "2026-06-10", "to": "2026-06-01"}).is_valid())
        self.assertFalse(FilterForm({"from": "2026-06-10"}).is_valid())
        self.assertFalse(FilterForm({"from": "2020-01-01", "to": "2026-01-01"}).is_valid())
        self.assertFalse(FilterForm({"from": "not-a-date", "to": "2026-01-01"}).is_valid())
        self.assertFalse(FilterForm({"theater": "999999"}).is_valid())

    def test_granularity_follows_range_length(self):
        self.assertEqual(auto_granularity(30), "day")
        self.assertEqual(auto_granularity(200), "week")
        self.assertEqual(auto_granularity(500), "month")
