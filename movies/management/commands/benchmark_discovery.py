import statistics
import time
from pathlib import Path

from django.core.management.base import BaseCommand
from django.db import connection
from django.http import QueryDict
from django.test.utils import CaptureQueriesContext

from movies.discovery import MovieFilter, apply, facet_counts
from movies.models import Movie

SCENARIOS = {
    "default list (popularity)": "",
    "search with a typo": "q=Inseption",
    "search a common word": "q=river",
    "genre + language, by rating": "genre=action&genre=drama&language=hi&sort=rating",
    "city + evening, cheapest first": "city=mumbai&time_slot=evening&sort=price_low",
    "released in 2025, newest": "release_from=2025-01-01&release_to=2025-12-31&sort=newest",
    "page 50, newest": "sort=newest&page=50",
}


class Command(BaseCommand):
    help = "Time the movie list (count, one page and facet counts) for typical filters."

    def add_arguments(self, parser):
        parser.add_argument("--runs", type=int, default=5)
        parser.add_argument("--explain", help="Write EXPLAIN (ANALYZE, BUFFERS) output here")

    def handle(self, *args, **options):
        total = Movie.objects.filter(is_active=True).count()
        self.stdout.write(f"Active movies: {total}\n")
        self.stdout.write("| Scenario | Results | Median ms | Queries |")
        self.stdout.write("|---|---|---|---|")
        plans = []
        for label, query in SCENARIOS.items():
            params = QueryDict(query)
            filterset = MovieFilter(params, queryset=Movie.objects.all())
            filterset.is_valid()
            data = filterset.form.cleaned_data
            page = int(params.get("page", 1))
            self.run(data, page)  # warm up
            timings = []
            for _ in range(options["runs"]):
                with CaptureQueriesContext(connection) as ctx:
                    started = time.perf_counter()
                    count = self.run(data, page)
                    timings.append((time.perf_counter() - started) * 1000)
            ms = statistics.median(timings)
            self.stdout.write(f"| {label} | {count} | {ms:.1f} | {len(ctx)} |")
            if options["explain"]:
                for q in ctx.captured_queries:
                    with connection.cursor() as cursor:
                        cursor.execute("EXPLAIN (ANALYZE, BUFFERS) " + q["sql"])
                        plan = "\n".join(row[0] for row in cursor.fetchall())
                    plans.append(f"### {label}\n{q['sql']}\n\n{plan}")
        if options["explain"]:
            Path(options["explain"]).write_text("\n\n".join(plans), encoding="utf-8")
            self.stdout.write(f"Plans written to {options['explain']}")

    def run(self, data, page, size=12):
        movies = apply(Movie.objects.all(), data)
        count = movies.count()
        list(movies[(page - 1) * size : page * size])
        facet_counts(data)
        return count
