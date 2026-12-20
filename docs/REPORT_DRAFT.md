# BookMySeat: Real-Time Movie Ticket Booking Platform (Django)

ElevanceSkills Internship Project Report

Author: Viva Baranwal

> Draft. Grown section by section as each task is finished.

## 1. Project summary

BookMySeat is a movie ticket booking website built with Python, Django, Django
REST Framework and PostgreSQL. The internship extends a base project (user
accounts, movie list, showtimes, simple seat booking) with six features:
movie management with trailers and reviews, live seat reservation, online
payments, an analytics dashboard, movie discovery with recommendations, and
automated PDF tickets sent by email.

## 2. Starting point

The base project and the problems found in it are documented in
`docs/PROJECT_AUDIT.md`. In short: the data model treated a showtime as a
theater, seat booking was not safe under concurrent requests, there were no
prices or payments, and database credentials were committed to the
repository. Phase 0 moved all secrets to environment variables and set up
PostgreSQL, Redis and Celery.

## 3. Tasks

### Task 1: Movie Management with Trailer, Reviews and Ratings

**Requirement.** Admins manage movies, genres, languages, cast, theaters and show
schedules. Movies support secure YouTube trailers, multiple posters, age
certification, duration and descriptions. Registered users can rate and review a
movie only after booking and watching it, with an automatic average rating.
Reviews can be edited, reported, and show a verified viewer badge. The movie page
shows similar movies (by genre and language), trending and recently released
movies.

**What I built**

- *Data model.* New models `Genre`, `Language`, `CastMember` (with a `MovieCast`
  through table for character name and order), `MoviePoster` (many per movie),
  `City`, `Theater`, `Screen`, `Show`, and in a new `reviews` app `Review` and
  `ReviewReport`. A purchase-level `Booking` model was added in a new `bookings`
  app because review eligibility depends on confirmed bookings.
- *Migrating the base project.* The old `Theater` model was really a showtime, so
  it was renamed to `Show` in three migrations (schema, data, constraints). Old
  posters became primary `MoviePoster` rows, the comma-separated cast became
  `CastMember` rows, each old theater name became a venue with screens, and the
  old one-row-per-seat bookings were grouped into one booking per user and show.
  A migration test loads old-format rows and checks the result.
- *Admin.* Every model is registered with list columns, filters, search,
  autocomplete, slug prepopulation, inlines (posters and cast on a movie, screens
  on a theater, shows on a screen), read-only rating fields, and actions to
  activate/deactivate movies and to hide a review or dismiss its reports.
- *Show schedules.* A show's end time defaults to start plus the movie duration.
  Overlapping active shows on one screen are rejected in `Show.clean()` and by a
  PostgreSQL exclusion constraint (`btree_gist`, `tstzrange && `), so the rule
  also holds for code that skips validation.
- *Secure trailers.* The validator accepts only `youtube.com/watch`, `youtu.be`,
  `/shorts/` and `/embed/` links over http(s), extracts the 11-character video ID
  with a strict pattern, and rejects other hosts, ports, `user@host` tricks and
  `javascript:` URLs. Only the ID is kept and the page builds the iframe itself
  from `youtube-nocookie.com` with a strict referrer policy, lazy loading and a
  minimal `allow` list.
- *Posters.* JPG/PNG/WebP only, 5 MB maximum, at most one primary per movie
  (partial unique constraint, plus the admin formset and `save()` keep it valid).
- *Reviews.* `reviews/services.py` holds the rules. A review needs a CONFIRMED
  booking for a show of that movie whose end time has passed; the check runs in
  the service, the HTML view and the API serializer. One review per user and
  movie (unique constraint). Only the author can edit, and edits are marked.
  Reports: one per user per review, not on your own review, and the review is
  hidden automatically after 5 open reports (setting `REVIEW_AUTO_HIDE_REPORTS`).
- *Average rating.* `post_save` and `post_delete` signals on `Review` call one
  `UPDATE ... SET average_rating = (SELECT AVG ...), rating_count = (SELECT COUNT ...)`
  over visible reviews, so create, edit, hide, unhide and delete (including admin
  bulk delete) all keep the stored values correct.
