# BookMySeat

A movie ticket booking website built with Django, Django REST Framework, PostgreSQL,
Redis and Celery. Users browse and search movies, pick seats on a live seat map, pay
with Razorpay (test mode), and receive a PDF ticket with a QR code by email. Admins get
a reporting dashboard.

Built during the ElevanceSkills internship on top of a basic Django booking project
(forked from `BitHeadmr/djnago-bookmyshow-clone`).

- Live demo: https://bookmyseat-mv45.onrender.com (free hosting: the first request after
  a quiet period can take up to a minute while the server wakes up)
- Demo accounts: `demo_user` (customer) and `demo_admin` (staff, dashboard access). The
  passwords are given in the submitted project report, not in this repository.
- Test payments: in the Razorpay window choose Netbanking, pick any bank and click
  "Success" on the test bank page ("Failure" shows a failed payment). Pay within the
  2 minute seat hold. Razorpay is in test mode, so no real money moves.

## Features

| Task | What it adds |
|---|---|
| 1. Movie management | Genres, languages, cast, several posters per movie, YouTube trailers (stored as video IDs and embedded privately), reviews only from people who watched the movie, verified badges, reporting and auto-hiding of abusive reviews, ratings kept up to date |
| 2. Seat reservation | Seat map per show with Silver, Gold and Premium rows; seats are held for 2 minutes under row locks, live updates every 3 seconds, expired holds released automatically |
| 3. Payments | Razorpay test mode: orders created from the server-side total, signature and API checks, webhooks, retries, cancellation with automatic refunds, booking and payment history |
| 4. Admin dashboard | Revenue, booking trends, occupancy, top movies and theaters, peak hours heatmap, cancellations and user growth, with date, theater and movie filters and streamed CSV exports |
| 5. Movie discovery | Full-text and typo-tolerant search, filters for genre, language, city, theater, show time, release date and rating, six sort orders, live results without reloading, and "Recommended for You" with a reason for each pick |
| 6. Tickets | PDF ticket with a signed QR code, emailed in the background by Celery with automatic retries, downloadable from booking history, and a verification page where staff check tickets in |

Screenshots of each feature are in the project report.

## Architecture

```mermaid
flowchart LR
    Browser -->|HTTPS| Web[Django + gunicorn<br/>WhiteNoise static files]
    Web --> DB[(PostgreSQL 16)]
    Web -->|queue tasks| Redis[(Redis 7)]
    Redis --> Worker[Celery worker + beat]
    Worker --> DB
    Worker -->|ticket email| SMTP[Gmail SMTP]
    Web -->|orders, payments, refunds| Razorpay[Razorpay test API]
    Razorpay -->|webhooks| Web
    Web -->|posters| Storage[(Supabase Storage, S3 API)]
```

On Render's free plan the Celery worker and beat run inside the web container
(`scripts/start-web.sh`); on a paid plan they become a separate service.

| Django app | Responsibility |
|---|---|
| `users` | registration, login, profile, home page |
| `movies` | movies, theaters, screens, shows, discovery, recommendations, `/api/movies/` |
| `reviews` | reviews, reports and moderation |
| `bookings` | seats, holds, the seat map API, booking history |
| `payments` | Razorpay orders, verification, webhooks, refunds, reconciliation |
| `analytics` | admin dashboard, widgets and CSV exports |
| `tickets` | PDF tickets, emails, QR verification and check-in |

## Run it locally in 5 steps

Needs Python 3.12 or newer and Docker Desktop.

1. Clone and create a virtual environment:
   ```bash
   git clone https://github.com/vivabaranwal/djnago-bookmyshow-clone.git
   cd djnago-bookmyshow-clone
   python -m venv .venv
   .venv\Scripts\activate          # macOS/Linux: source .venv/bin/activate
   pip install -r requirements-dev.txt
   ```
2. Start PostgreSQL (port 5433) and Redis (port 6379): `docker compose up -d --wait`
3. Copy `.env.example` to `.env`. It works as it is for local use; add Razorpay test keys
   to try payments.
4. Create the tables and demo data:
   ```bash
   python manage.py migrate
   python manage.py seed_demo
   ```
   `seed_demo` prints the demo passwords unless you set them in `.env`.
5. Run the site and, in a second terminal, the Celery worker:
   ```bash
   python manage.py runserver
   celery -A bookmyseat worker --beat -P solo -l info    # -P solo is needed on Windows
   ```
   Open http://127.0.0.1:8000. Emails are printed in the worker terminal until SMTP is set.

## Environment variables

