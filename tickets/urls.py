from django.urls import path

from . import views

urlpatterns = [
    path("bookings/<str:booking_ref>/ticket.pdf", views.ticket_download, name="ticket_download"),
    path(
        "tickets/verify/<str:booking_ref>/<str:signature>/",
        views.ticket_verify,
        name="ticket_verify",
    ),
    path(
        "tickets/verify/<str:booking_ref>/<str:signature>/check-in/",
        views.ticket_check_in,
        name="ticket_check_in",
    ),
]
