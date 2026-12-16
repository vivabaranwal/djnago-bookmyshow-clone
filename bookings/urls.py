from django.urls import path

from . import api, views

urlpatterns = [
    path("movies/show/<int:show_id>/seats/", views.seat_map, name="seat_map"),
    path("profile/history/", views.history, name="history"),
    path("bookings/<str:booking_ref>/", views.booking_detail, name="booking_detail"),
    path("bookings/<str:booking_ref>/cancel/", views.cancel_booking, name="cancel_booking"),
    path("api/shows/<int:show_id>/seats/", api.ShowSeatsView.as_view(), name="api_show_seats"),
    path("api/shows/<int:show_id>/hold/", api.HoldCreateView.as_view(), name="api_hold_create"),
    path("api/holds/<uuid:hold_id>/", api.HoldDetailView.as_view(), name="api_hold_detail"),
]
