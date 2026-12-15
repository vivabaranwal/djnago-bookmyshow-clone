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
| GET | `/movies/` | `movie_list` | public | base |
| GET | `/movies/<slug>/` | `movie_detail` | public | Task 1 |
| GET | `/movies/<movie_id>/theaters` | `theater_list` | public | base, now lists upcoming shows by theater |
| GET, POST | `/movies/show/<show_id>/seats/book/` | `book_seats` | login | base (was `/movies/theater/<id>/...`) |
| GET, POST | `/movies/<slug>/reviews/new/` | `review_create` | login | Task 1 |
| GET, POST | `/reviews/<id>/edit/` | `review_edit` | login, author only | Task 1 |
| POST | `/reviews/<id>/report/` | `review_report` | login | Task 1 |
| — | `/admin/` | — | staff | base |

The duplicate `/users/...` copies of the user routes were removed in Task 1.

## JSON API (Django REST Framework, session auth)

| Method | URL | Auth | Notes |
|---|---|---|---|
| GET | `/api/movies/<slug>/reviews/` | public | visible reviews of a movie |
| POST | `/api/movies/<slug>/reviews/` | login | `rating`, `title`, `body`; 400 unless the user has a confirmed booking for a finished show |
| GET, PATCH, PUT | `/api/reviews/<id>/` | login, author only | other users get 404 |
| POST | `/api/reviews/<id>/report/` | login | `reason` (SPAM, ABUSIVE, SPOILER, OTHER), `details` |
