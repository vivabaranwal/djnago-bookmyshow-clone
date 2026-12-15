from django.urls import path

from . import views

urlpatterns = [
    path("", views.movie_list, name="movie_list"),
    path("<int:movie_id>/theaters", views.theater_list, name="theater_list"),
    path("<slug:slug>/", views.movie_detail, name="movie_detail"),
]
