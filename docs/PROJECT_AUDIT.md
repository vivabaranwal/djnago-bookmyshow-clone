# Project Audit (Phase 0)

Audit date: 15 Dec 2026. Branch: `internship/final`, based on `main` at `b7d8bbe`.

This document records the state of the base project **before** any internship
feature work, so every later change can be traced back to a known starting point.

## 1. Summary

The base project is a small server-rendered Django site called **BookMySeat**:
users can register, log in, list movies, search movies by name, see showtimes
for a movie, tick seats, and see their bookings on a profile page. There is no
API, no payment, no pricing, no reviews, no admin customisation, and no tests.

The biggest problems found are:

1. **Secrets committed to the public repository.** `bookmyseat/settings.py`
   hardcoded a full PostgreSQL connection URL with password (a Render-hosted
   database) and the Django `SECRET_KEY`. `db.sqlite3` (including a user
   password hash and sessions) was also committed. All three remain in git
   history.
2. **The data model does not match the domain.** The model called `Theater` is
   really a single *showtime* (name + movie + time); there are no venues,
   screens, cities, prices or seat categories.
3. **Seat booking is neither atomic nor safe under concurrency**, and two error
   paths crash with `NameError`.

## 2. Environment found

| Item | Found |
|---|---|
| Django | `requirements.txt` pinned **3.2.19**, but the migration and settings header say **5.1.1**; inconsistent |
| Python | Committed `.pyc` files are CPython 3.10; `vercel.json` targets Python 3.9 |
| Database | `settings.py` defined SQLite, then immediately overwrote it with a hardcoded remote PostgreSQL URL |
| Deploy target | Vercel (`vercel.json`), which cannot run Celery workers, Celery beat or keep uploaded media |
| Static files | No static pipeline (no `STATIC_ROOT`, no WhiteNoise); all CSS/JS from CDNs |
| Media | `MEDIA_ROOT = media/`, but the `media/` folder (movie posters) is not in the repo, so poster images are broken on any fresh install |
| Tests | `movies/tests.py` and `users/tests.py` are empty |
| Commits | 13 commits, all titled "first commit", authored by the original repository author on 31 Oct 2024 |

## 3. Folder tree (tracked files, excluding `__pycache__`)

```
.
├── bookmyseat/            # project package
│   ├── settings.py
│   ├── urls.py
│   ├── asgi.py, wsgi.py
├── movies/                # app: Movie, Theater(=showtime), Seat, Booking
│   ├── models.py, views.py, urls.py, admin.py
│   └── migrations/0001_initial.py
├── users/                 # app: auth views + forms, no models
│   ├── views.py, urls.py, forms.py
├── templates/
│   ├── home.html
│   ├── movies/  movie_list.html, theater_list.html, seat_selection.html
│   └── users/   basic.html (base layout + navbar), login, logout, register,
│                profile, reset_password, password_reset_done,
│                password_reset_confirm, password_reset_complete
├── db.sqlite3             # committed database (removed from tracking in Phase 0)
├── manage.py
├── requirements.txt
└── vercel.json
```

## 4. Apps and models

### `movies`

| Model | Fields | Relations | Notes |
|---|---|---|---|
| `Movie` | `name` (char 255), `image` (ImageField `movies/`), `rating` (Decimal 3,1), `cast` (text), `description` (text, optional) | — | `rating` is typed in by the admin, not computed from users. Cast is free text. Single image. No slug, duration, certificate, genre, language, release date or trailer. |
| `Theater` | `name`, `time` (DateTime) | FK `movie` → Movie (`related_name='theaters'`) | **Actually a showtime.** One row = one movie at one place at one time. No city, address or screens. |
| `Seat` | `seat_number` (char 10), `is_booked` (bool) | FK `theater` → Theater (`related_name='seats'`) | Seats belong to a showtime, not a screen, so the seat layout is re-entered per show. No row/number split, category or price. No uniqueness on `(theater, seat_number)`. |
| `Booking` | `booked_at` | FK `user`, **OneToOne `seat`**, FK `movie`, FK `theater` | One booking per seat (a 3-seat purchase = 3 bookings). `movie` duplicates `theater.movie`. No status, amount, reference or payment. |

### `users`