| Name | Needed | Purpose |
|---|---|---|
| `DJANGO_SECRET_KEY` | yes | Django secret key |
| `DJANGO_DEBUG` | yes | `True` locally, `False` in production |
| `DJANGO_ALLOWED_HOSTS`, `DJANGO_CSRF_TRUSTED_ORIGINS` | yes | host names the site answers on |
| `SITE_URL` | yes | public URL used in emails and ticket QR codes |
| `DATABASE_URL` | yes | PostgreSQL connection string (PostgreSQL only: row locks, exclusion constraints, full-text search) |
| `CELERY_BROKER_URL`, `CELERY_RESULT_BACKEND` | yes | Redis URLs |
| `RAZORPAY_KEY_ID`, `RAZORPAY_KEY_SECRET`, `RAZORPAY_WEBHOOK_SECRET` | for payments | Razorpay test mode keys |
| `EMAIL_BACKEND`, `EMAIL_HOST`, `EMAIL_PORT`, `EMAIL_USE_TLS`, `EMAIL_HOST_USER`, `EMAIL_HOST_PASSWORD`, `DEFAULT_FROM_EMAIL` | for real emails | SMTP; a Gmail app password works |
| `AWS_*`, `MEDIA_URL` | production | S3-compatible poster storage (Supabase) |
| `DEMO_ADMIN_PASSWORD`, `DEMO_USER_PASSWORD` | optional | fixed passwords for the demo accounts |
| `BOOKING_CANCEL_CUTOFF_HOURS` | optional | default 2 |

The full list with deployment notes is in [docs/DEPLOYMENT.md](docs/DEPLOYMENT.md).

## Tests, data and benchmarks

```bash
python manage.py test                      # 260 tests; Celery runs inline, no worker needed
ruff check . && ruff format --check .      # lint and formatting
coverage run manage.py test && coverage report
python manage.py seed_bookings --count 100000      # booking history for the dashboard
python manage.py seed_bookings --movies 5000 --count 0   # a larger catalogue
python manage.py stress_seats --users 50 --seats 5       # 50 users racing for the same seats
python manage.py benchmark_dashboard       # dashboard query timings
python manage.py benchmark_discovery       # search and filter timings
```

`seed_bookings --reset` removes the generated data again.

## Design decisions

**Seat locking.** Holding seats runs in one transaction that locks the requested seat rows
with `SELECT ... FOR UPDATE` in a fixed order (so two users cannot deadlock), checks they
are all free, and reserves them all or none. Holds expire after 2 minutes; expired holds
are released on every read and by a Celery beat task, so the site stays correct even if
Celery is down. `stress_seats` sends 50 concurrent users at the same seats and exactly one
gets them.

**Payment idempotency.** The browser only reports what happened. The server checks the
Razorpay signature, then fetches the payment from Razorpay before confirming. Confirmation
locks the booking and payment rows and does nothing if the payment was already processed,
so the browser callback, the webhook and the reconcile job can all arrive for the same
payment and only one booking is ever confirmed. Money that cannot become a booking (seats
lost after the hold expired, or a second payment) is refunded automatically.

**Recommendations.** Each movie the user booked weighs 3 and each recently viewed movie
weighs 1. Genres, languages and cast members from those movies collect the weights, and
upcoming movies are scored in one database query by the weights they match, plus up to
one point each for rating and for recent bookings. New users get trending and top-rated
movies. Each pick says why it was chosen.

**Ticket emails never block a booking.** The email is queued after the booking commits,
and a broker error is logged instead of raised. The send task retries with backoff, never
sends twice, and a sweep every 5 minutes resends anything that was missed.

**Performance.** Measured before and after on 100,000 bookings and 5,000 movies; every
dashboard widget answers in under 160 ms and every discovery request in under 70 ms. See
[docs/PERFORMANCE.md](docs/PERFORMANCE.md) for the plans and the indexes that made the
difference.

## Documentation

| File | Contents |
|---|---|
| [docs/PROJECT_AUDIT.md](docs/PROJECT_AUDIT.md) | the starting project and its problems |
| [docs/API_AND_ROUTES.md](docs/API_AND_ROUTES.md) | every page and API endpoint |
| [docs/DEPLOYMENT.md](docs/DEPLOYMENT.md) | Neon, Supabase, Render, Razorpay and Gmail setup |
| [docs/PERFORMANCE.md](docs/PERFORMANCE.md) | benchmarks and query plans |
| [docs/REPORT_DRAFT.md](docs/REPORT_DRAFT.md) | the project report |
| [docs/DAILY_REPORTS.md](docs/DAILY_REPORTS.md) | daily progress notes |

## Tech stack

Python 3.13, Django 5.2, Django REST Framework, django-filter, PostgreSQL 16 (pg_trgm,
full-text search, exclusion constraints), Redis 7, Celery 5 with django-celery-beat,
Razorpay, ReportLab and qrcode, WhiteNoise, gunicorn, django-storages, Bootstrap 4,
Chart.js. Hosted on Render with Neon PostgreSQL and Supabase Storage.

## Security

Secrets come from environment variables and `.env` is not tracked. The original base
project committed a database URL and a dev secret key in its first commits (2024, before
this fork); they were removed from the code in commit `ce6fb26` and are not used by this
deployment. See section 8 of the report.

## License

MIT, see [LICENSE](LICENSE). The original base project had no license.
