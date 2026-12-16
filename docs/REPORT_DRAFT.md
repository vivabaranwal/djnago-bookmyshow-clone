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

Not started.

### Task 5: Movie Discovery with Search, Filters and Recommendations

Not started.

### Task 6: Automated Ticket Generation and Email Confirmation

Not started.
