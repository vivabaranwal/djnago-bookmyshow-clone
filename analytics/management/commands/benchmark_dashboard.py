import statistics
import time
import tracemalloc
from datetime import timedelta
from pathlib import Path

from django.core.management.base import BaseCommand
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.utils import timezone

from analytics import exports, services
from analytics.filters import Filters, auto_granularity


class Command(BaseCommand):
    help = "Time every dashboard widget (no cache) and optionally save EXPLAIN ANALYZE plans."

    def add_arguments(self, parser):
        parser.add_argument("--days", type=int, nargs="+", default=[30, 365])
        parser.add_argument("--runs", type=int, default=5)
        parser.add_argument("--explain", help="Write EXPLAIN (ANALYZE, BUFFERS) output here")

    def handle(self, *args, **options):
        today = timezone.localdate()
        plans = []
        self.stdout.write("| Range | Widget | Median ms | Queries |")
        self.stdout.write("|---|---|---|---|")
        for days in options["days"]:
            f = Filters(today - timedelta(days=days - 1), today, auto_granularity(days))
            for name, widget in services.WIDGETS.items():
                widget(f)  # warm up connection and caches of the database itself
                timings = []
                for _ in range(options["runs"]):
                    with CaptureQueriesContext(connection) as ctx:
                        started = time.perf_counter()
                        widget(f)
                        timings.append((time.perf_counter() - started) * 1000)
                ms = statistics.median(timings)
                self.stdout.write(f"| {days} d | {name} | {ms:.1f} | {len(ctx)} |")
                if options["explain"]:
                    for query in ctx.captured_queries:
                        plans.append((f"{days} d / {name}", query["sql"], self.explain(query)))
            self.stdout.write(self.export_line(days, f))

        if options["explain"]:
            out = Path(options["explain"])
            out.write_text(
                "\n\n".join(f"### {label}\n{sql}\n\n{plan}" for label, sql, plan in plans),
                encoding="utf-8",
            )
            self.stdout.write(f"Plans written to {out}")

    def explain(self, query):
        with connection.cursor() as cursor:
            cursor.execute("EXPLAIN (ANALYZE, BUFFERS) " + query["sql"])
            return "\n".join(row[0] for row in cursor.fetchall())

    def export_line(self, days, f):
        """Stream the biggest report fully: once for time, once for peak Python memory
        (memory tracing slows Python down, so the two are measured separately)."""
        started = time.perf_counter()
        rows = sum(1 for _ in exports.export("bookings", f).streaming_content) - 2
        ms = (time.perf_counter() - started) * 1000
        tracemalloc.start()
        for _ in exports.export("bookings", f).streaming_content:
            pass
        peak = tracemalloc.get_traced_memory()[1] / 1024 / 1024
        tracemalloc.stop()
        label = f"bookings CSV ({rows} rows)"
        return f"| {days} d | {label} | {ms:.0f} | peak {peak:.1f} MB |"
