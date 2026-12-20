# Daily Reports

## 15 Dec 2026: Phase 0, audit and environment

- I audited the base BookMySeat project and documented its models, routes, booking flow and gaps in `docs/PROJECT_AUDIT.md`.
- I found and removed a hardcoded database password and Django secret key from the settings, and stopped tracking the committed SQLite database.
- I moved the project to Django 5.2 LTS with environment-based settings, PostgreSQL 16 and Redis 7 (via Docker), and wired up Celery.
- I smoke-tested the existing pages and recorded three crashes (two in seat booking, one in password reset) to fix during the tasks.
- Next: Task 1, the movie management module with trailers, reviews and ratings.

## 15 Dec 2026: Task 1, movie management, trailers, reviews and ratings

- I added genres, languages, cast, multiple posters, cities, theaters, screens and shows, and migrated the old showtime-as-theater data without losing rows (tested with a migration test).
- Shows on the same screen cannot overlap; this is checked in validation and enforced by a PostgreSQL exclusion constraint.
- Trailers accept only YouTube links; I store just the video ID and embed it through youtube-nocookie, with tests for XSS-style inputs.
- Users can review a movie only after a confirmed booking for a show that has ended; reviews get a verified badge, can be edited and reported, and are auto-hidden after 5 open reports. The average rating is recalculated in one UPDATE on every change.
- The movie page shows the poster gallery, trailer, cast, paginated reviews and similar, trending and recent rows, with a constant 9-10 queries. 60 tests pass.

## 15 Dec 2026: Task 2, seat reservation with live availability

- I added seat grids per screen with Silver, Gold and Premium rows, and one seat row per show, created automatically; old seat data was migrated and the old tables dropped.
- Holding seats locks them with SELECT FOR UPDATE in a fixed order inside a transaction, all or nothing, for 2 minutes; adding seats restarts the timer up to a 5 minute cap.
- Expired holds are released on every read and by a Celery beat task every 30 seconds.
- The seat map polls every 3 seconds with ETags, shows available, mine, reserved and booked seats with a legend that is not colour-only, works with the keyboard and has a server-driven countdown.
- Concurrency tests with real threads and a 50-user stress command against the running server both show exactly one user getting the seats. 85 tests pass.

## 16 Dec 2026: Task 3, payments with Razorpay and booking history

- I added Razorpay test mode payments: the server creates the order from the database total, checks the payment signature and then fetches the payment from Razorpay before confirming the booking.
- Confirmation locks the booking and payment rows and is idempotent, so the browser callback, webhook and reconcile job can never create a second booking.
- Failed and cancelled payments can be retried up to 3 times; after the last failure, a release or hold expiry the seats are freed. Payments that arrive after the seats are lost are refunded automatically.
- The webhook verifies the HMAC on the raw body and stores each event once; a reconcile command and Celery task check unfinished payments every 5 minutes.
- Users can see and filter their bookings and every payment attempt, and cancel a booking up to 2 hours before the show for a full refund. 136 tests pass.

## 19 Dec 2026: Task 4, admin dashboard

- I built an admin dashboard at /dashboard/ with revenue, booking trends, occupancy per theater and screen, top movies and theaters, peak hours, cancellations and refunds, and user growth.
- Only users with the analytics.view_dashboard permission (the "Analytics Admin" group) or superusers can open it; others get 403 and anonymous users are sent to login.
- Every widget loads separately from its own JSON endpoint, shares the same date, theater and movie filters, and can be exported as a streamed CSV.
- I generated 100,000 bookings and measured each widget before and after: rewriting the occupancy query and adding a covering index brought the slowest widget from 931 ms to 152 ms. Everything is under 160 ms.

## 19 Dec 2026: Task 5, movie discovery and recommendations

- I rebuilt the movie list with one search box that uses PostgreSQL full-text search and trigram matching, so typos like "Inseption" still find the movie.
- I added filters for genre, language, city, theater, show date and time, release date and rating, with counts, removable chips, six sort orders and pages of 12, 24 or 48. Results update without a reload and the page still works without JavaScript.
- The same filters power a new /api/movies/ endpoint.
- I added "Recommended for You", based on the user's bookings and recently viewed movies, with a reason for each pick and popular movies for new or anonymous users.
- I generated 5,000 movies and measured before and after: turning off JIT, adding GIN search indexes and an index for popularity brought the slowest request from 380 ms to under 70 ms. 234 tests pass.

## 20 Dec 2026: Task 6, PDF tickets and confirmation emails

- I added a PDF ticket for every confirmed booking with the movie, theater, screen, show time, seats, booking ID, payment reference and a QR code that opens a signed verification page.
- Staff can check a ticket in from that page once; the page shows valid, invalid, already used or cancelled without any customer details.
- After payment the ticket is generated and emailed by Celery in the background, with automatic retries, a FAILED status after the last retry, a resend action in the admin and a sweep task that catches anything missed while Redis or the worker was down.
- Users can download their tickets from My Bookings. Only the owner or staff can.
- While testing with Redis stopped I found that queueing a task hung on the result backend; turning off task results and adding short timeouts fixed it. 260 tests pass.


## 21 Dec 2026: Phase 7, integration and submission readiness

- I ran the whole flow end to end on the local server with 100,000 bookings: register, search, movie page, seat hold, Razorpay test order, signed payment webhook (sent twice, confirmed once), ticket email and PDF, QR verification, history, a review after the show, and the dashboard with CSV exports.
- Coverage is 83% overall and 92% to 99% on the service modules. ruff lint and format pass, and check --deploy reports no issues.
- I removed an unused form, formatted the last base files, and wrote the README and an MIT license.
- I finished the report with the official requirements, database changes, challenges, the concurrency and payment proofs, the performance tables, the security note and limitations.
- The live database has 20,000 generated bookings for the dashboard.
