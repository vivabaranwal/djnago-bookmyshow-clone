# API and Routes

Updated at the end of every task.

## HTML pages

| Method | URL | Name | Auth | Added |
|---|---|---|---|---|
| GET | `/` | `home` | public | base |
| GET, POST | `/register/` | `register` | public | base |
| GET, POST | `/login/` | `login` | public | base |
| POST | `/logout/` | `logout` | login | base |
| GET, POST | `/profile/` | `profile` | login | base |
| GET, POST | `/reset-password/` | `reset-password` | login | base |
| GET, POST | `/password-reset/` and follow-up pages | `password_reset*` | public | base |
| GET | `/movies/` with the discovery parameters below; `partial=1` returns JSON (`count`, `html`, `facets`) for live updates | `movie_list` | public | base, rewritten in Task 5 |
| GET | `/movies/<slug>/` | `movie_detail` | public; records the view for recommendations (session when anonymous) | Task 1 |
| GET | `/movies/<movie_id>/theaters` | `theater_list` | public | base, now lists upcoming shows by theater |
| GET | `/movies/show/<show_id>/seats/` | `seat_map` | public (holding needs login) | Task 2, replaces the old `book_seats` page |
| GET | `/profile/history/?tab=bookings\|payments&status=&when=upcoming\|past&page=` | `history` | login | Task 3 |
| GET | `/bookings/<booking_ref>/` | `booking_detail` | login, owner only (others get 404) | Task 3 |
| POST | `/bookings/<booking_ref>/cancel/` | `cancel_booking` | login, owner only | Task 3 |
| GET | `/bookings/<booking_ref>/ticket.pdf` | `ticket_download` | login; owner or staff, others get 404; confirmed bookings only; rebuilt if missing | Task 6 |
| GET | `/tickets/verify/<booking_ref>/<signature>/` | `ticket_verify` | public (the QR code link); shows VALID, INVALID, ALREADY USED or CANCELLED with the show and seats, never the customer | Task 6 |
| POST | `/tickets/verify/<booking_ref>/<signature>/check-in/` | `ticket_check_in` | staff; marks a valid ticket as used once | Task 6 |
| POST | `/payments/webhook/razorpay/` | `razorpay_webhook` | Razorpay HMAC signature, no CSRF | Task 3 |
| GET, POST | `/movies/<slug>/reviews/new/` | `review_create` | login | Task 1 |
| GET, POST | `/reviews/<id>/edit/` | `review_edit` | login, author only | Task 1 |
| POST | `/reviews/<id>/report/` | `review_report` | login | Task 1 |
| GET | `/dashboard/?preset=&from=&to=&granularity=&theater=&movie=` | `analytics:dashboard` | permission `analytics.view_dashboard` (anonymous: login redirect, others: 403) | Task 4 |
| GET | `/dashboard/export/<report>.csv` with the same filters; `report` is `revenue`, `bookings`, `occupancy`, `movies`, `cancellations` or `users` | `analytics:export` | same as the dashboard | Task 4 |
| — | `/admin/` | — | staff | base |

The duplicate `/users/...` copies of the user routes were removed in Task 1.

## JSON API (Django REST Framework, session auth)

