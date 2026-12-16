from django.urls import path

from . import api

urlpatterns = [
    path("api/payments/start/", api.StartPaymentView.as_view(), name="api_payment_start"),
    path("api/payments/verify/", api.VerifyPaymentView.as_view(), name="api_payment_verify"),
    path("api/payments/failed/", api.PaymentFailedView.as_view(), name="api_payment_failed"),
    path("api/payments/cancel/", api.PaymentCancelView.as_view(), name="api_payment_cancel"),
    path("api/payments/", api.PaymentHistory.as_view(), name="api_payment_history"),
    path("api/bookings/", api.BookingHistory.as_view(), name="api_booking_history"),
    path(
        "api/bookings/<str:booking_ref>/release/",
        api.ReleaseBookingView.as_view(),
        name="api_booking_release",
    ),
    path(
        "api/bookings/<str:booking_ref>/cancel/",
        api.CancelBookingView.as_view(),
        name="api_booking_cancel",
    ),
    path("payments/webhook/razorpay/", api.razorpay_webhook, name="razorpay_webhook"),
]
