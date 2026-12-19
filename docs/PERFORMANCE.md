# Performance

Task 4 (admin dashboard) is below. Task 5 (movie discovery) will be added when it is built.

## Task 4: admin dashboard

### Setup

- Data from `python manage.py seed_bookings --count 100000`. It created 100,000 bookings
  over 15 months (plus about 30 demo bookings), 4,107 shows, 736,440 show seats,
  100,029 payments, 6,462 refunds and 5,000 users. 14.5% of the generated bookings are
  cancelled or refunded, 5% failed and 3% expired. Bookings get busier towards the end
  of the period, on weekends and in the evening.
- PostgreSQL 16 in Docker on a Windows 11 laptop. Both runs used warm caches.
- `python manage.py benchmark_dashboard --explain plans.txt` calls each widget function
  directly, without the 30-second cache. It runs each widget once to warm up and then
  5 times, and reports the median time and the number of queries. It also saves
  `EXPLAIN (ANALYZE, BUFFERS)` for every query. The ranges are the default 30 days and a
  full year.

### Results

"Before" is the first working version, before any of the changes below. "After" is the
version committed in Task 4. Times are in milliseconds.

| Widget | Range | Before ms | After ms | Before queries | After queries | What changed |
|---|---|---|---|---|---|---|
| summary (KPI cards) | 30 d | 49.7 | 32.4 | 1 | 1 | covering index (partly used) |
| revenue series | 30 d | 17.1 | 6.9 | 1 | 1 | covering index |
| booking trends | 30 d | 26.9 | 16.8 | 2 | 2 | covering index |
| occupancy | 30 d | 145.1 | 55.2 | 1 | 2 | query rewrite |
| top movies | 30 d | 13.3 | 9.7 | 1 | 1 | covering index |
| top theaters | 30 d | 130.3 | 71.2 | 2 | 3 | query rewrite |
| peak hours | 30 d | 14.6 | 10.5 | 1 | 1 | covering index |
| cancellations | 30 d | 31.3 | 27.8 | 2 | 2 | covering index |
| user growth | 30 d | 14.1 | 6.9 | 3 | 3 | `date_joined` index, covering index |
| summary | 365 d | 54.0 | 43.9 | 1 | 1 | none (scans most of the table) |
| revenue series | 365 d | 62.5 | 65.0 | 1 | 1 | none (sequential scan is right here) |
| booking trends | 365 d | 73.0 | 87.2 | 2 | 2 | none |
| occupancy | 365 d | 680.1 | 103.4 | 1 | 2 | query rewrite |
| top movies | 365 d | 35.5 | 35.7 | 1 | 1 | none |
| top theaters | 365 d | 931.0 | 152.4 | 2 | 3 | query rewrite |
| peak hours | 365 d | 119.8 | 140.1 | 1 | 1 | none |
| cancellations | 365 d | 57.8 | 44.5 | 2 | 2 | none |
| user growth | 365 d | 54.4 | 48.8 | 3 | 3 | none |

Every widget now answers in under 160 ms, and the 300 ms target is met for both ranges.
The 365-day differences of up to about 20 ms in either direction are run-to-run noise:
those queries run the same plan before and after.

In the browser a widget usually costs even less, because results are cached for 30
seconds per filter combination.

### CSV export

| Report | Rows | Time | Peak Python memory |
|---|---|---|---|
| bookings, 30 days | 8,308 | 0.36 s | 2.7 MB |
| bookings, 365 days | 86,909 | 3.6 s | 2.7 MB |

The export reads rows with `.values_list(...).iterator(chunk_size=2000)` and writes
them through `StreamingHttpResponse`. Memory stays the same with ten times the rows.
The first benchmark run reported 134 s for the yearly export. That was a measuring
mistake, not a slow export: Python's memory tracer was switched on while timing, and it
slows every allocation down. Time and memory are now measured in separate passes.

### What was changed and why it is faster

### 1. Occupancy: stop sorting 570,000 rows by text columns (680 ms to 103 ms)

The first version counted seats in one query. It grouped show seats by screen id, screen
name, theater id and theater name, and also counted distinct shows:

```python
ShowSeat.objects.filter(show__start_time__range...)
    .values("show__screen_id", "show__screen__name", "show__screen__theater_id", ...)
    .annotate(shows=Count("show_id", distinct=True), seats=Count("id"),
              booked=Count("id", filter=Q(status="BOOKED")))
```

`COUNT(DISTINCT ...)` cannot use a hash aggregate, so PostgreSQL had to sort every
matching seat row (about 570,000 for a year; the plan shows 190,240 per worker × 3)
by those text columns. The sort was too big for memory and spilled
about 26 MB to disk:

```
GroupAggregate (actual time=145.795..769.375 rows=36)
  -> Incremental Sort (rows=190240 loops=3)
       -> Sort  Sort Method: external merge  Disk: 10400kB
            -> Hash Join -> Parallel Seq Scan on bookings_showseat (rows=245480 loops=3)
Execution Time: 771.226 ms
```

The new version splits the work in two:

- Show counts and names come from the show table, which has about 4,800 shows a year
  (3 ms).
- The seat query groups by screen id only, with the same conditional
  `Count(..., filter=Q(status="BOOKED"))`. PostgreSQL can then use a parallel hash
  aggregate and never sorts the seat rows:

```
Finalize GroupAggregate (actual time=110.933..113.707 rows=36)
  -> Sort (rows=36)
       -> Partial HashAggregate (rows=36)
            -> Hash Join -> Parallel Seq Scan on bookings_showseat (rows=245480 loops=3)
Execution Time: 113.748 ms
```

It costs one more query, but the database does about 7 times less work. The top
theaters widget reuses the occupancy query, so it gets faster in the same way.

### 2. A partial covering index for sold bookings

```python
models.Index(
    fields=["confirmed_at"],
    include=["status", "total_amount", "show", "user", "seat_ids", "cancelled_at"],
    condition=Q(confirmed_at__isnull=False),
    name="booking_sold_covering_idx",
)
```

Every booking widget filters on `confirmed_at`, the time payment confirmed the booking.
The existing `(status, confirmed_at)` index did not help, because the widgets ask for
every status in a time range, and `status` is the first column of that index.

The new index:
- only contains sold bookings (`WHERE confirmed_at IS NOT NULL`), so failed and
  expired attempts never take up space in it
- includes every column the widgets read, so PostgreSQL answers from the index alone
  ("Index Only Scan ... Heap Fetches: 0")

For the 30-day revenue series:

```
before: Seq Scan on bookings_booking (rows=7672)      Buffers: shared hit=1847
after:  Index Only Scan using booking_sold_covering_idx
        (rows=7672) Heap Fetches: 0                   Buffers: shared hit=103
```

That is 18 times fewer pages read. The gap grows with the table: a sequential scan
reads every booking ever made, while the index scan reads only the requested range.

For a full year the planner still prefers a sequential scan, and that is correct. The
range then covers about 80% of all bookings, and reading the whole table in order is
cheaper than walking most of an index. So the one-year numbers did not improve, and
they were already well under target.

### 3. Other indexes

- `Booking(created_at)` (`booking_created_idx`): the bookings CSV report lists bookings
  by creation time, including failed and expired ones.
- `auth_user(date_joined)` (`user_date_joined_idx`): the user growth widget counts
  users who joined before and inside the range. Those two queries now use "Index Only
  Scan using user_date_joined_idx" instead of "Seq Scan on auth_user" (0.6 ms to 0.5 ms
  and 0.5 ms to 0.25 ms; small now, but they grow with the user table). The widget's
  third query, active bookers, moved to the covering booking index: 7.1 ms to 2.3 ms. `auth_user` belongs to Django, so this index is
  created with plain SQL in `analytics/migrations/0002_user_date_joined_index.py`.
- These indexes already existed and are used as they are: `Show(start_time)` (shows in
  range for occupancy), `ShowSeat(show, status)`, and the foreign key indexes for the
  refund joins.

### 4. Things that were right from the start

- Everything is aggregated in the database (`Sum`, `Count(..., filter=...)`,
  `Trunc*`, `ExtractHour`, `ExtractIsoWeekDay`, `Avg` of a duration). Python only
  touches the grouped rows: at most a few hundred periods, theaters or movies.
- One query per question:
  - All four calendar-period KPI cards and the range/previous-period comparison come
    from a single query with conditional aggregates.
  - Revenue, gross and refunds per period come from one grouped query.
  - The weekday × hour heatmap is one grouped query.
- No query runs per row: there are no N+1 queries. The fixed query count per widget is
  checked by `test_each_widget_uses_a_fixed_number_of_queries`.
- Widget results are cached for 30 seconds (`DASHBOARD_CACHE_SECONDS`). The cache key
  includes every filter value. The cache is only read after the permission check, and
  every admin sees the same numbers, so one entry is safe to share between them.

### Limits

- The 365-day widgets scan most of the booking table, so their time grows with the
  table. At around a million bookings the next steps would be:
  - a daily summary table (bookings, tickets, revenue and refunds per show per day)
    kept up to date by a Celery task
  - BRIN or partitioned storage by month
- The local cache is per process. With several web processes each has its own copy, so
  two refreshes within 30 seconds can come from different copies. The numbers are never
  more than 30 seconds old.
- All timings are from a laptop. The free Render web service and Neon database are
  slower, and Neon pauses when idle, so the first dashboard load after a pause takes
  longer.