| Method | URL | Auth | Notes |
|---|---|---|---|
| GET | `/api/movies/` | public | active movies with the discovery parameters below; `page`, `page_size` (default 12, max 48); each result has genres, languages, poster, `min_price` and `popularity`; 400 for bad filters (Task 5) |
| GET | `/api/movies/<slug>/reviews/` | public | visible reviews of a movie |
| POST | `/api/movies/<slug>/reviews/` | login | `rating`, `title`, `body`; 400 unless the user has a confirmed booking for a finished show |
| GET, PATCH, PUT | `/api/reviews/<id>/` | login, author only | other users get 404 |
| POST | `/api/reviews/<id>/report/` | login | `reason` (SPAM, ABUSIVE, SPOILER, OTHER), `details` |
| GET | `/api/shows/<id>/seats/` | public | every seat with status (available, reserved, booked, selected_by_me), category, price, plus `server_time`, `my_hold`, `my_hold_expires_at`; sends an `ETag`, answers 304 when nothing changed |
| POST | `/api/shows/<id>/hold/` | login | `{"seat_ids": [...]}`; 201 with the hold and server-side price summary, 409 with `unavailable` labels, 400 for bad input, 503 if the seats are locked too long; throttled 60/min per user |
| GET, PUT, DELETE | `/api/holds/<uuid>/` | login, owner only | read, change seats (`seat_ids`), or release; 410 when the hold has expired |
| POST | `/api/payments/start/` | login | `hold_id`; creates or reuses the PENDING booking and a Razorpay order; returns order id, amount in paise and the public key id only |
| POST | `/api/payments/verify/` | login | `razorpay_order_id`, `razorpay_payment_id`, `razorpay_signature`; checks the signature, fetches the payment from Razorpay, then confirms |
| POST | `/api/payments/failed/` | login | `razorpay_order_id`, `reason`; returns `can_retry` and `attempts_left` |
| POST | `/api/payments/cancel/` | login | `razorpay_order_id`; the user closed the payment window |
| GET | `/api/payments/` | login | own payment attempts, `?status=`, paginated |
| GET | `/api/bookings/` | login | own bookings, `?status=`, paginated |
| POST | `/api/bookings/<ref>/release/` | login, owner | give up an unpaid booking and free its seats |
| POST | `/api/bookings/<ref>/cancel/` | login, owner | cancel a confirmed booking before the cutoff and refund it |

### Dashboard widgets (plain Django JSON views, Task 4)

`GET /dashboard/api/<widget>/` takes the dashboard filters and returns one widget's data.
`widget` is `summary`, `revenue`, `bookings`, `occupancy`, `movies`, `theaters`, `peak`,
`cancellations` or `users`. Permission `analytics.view_dashboard` is required; bad filters
get 400 with `{"errors": [...]}`. Results are cached for 30 seconds per filter set.

Filters: `preset` (`today`, `7d`, `30d`, `month`, `year`; wins over dates), `from` and `to`
(YYYY-MM-DD, at most three years apart, default the last 30 days), `granularity` (`day`,
`week`, `month`, `year`; picked from the range length when left out), `theater` and `movie`
(ids).

Payment endpoints are throttled to 20 requests a minute per user. Errors come back as
`{"error": "..."}` with status 400.

### Movie discovery parameters (Task 5)

Used by `/movies/` and `/api/movies/`. Every parameter is optional and they combine with AND.

| Parameter | Example | Meaning |
|---|---|---|
| `q` (old name `search` still works) | `q=inseption` | full text on title and description, part of a title, or a title with small typos |
| `genre` | `genre=action,drama` or `genre=action&genre=drama` | any of the genres (slugs) |
| `language` | `language=hi` | any of the languages (codes) |
| `city` | `city=mumbai` | has an upcoming show in an open theater in the city |
| `theater` | `theater=3` | has an upcoming show in that theater |
| `show_date` | `show_date=2026-12-24` | has a show that day (today or later) |
| `time_slot` | `time_slot=evening,night` | morning 6-12, afternoon 12-16, evening 16-20, night 20-24 (IST) |
| `time_from`, `time_to` | `time_from=18:00` | show start time range |
| `release_from`, `release_to` | `release_from=2025-01-01` | release date range |
| `min_rating` | `min_rating=4` | average rating at least this (0-5) |
| `sort` | `sort=price_low` | `relevance` (default when searching), `popularity` (default otherwise), `newest`, `rating`, `price_low`, `price_high` |

Show-based filters (city, theater, date and times) apply together to the same show, and
`min_price` is the lowest base price among the shows that match them. Invalid values are
reported and ignored on the page, and give 400 from the API.