No models. Uses `django.contrib.auth.models.User` (`AUTH_USER_MODEL='auth.User'`).
Forms: `UserRegisterForm` (username, email, password1/2), `UserUpdateForm`
(username, email), `ProfileUpdateForm` (unused, exposes the raw `password` field).

## 5. URL map

| URL | View | Name | Auth |
|---|---|---|---|
| `/admin/` | Django admin | — | staff |
| `/` | `users.views.home` | `home` | public |
| `/register/` | `register` | `register` | public |
| `/login/` | `login_view` | `login` | public |
| `/logout/` | `LogoutView` (POST only) | `logout` | — |
| `/profile/` | `profile` | `profile` | login |
| `/reset-password/` | `reset_password` (password *change*) | `reset-password` | login |
| `/password-reset/` … `/password-reset-complete/` | Django password-reset views | `password_reset*` | public |
| `/users/…` | the same `users.urls` included a **second time** | duplicate names | — |
| `/movies/` | `movie_list` (search by `?search=`) | `movie_list` | public |
| `/movies/<movie_id>/theaters` | `theater_list` | `theater_list` | public |
| `/movies/theater/<theater_id>/seats/book/` | `book_seats` | `book_seats` | login |

`users.urls` is included at both `/` and `/users/`, so every user route exists
twice (for example `/login/` and `/users/login/`). `{% url %}` produces the
root versions; the `/users/` copies are unused duplicates.

## 6. Templates and static

- `users/basic.html` is the base layout: Bootstrap **4.0.0** (CDN), Font
  Awesome 5, Bootstrap Icons, a dark navbar (Home, Movies, Profile, Logout or
  Login/Register), a footer, and an inline base64 logo. New pages will extend
  this layout so they match the current look.
- Several child templates load their own, different Bootstrap JS versions
  (4.5.2) and jQuery on top of the base (3.2.1), so pages load two copies of
  jQuery/Bootstrap.
- `home.html` has a hardcoded promo carousel and hardcoded "Music 1–6" cards
  hotlinked from third-party CDNs; only the first 4 movies are real data.
- Most templates end with a large commented-out older version of the page.
- No `static/` directory existed.

## 7. How auth works

Django session authentication. Custom `register` and `login_view` views;
Django's `LogoutView` (POST, the navbar uses a POST form). `profile` lets the
user change username and email. Password change (`/reset-password/`) and
email-based reset both exist; reset emails go to the console backend.

## 8. How booking works today

1. `/movies/<id>/theaters` lists the movie's `Theater` rows (showtimes).
2. `/movies/theater/<id>/seats/book/` shows that showtime's `Seat` rows as
   checkboxes; booked seats are greyed out.
3. On POST, for each ticked seat: read it, skip if `is_booked`, create a
   `Booking`, set `is_booked=True`, save.

- **What a seat is:** a row tied to one showtime, with a free-text number.
- **How a booking is stored:** one `Booking` per seat, linked by OneToOne.
- **How price is computed:** it is not; there are no prices anywhere.

## 9. What is broken (verified by a smoke test on 15 Dec 2026)

| Request | Result |
|---|---|
| `POST` seat booking with no seats ticked | **500**: `NameError: name 'theater' is not defined` (view variable is `theaters`) |
| `POST` a seat that was just booked | **500**: `NameError: name 'join' is not defined` (`f"{',',join(...)}"` typo) |
| `GET /password-reset-complete/` | **500**: `TemplateDoesNotExist: users/base_generic.html` |
| `GET /logout/` | 405 (by design in Django 5; navbar uses POST, so fine) |
| Home, movie list, search, showtimes, login, register, profile, seat page | 200 |

Other functional gaps: the error-message path would also render the
`theater` context key while the template reads `theaters`; the seat page shows
hardcoded "2D / 3D / IMAX" buttons that do nothing; the "N Tickets" button
shows the total seat count, not the selection.

## 10. Security problems