- *Movie page.* Poster carousel with thumbnails, trailer, certification badge,
  duration as `2h 15m`, genre and language chips, cast and crew, reviews (10 per
  page, sort by newest/highest/lowest), and three rows: similar (shares a genre
  and a language, ranked by shared genres then rating), trending (confirmed
  bookings in the last 7 days) and recently released (last 30 days). Each row is
  a single annotated query; the page uses a constant number of queries (9 with
  no reviews, 10 with reviews) regardless of how many movies exist.
- *Demo data.* `python manage.py seed_demo` creates 4 cities, 8 theaters, 20
  screens, 18 movies with trailers and generated posters, about 2,000 shows over
  the past week and next two weeks, demo users, bookings and reviews.

**Testing.** 60 automated tests: trailer validation (valid forms and XSS
attempts), poster rules, show overlap (validation and database), review
eligibility (no booking, show not finished, unconfirmed, other movie, finished),
one review per movie, edit permissions, verified badge, average recalculation on
every change, report rules and auto-hide, recommendation queries, constant query
count on the movie page, admin pages, API permissions, and the legacy data
migration.

**Screenshots to capture.** Movie details page (top and recommendation rows),
review form and a verified review, admin movie edit page with poster and cast
inlines, admin reported reviews list.

### Task 2: Smart Seat Reservation with Live Availability

**What was built.** Every screen has a seat grid (`Seat`, with Silver, Gold and
Premium rows and a price multiplier) and every show has one `ShowSeat` row per
seat with status AVAILABLE, RESERVED or BOOKED. The rows are created by a signal
when a show is saved, by `seed_demo`, and by `manage.py backfill_show_seats` for
older shows. A `SeatHold` groups the seats one user picked for one show.

**How reservation works.** All seat changes go through
`bookings/services/seat_service.py`:

- `hold_seats` locks the requested rows with `SELECT ... FOR UPDATE` in primary
  key order inside `transaction.atomic()`. If any seat is booked or held by
  someone else the whole request fails and lists those seats; nothing is
  partly reserved. Seats are held for 120 seconds (`SEAT_HOLD_SECONDS`), at
  most 10 per booking.
- `modify_hold` releases seats the user no longer wants and takes the new ones
  in one transaction with the same locking. Adding seats restarts the
  2 minute timer, but a hold never lives longer than 5 minutes in total
  (`SEAT_HOLD_MAX_SECONDS`), so one user cannot keep seats forever. Removing
  seats does not change the timer.
- `release_hold` frees the seats when the user cancels.
- `release_expired_holds` frees every expired reservation. It runs before every
  availability read and hold attempt, and as a Celery beat task every 30
  seconds, so expiry still works if Celery is down.
- `confirm_hold_as_booked` will be used by the payment step in Task 3.

Lock waits are capped at 5 seconds; a timeout or deadlock becomes a "please try
again" message instead of an error page. The database is the last safety net:
unique `(show, seat)`, one active hold per user and show, and check constraints
that a RESERVED seat has an owner and expiry and a BOOKED seat has a booking.
The `reserved_by` column uses the index Django creates for every foreign key.

**Live seat map.** The seat page polls `/api/shows/<id>/seats/` every 3 seconds,
stops while the tab is hidden and backs off up to 30 seconds on errors. The
response has an ETag, so an unchanged map costs a 304 with no body. Seats are
shown in four states with a legend that does not rely on colour alone
(available outline, solid blue for mine, striped for reserved, crossed out for
booked), each seat has an aria-label, and the grid can be used with the arrow
keys and Enter. After "Proceed" the page shows a 2:00 countdown driven by the
server's `expires_at` (corrected for clock difference), the held seats and a
price breakdown computed on the server. "Change seats" goes back to the map
with the hold kept, and when the timer reaches 0:00 the page says the seats
were released and reloads the map.

**Legacy data.** The old per-show `Seat` and `SeatBooking` tables were moved
into the new ones in a migration (booked seats keep their booking) and then
dropped, together with the old free booking page.

