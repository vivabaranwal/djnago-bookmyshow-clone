from django.urls import path

from . import api, views

urlpatterns = [
    path("movies/<slug:slug>/reviews/new/", views.review_create, name="review_create"),
    path("reviews/<int:pk>/edit/", views.review_edit, name="review_edit"),
    path("reviews/<int:pk>/report/", views.review_report, name="review_report"),
    path(
        "api/movies/<slug:slug>/reviews/", api.MovieReviewList.as_view(), name="api_movie_reviews"
    ),
    path("api/reviews/<int:pk>/", api.ReviewDetail.as_view(), name="api_review_detail"),
    path(
        "api/reviews/<int:pk>/report/", api.ReviewReportCreate.as_view(), name="api_review_report"
    ),
]