| # | Problem | Severity | Phase 0 action |
|---|---|---|---|
| S1 | Remote PostgreSQL URL **with password** hardcoded in `settings.py` and in git history | Critical | Removed from code; database now comes from `DATABASE_URL`. History still contains it (see decisions). |
| S2 | Django `SECRET_KEY` hardcoded and public | High | Removed; read from env. New random key generated in the local `.env`. |
| S3 | `db.sqlite3` committed (1 user password hash, sessions, admin log) | High | Removed from tracking, ignored. History still contains it. |
| S4 | `DEBUG = True` hardcoded | High | Now env-driven, default `False`. |
| S5 | `__pycache__/*.pyc` committed | Low | Removed from tracking, ignored. |
| S6 | Seat booking: check-then-write without a transaction or row lock; a multi-seat request can half-succeed; relies on catching `IntegrityError` | High | Rebuilt in Task 2 (atomic, `select_for_update`, constraints). |
| S7 | No production hardening (secure cookies, HSTS, SSL redirect) | Medium | Added, active when `DEBUG=False`. |
| S8 | `ProfileUpdateForm` exposes the hashed `password` field as an editable form field (unused today) | Low | Will be removed when the profile page is reworked in Task 3. |
| S9 | `users.urls` mounted twice | Low | Cleaned up in Task 1 when routes are reorganised. |

## 11. What Phase 0 changed (no feature code)

- `settings.py` rewritten to be fully env-driven (`django-environ`): secret key,
  debug, hosts, database URL, email, Celery, Razorpay keys, static/media,
  production security flags. Time zone set to `Asia/Kolkata`.
- PostgreSQL 16 and Redis 7 for development via `docker-compose.yml`
  (Postgres on host port **5433**, because a native PostgreSQL already uses 5432
  on the development machine).
- Upgraded to **Django 5.2 LTS** (supported until April 2028, supports Python
  3.10 to 3.13). Pinned `requirements.txt` and `requirements-dev.txt`.
- Celery app wired (`bookmyseat/celery.py`) with Redis broker and the
  `django-celery-beat` database scheduler; tasks arrive in Tasks 2, 3 and 6.
- WhiteNoise for static files; `STATIC_ROOT`, `static/` folder.
- `.gitignore`, `.env.example`, `Makefile`, `scripts/dev.ps1`, `docs/`.
- Untracked `db.sqlite3` and all `__pycache__` files.
- Verified: `manage.py check` clean, all migrations apply on PostgreSQL,
  Redis reachable, no pending model changes.

## 12. Target architecture (plan)

New apps, each with a `services.py` (or `services/` package) holding business
logic, thin views, and their own tests:

| App | Owns | Task |
|---|---|---|
| `movies` (extended) | Genre, Language, CastMember, MovieCast, Movie, MoviePoster, City, Theater (venue), Screen, Show, Review, ReviewReport, RecentlyViewed; recommendations; discovery | 1, 5 |
| `bookings` | Seat (per screen), ShowSeat, SeatHold, Booking; `services/seat_service.py`; live availability API | 2, 3 |
| `payments` | Payment, WebhookEvent, Refund; Razorpay client wrapper; webhook; reconciliation | 3 |
| `analytics` | Dashboard views, JSON widget endpoints, CSV exports, `view_dashboard` permission | 4 |
| `tickets` | Ticket (PDF, email status), PDF/QR generation, Celery email tasks, verification view | 6 |
| `users` (extended) | Profile tabs: My Bookings, Payment History | 3 |

### Migrating the existing models without data loss (Task 1 and 2)

- `movies.Theater` (a showtime) is **renamed** to `Show` with `RenameModel`,
  keeping its rows. A new venue model `Theater` plus `City` and `Screen` are
  created; a data migration turns each old row's `name` into a venue with a
  default screen and points the show at it. `time` becomes `start_time`;
  `end_time` is derived from the movie duration.
- `Movie.name` → `title` (`RenameField`), slug generated by a data migration;
  `Movie.image` is copied into a primary `MoviePoster` row by a data migration
  before the column is dropped; free-text `cast` is split on commas into
  `CastMember` + `MovieCast` rows.
- `Movie.rating` (typed in by admins, not user ratings) is replaced by the
  computed `average_rating` / `rating_count`; the old value is not a real
  rating, so it is not carried over.
- Old per-show `Seat` rows become per-screen `Seat` rows plus `ShowSeat` status
  rows (Task 2); old per-seat `Booking` rows are grouped into one confirmed
  legacy booking per user and show (Task 3).

### Order of work

Phase 0 (this) → Task 1 → 2 → 3 → 4 → 5 → 6 → Phase 7 (integration,
deployment, report). The demo seed command (`seed_demo`) needs the Task 1 and 2
schema (cities, screens, seat categories, genres, posters, trailers), so it is
written in Task 1 and extended in Task 2 rather than built against the old
schema and thrown away.