**Concurrency proof.** Tests run on PostgreSQL with real threads
(`TransactionTestCase`): 20 users holding the same 3 seats at once gives exactly
one hold; requests for A1-A3 and A3-A5 at the same time never deadlock and one
of them gets all its seats while the other gets none. Against a running server,
`python manage.py stress_seats --users 50 --seats 5` printed:

```
Show 38: 50 users racing for 5 seats
Responses: {201: 1, 409: 49}
Seats reserved: 5 by 1 hold(s)
PASS: exactly one user got the seats
```

**Screenshots to capture.** Seat map with all four states, the checkout step
with the countdown and price table, the "seats were released" message, and the
stress command output.

### Task 3: Complete Payment Workflow with Booking Management

**Provider.** Razorpay in test mode. The key id, key secret and webhook secret
come from `.env`; only the key id is ever sent to the browser.

**Models.** `Booking` (now linked to its seat hold and storing the seat ids
that were priced), `Payment` (one row per attempt, with order id, Razorpay
payment id as the transaction id, amount, status, failure reason, whether the
signature was verified and a cleaned copy of Razorpay's response without card,
email or phone data), `Refund` and `WebhookEvent`.

**Flow.** All decisions are in `payments/services.py`.

1. After holding seats the user clicks Pay. The server recalculates the total
   from the database, creates or reuses a PENDING booking for the hold, and
   creates a Razorpay order for that amount (in paise, receipt = booking ref).
   The browser opens Razorpay Checkout with only the order id and key id.
2. On success the browser posts the three Razorpay values back. The server
   checks the HMAC signature, then fetches the payment from Razorpay itself and
   checks the order id, amount and currency, capturing it if it is only
   authorized. Only then is the booking confirmed.
3. Confirmation locks the booking row, then the payment row, then the seats.
   If the payment is already recorded as successful it returns the existing
   booking, so the callback, the webhook and the reconcile job can all run for
   the same payment and only one booking and one set of booked seats exist.
4. If the payment arrives after the 2 minute hold ended, the same seats are
   taken again if they are still free. If someone else has them, the booking is
   marked FAILED, a full refund is started and the user is emailed.
5. A failed payment marks the attempt FAILED with the reason. While the hold is
   alive and attempts remain, the user can retry; each retry is a new Razorpay
   order and a new Payment row, up to 3 per booking. When the last attempt
   fails, or the user clicks "Release seats", or the hold expires, the seats go
   back to AVAILABLE and the booking becomes FAILED or EXPIRED.
6. Closing the Razorpay window marks the attempt CANCELLED and shows
   "Retry payment" and "Release seats".
7. The webhook (`/payments/webhook/razorpay/`) checks `X-Razorpay-Signature`
   against the raw body, stores each event once by its event id, and handles
   `payment.captured`, `order.paid`, `payment.failed` and `refund.processed`
   through the same service functions. It is the only view without CSRF.
8. `python manage.py reconcile_payments` (and a Celery beat task every 5
   minutes) asks Razorpay about attempts older than 10 minutes that never
   reported back, and retries refunds that failed.

**Cancellation and refunds.** A confirmed booking can be cancelled from its
page up to 2 hours before the show (`BOOKING_CANCEL_CUTOFF_HOURS`). The seats
are freed and the full amount is refunded through Razorpay's refund API in test
mode. The booking is CANCELLED until Razorpay reports the refund processed, then
REFUNDED. If the refund API call fails the refund is stored as FAILED and
retried by the reconcile job or the "Retry refunds" admin action; refunds are
never marked processed locally.

**History.** The profile links to "My bookings and payments", with a My
Bookings tab (upcoming or past, status badges, seats, show time, total and
booking ref) and a Payment History tab (every attempt with status, transaction
id, amount, date, booking and failure reason), both paginated and filterable by
status. The same data is available read-only from `/api/bookings/` and
`/api/payments/`.

**Tests.** Razorpay is mocked in every test; signatures are real HMACs. Covered:
valid and invalid signatures for callback and webhook, amount tampering,
success, failure, cancel, retry and the 3 attempt limit, the callback twice,
callback plus webhook, the webhook delivered three times, ten threads
confirming the same payment at once, payment after hold expiry (seats free and
seats taken), cancel and refund, refund API failure and retry, reconcile, and
that history pages only show the owner's data.

