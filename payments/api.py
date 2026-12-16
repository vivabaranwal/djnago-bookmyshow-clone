import json
import logging

from django.conf import settings
from django.http import HttpResponse, HttpResponseBadRequest
from django.urls import reverse
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_POST
from rest_framework import generics, permissions, serializers, status
from rest_framework.pagination import PageNumberPagination
from rest_framework.response import Response
from rest_framework.throttling import UserRateThrottle
from rest_framework.views import APIView

from bookings.models import Booking

from . import gateway, services
from .models import Payment

logger = logging.getLogger(__name__)


class PaymentThrottle(UserRateThrottle):
    scope = "payments"


class PaymentView(APIView):
    permission_classes = [permissions.IsAuthenticated]
    throttle_classes = [PaymentThrottle]

    def field(self, request, name):
        value = request.data.get(name)
        if not value or not isinstance(value, str):
            raise serializers.ValidationError({name: "This field is required."})
        return value

    def handle_exception(self, exc):
        if isinstance(exc, services.PaymentError):
            return Response({"error": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        return super().handle_exception(exc)


def retry_state(booking):
    booking.refresh_from_db()
    return {
        "booking_ref": booking.booking_ref,
        "booking_status": booking.status,
        "attempts_left": services.attempts_left(booking),
        "can_retry": booking.status == Booking.Status.PENDING
        and services.attempts_left(booking) > 0,
    }


class StartPaymentView(PaymentView):
    def post(self, request):
        booking, payment = services.start_payment(request.user, self.field(request, "hold_id"))
        return Response(
            {
                "key_id": settings.RAZORPAY_KEY_ID,
                "order_id": payment.provider_order_id,
                "amount": payment.amount_paise,
                "currency": payment.currency,
                "booking_ref": booking.booking_ref,
                "attempt": payment.attempt_number,
                "max_attempts": settings.PAYMENT_MAX_ATTEMPTS,
                "name": "BookMySeat",
                "description": f"{booking.show.movie.title} ({len(booking.seat_ids)} seats)",
                "prefill": {"name": request.user.get_full_name(), "email": request.user.email},
            },
            status=status.HTTP_201_CREATED,
        )


class VerifyPaymentView(PaymentView):
    def post(self, request):
        booking, outcome = services.verify_callback(
            request.user,
            self.field(request, "razorpay_order_id"),
            self.field(request, "razorpay_payment_id"),
            self.field(request, "razorpay_signature"),
        )
        return Response(
            {
                "outcome": outcome,
                "booking_ref": booking.booking_ref,
                "booking_status": booking.status,
                "redirect": reverse("booking_detail", args=[booking.booking_ref]),
            }
        )


class PaymentFailedView(PaymentView):
    def post(self, request):
        reason = str(request.data.get("reason", ""))[:255]
        booking = services.mark_failed(
            self.field(request, "razorpay_order_id"), reason or "Payment failed", request.user
        )
        return Response(retry_state(booking))


class PaymentCancelView(PaymentView):
    def post(self, request):
        booking = services.cancel_payment(request.user, self.field(request, "razorpay_order_id"))
        return Response(retry_state(booking))


class ReleaseBookingView(PaymentView):
    def post(self, request, booking_ref):
        services.release_booking(request.user, booking_ref)
        return Response(status=status.HTTP_204_NO_CONTENT)


class CancelBookingView(PaymentView):
    def post(self, request, booking_ref):
        booking = services.cancel_booking(request.user, booking_ref)
        return Response({"booking_ref": booking.booking_ref, "status": booking.status})


class HistoryPagination(PageNumberPagination):
    page_size = 10


class BookingSerializer(serializers.ModelSerializer):
    movie = serializers.CharField(source="show.movie.title")
    theater = serializers.CharField(source="show.screen.theater.name")
    show_time = serializers.DateTimeField(source="show.start_time")
    seats = serializers.SerializerMethodField()

    class Meta:
        model = Booking
        fields = [
            "booking_ref", "status", "movie", "theater", "show_time", "seats",
            "total_amount", "created_at", "confirmed_at", "cancelled_at",
        ]  # fmt: skip

    def get_seats(self, booking):
        return [s.seat.label for s in booking.show_seats.all()]


class PaymentSerializer(serializers.ModelSerializer):
    booking_ref = serializers.CharField(source="booking.booking_ref")
    transaction_id = serializers.CharField(source="provider_payment_id")

    class Meta:
        model = Payment
        fields = [
            "booking_ref", "attempt_number", "provider_order_id", "transaction_id", "amount",
            "currency", "status", "failure_reason", "created_at",
        ]  # fmt: skip


class BookingHistory(generics.ListAPIView):
    serializer_class = BookingSerializer
    permission_classes = [permissions.IsAuthenticated]
    pagination_class = HistoryPagination
    filterset_fields = ["status"]

    def get_queryset(self):
        return (
            Booking.objects.filter(user=self.request.user)
            .select_related("show__movie", "show__screen__theater")
            .prefetch_related("show_seats__seat")
        )


class PaymentHistory(generics.ListAPIView):
    serializer_class = PaymentSerializer
    permission_classes = [permissions.IsAuthenticated]
    pagination_class = HistoryPagination
    filterset_fields = ["status"]

    def get_queryset(self):
        return Payment.objects.filter(booking__user=self.request.user).select_related("booking")


@csrf_exempt
@require_POST
def razorpay_webhook(request):
    """Razorpay calls this server to server, so the HMAC check replaces CSRF."""
    body = request.body
    if not gateway.webhook_signature_valid(body, request.headers.get("X-Razorpay-Signature")):
        logger.warning("Rejected webhook with a bad signature")
        return HttpResponseBadRequest("invalid signature")
    try:
        payload = json.loads(body)
    except ValueError:
        return HttpResponseBadRequest("invalid json")
    event_id = request.headers.get("X-Razorpay-Event-Id") or (
        f"{payload.get('event')}:{payload.get('created_at')}:{payload.get('account_id')}"
    )
    try:
        services.handle_webhook(event_id, payload)
    except Exception:
        # A 500 makes Razorpay retry later; the event row keeps the error for the admin.
        logger.exception("Webhook %s failed", event_id)
        return HttpResponse(status=500)
    return HttpResponse("ok")
