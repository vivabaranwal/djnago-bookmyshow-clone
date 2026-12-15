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

Not started.

### Task 3: Complete Payment Workflow with Booking Management

Not started.

### Task 4: Admin Dashboard with Real-Time Business Insights

Not started.

### Task 5: Movie Discovery with Search, Filters and Recommendations

Not started.

### Task 6: Automated Ticket Generation and Email Confirmation

Not started.