**Testing payments by hand (for the evaluator).** Use Razorpay test mode. UPI
`success@razorpay` succeeds and `failure@razorpay` fails. Test card numbers are
listed in Razorpay's documentation under "Test Card Details"; any future expiry
date and any CVV work in test mode.

**Screenshots to capture.** Razorpay Checkout over the seat page, the confirmed
booking page, a failed or cancelled payment with the retry buttons, the
Payment History tab, a cancelled booking with its refund, and the Payment and
Webhook event lists in the admin.

### Task 4: Admin Dashboard with Real-Time Business Insights

**Access.** The dashboard is at `/dashboard/`. A permission `analytics.view_dashboard`
(on a table-less helper model) is given to a group "Analytics Admin" created by a
migration. Every page, widget endpoint and CSV export uses `login_required` and
`permission_required(..., raise_exception=True)`: anonymous visitors are sent to the
login page, logged-in users without the permission get 403, and members of the group and
superusers get in. A "Dashboard" link appears in the menu only for them.

**Demo admin for evaluators.** `seed_demo` creates `demo_admin` (a superuser that is
also in "Analytics Admin") with the password from `DEMO_ADMIN_PASSWORD`. This is a
throwaway account used only on the demo deployment.
Username: `demo_admin`. Password: [fill in before submission].

**Metrics.** All computed in PostgreSQL with Django ORM aggregations
(`analytics/services.py`). A booking counts as sold when payment confirmed it; revenue,
booking counts and peak hours use that time. Cancellation always refunds in full, so
refunds are the amounts of sold bookings that were later cancelled, and net = gross -
refunds.

1. Revenue: net, gross and refunds for today, this week, this month and this year, plus
   the selected range against the period of the same length before it, and a gross / net
   / refunds line chart by day, week, month or year.
2. Booking trends: bookings and tickets per period, the growth of each period over the one
   before, and the range against the previous period.
3. Occupancy: booked seats out of all seats for shows starting in the range, per theater,
   with a click-to-expand row per screen, using `Count("id", filter=Q(status="BOOKED"))`.
4. Most booked movies: top 10 by tickets and by revenue (bookings that are still confirmed).
5. Top theaters: top 10 by revenue and by occupancy.
6. Peak booking hours: a weekday × hour heatmap and a bookings-by-hour bar chart (IST).
7. Cancellations and refunds: cancellation count and rate, value of cancelled bookings,
   average hours between booking and cancellation, and refunds by status with amounts.
8. User growth: new users per period, the running total of users, and how many users
   booked in the range. Registrations ignore the theater and movie filters because users
   do not belong to a theater; the booker count respects them.

**Filters.** From and to dates (validated, at most three years, default the last 30 days),
quick ranges (Today, 7 days, 30 days, This month, This year), grouping, theater and movie.
The filters are in the URL, so a filtered view can be bookmarked, and every widget and
export uses the same filter object.

**Real time.** Each widget has its own JSON endpoint and loads on its own with a loading
placeholder. There is a Refresh button and an optional auto-refresh every 30 seconds.
Results are cached for 30 seconds per filter set; the cache is only read after the
permission check.

**CSV exports.** Revenue, bookings, occupancy, movies, cancellations and user growth
reports. They are streamed with `StreamingHttpResponse`, and row-level reports read the
database in chunks of 2,000 rows (`values_list(...).iterator(chunk_size=2000)`). Each file
has a UTF-8 BOM for Excel, a header row, the date range in its name, and text cells that
start with `=`, `+`, `-` or `@` are prefixed with `'` so a spreadsheet cannot run them as
formulas.

**Performance.** `python manage.py seed_bookings --count 100000` builds 15 months of
history (100,000 bookings, 736,440 show seats, payments, refunds, 5,000 users) in separate
inactive "Loadtest Cinema" theaters; `--reset` removes it. `benchmark_dashboard` times every
widget and saves `EXPLAIN (ANALYZE, BUFFERS)`. Two changes mattered:

- the occupancy query was rewritten so PostgreSQL no longer sorts about 570,000 seat rows
  by text columns: 680 ms to 103 ms for a year, and top theaters 931 ms to 152 ms;
- a partial covering index on `Booking.confirmed_at` lets the 30-day widgets read only the
  index (18 times fewer pages for the revenue series).

Indexes were also added on `Booking.created_at` and `auth_user.date_joined`. Every widget
now answers in under 160 ms on 100,000 bookings for both a 30-day range and a full year,
and an 87,000-row CSV streams in 3.6 s with 2.7 MB of memory. Full numbers, plans and
explanations are in `docs/PERFORMANCE.md`.

**Tests.** Access for anonymous users, users without the permission, the group and
superusers on every page, widget and export; every metric checked against a small booking
history worked out by hand (including the theater and movie filters); date validation;
fixed query counts per widget and a query budget per endpoint; caching; CSV headers, BOM,
file name, filters and formula protection; and a smoke test that seeds load data, loads
every widget and resets it.

**Screenshots to capture.** The dashboard with KPI cards and the revenue chart, the
heatmap, the occupancy table with a theater expanded, a filtered view, an exported CSV
opened in a spreadsheet, and the 403 page for a normal user.

### Task 5: Movie Discovery with Search, Filters and Recommendations

**Search.** One search box on `/movies/` looks at titles and descriptions with PostgreSQL
full-text search (`SearchVector`, `websearch` queries, ranked with `SearchRank`), also
matches part of a title, and uses `pg_trgm` trigram word similarity on the title so small
typos still work: "Inseption" finds Inception and "avngers" finds Avengers: Endgame.
Results are sorted by best match while searching.

**Filters.** Genre and language (several at once, with counts next to each option), city,
theater, show date, time slots (morning, afternoon, evening, night) or an exact time range,
release date range and minimum rating. The city, theater and timing filters must all match
the same upcoming show in an open theater. Everything is one django-filter `MovieFilter`
whose `filter_queryset` calls a single `apply()` function, so the page, the live updates
and the `/api/movies/` endpoint always give the same results. Filters are applied with
`EXISTS` subqueries, so a movie with many matching shows is listed once.

**Sorting and pages.** Best match, popularity (confirmed bookings in the last 30 days),
newest, rating, and price low to high or high to low (the cheapest matching show; movies
without shows go last). Every sort ends with the id, so ties keep a fixed order and pages
never repeat a movie. 12, 24 or 48 per page with page links that keep every filter.

**Interface.** A filter sidebar, a count of results, chips for each active filter with a
remove link, Clear all, an empty state that suggests which filters to remove, and the
cheapest ticket price on each card. With JavaScript the results update without reloading
(300 ms debounce on typing, the URL updates and Back works); without it the form submits
normally. The old client-side jQuery filter was removed.

**Recommended for You.** The home page and the movie list show 10 picks with a reason
such as "Because you booked Joker". Each movie the user booked weighs 3 and each of the
last 30 movies they viewed weighs 1; genres, languages and cast members from those movies
get the sum of the weights. Showing or upcoming movies the user has not booked are scored
in the database by those weights plus up to 1 point for rating and up to 1 for trending,
and the top 10 are shown. Users with no history, and empty slots, get trending then
top-rated movies, which is also what anonymous visitors see as "Popular right now".
Views before login are kept in the session and moved to the account at login. Results are
cached for 5 minutes per user and cleared when the user confirms a booking.

**Performance.** With 5,018 movies and 100,000 bookings, the slowest requests went from
380 ms to under 70 ms (`benchmark_discovery`): JIT compilation was turned off for web
queries (it cost about 230 ms per query), search now uses GIN indexes on the search
document and on trigrams of `UPPER(title)`, and a partial index plus an extra bound lets
the popularity count skip old shows. Details and plans are in `docs/PERFORMANCE.md`.

**Tests.** Each filter alone and combined, validation errors, typo search, every sort
including ties, facet counts against real results, page boundaries, no repeated movies
across pages, chip links, the JSON update response, inactive movies never shown, the API
with its page size cap and errors, a fixed number of queries whatever the page size,
recommendation scores and reasons worked out by hand, cold start, caching and its reset,
view tracking with the 30-movie limit, and moving anonymous views to the account on login.

**Screenshots to capture.** Search with a typo, the sidebar with several filters and the
chips, an empty result with suggestions, sorting by price, page 2 of a filtered list, the
home page logged in with reasons, and `/api/movies/?genre=action` in the browser.

### Task 6: Automated Ticket Generation and Email Confirmation

**PDF ticket.** Drawn with ReportLab on one A4 page (`tickets/pdf.py`): a brand header,
a bordered ticket with the poster thumbnail, movie title, certification, language and
duration, theater name and address, screen, show date and time, the seats grouped by
category (for example "Gold: F7, F8, F9"), booking ID, Razorpay payment reference, amount
paid, the customer's name and the issue time, then a perforated divider, a stub with the
QR code, and a terms line. The canvas is built with `invariant=1` and the issue time is
stored, so rebuilding a ticket gives exactly the same file.

**QR code.** It holds only a link, `SITE_URL/tickets/verify/<booking ref>/<signature>/`,
where the signature is an HMAC of the booking reference made with Django's `Signer` and
the secret key. No personal data is in it. The public page shows VALID, INVALID (bad or
changed signature), ALREADY USED or CANCELLED, with the movie, show, theater and seats but
not the customer. Staff see a "Mark as used" button that sets `Booking.checked_in_at`
under a row lock, so a ticket can only be checked in once.

**Storage.** A `Ticket` row per booking keeps the PDF (`pdf_file`), `generated_at`,
`email_status`, `email_attempts`, `last_error` and `sent_at`. The PDF is stored in the
database rather than the media bucket because the bucket is public and a ticket holds
personal details; each file is about 20 to 40 KB.

**Email with Celery.** When `confirm_payment` confirms a booking it marks the ticket email
PENDING in the same transaction, and after commit queues a chain:
`generate_ticket_pdf` then `send_ticket_email`. The email is HTML plus plain text, with
the subject "Your ticket for <movie> | <booking ref>", a summary, links to the booking and
the download, and the PDF attached. The booking never waits for email:

- queueing happens after the commit and is wrapped so any broker error is logged, not
  raised; with Redis stopped, confirmation still succeeds, and the queue attempt gives up
  after about 2 seconds (Celery task results are turned off, which removed a hang on the
  result backend found while testing this);
- `send_ticket_email` retries automatically on SMTP and connection errors
  (`autoretry_for`, exponential backoff with jitter up to 10 minutes, 5 retries,
  `acks_late`), records each attempt and error, and marks the email FAILED after the
  last retry;
- it is idempotent: it locks the Ticket row and does nothing if the email was already
  sent, so retries, duplicates and the sweep can never send twice;
- a Celery beat task every 5 minutes queues again any ticket email still PENDING or
  FAILED for a booking confirmed in the last 24 hours, so nothing is lost if Redis or the
  worker was down;
- the admin has a "Resend ticket email" action, and cancelling a booking sends a short
  cancellation email.

Development uses the console email backend; production uses Gmail SMTP with an app
password (steps in `docs/DEPLOYMENT.md`).

**Download.** "Download Ticket (PDF)" is on every confirmed booking in My Bookings and on
the booking page (`/bookings/<ref>/ticket.pdf`). Only the owner or staff can download it,
other users get 404 so they cannot tell the booking exists, anonymous users are sent to
login, and a missing file is rebuilt on the spot.

**Tests.** The PDF text (read with pypdf) contains the booking ID, payment reference,
movie, theater, seats and amount; the QR code image is decoded with zxing-cpp and equals
the signed verification URL; changed signatures are rejected; rebuilding gives the same
bytes. With eager Celery: one email with the PDF attached; two SMTP failures then success;
FAILED after the last retry; confirmation still succeeds when sending raises and when the
broker is down; no second email on a repeated task; the sweep sends leftovers and skips
recent, old and exhausted ones; resend; the cancellation email; download permissions; and
the verification and check-in states. I also checked the real path by hand with a Celery
worker on Redis (the chain ran and the console showed the email with the PDF attached) and
with Redis stopped.

**Screenshots to capture.** A ticket PDF, the email in Gmail with the attachment, the
verification page for a valid ticket, the same page after check-in (ALREADY USED), the
Download button in My Bookings, and the Tickets list in the admin with the resend action.
