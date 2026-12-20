"""Payment workflow. The browser only ever reports what happened; every decision is made here.

Lock order everywhere: Booking row first, then Payment, then seats. confirm_payment is
idempotent, so the browser callback, the webhook and the reconcile job can all call it
for the same payment and only the first one changes anything.
"""

import logging
from datetime import timedelta

from django.conf import settings
from django.core.mail import send_mail
from django.db import transaction
from django.utils import timezone

from bookings.models import Booking, SeatHold
from bookings.services import seat_service
from tickets import services as ticket_services
from tickets.tasks import send_cancellation_email

from . import gateway
from .models import Payment, Refund, WebhookEvent

logger = logging.getLogger(__name__)

OPEN = [Payment.Status.CREATED, Payment.Status.ATTEMPTED]
PAID = [Payment.Status.SUCCESS, Payment.Status.REFUNDED]
SAFE_FIELDS = {
    "id", "entity", "amount", "currency", "status", "order_id", "method", "captured",
    "receipt", "attempts", "amount_paid", "amount_due", "error_code", "error_description",
    "error_reason", "error_source", "error_step", "created_at", "notes",
}  # fmt: skip

CONFIRMED = "confirmed"
ALREADY_PROCESSED = "already_processed"
REFUNDED = "refunded"


class PaymentError(Exception):
    """A problem that can be shown to the user as it is."""


def clean(data):
    """Keep only non-sensitive fields of a Razorpay entity (no card, contact or email data)."""
    return {k: v for k, v in (data or {}).items() if k in SAFE_FIELDS}


def attempts_left(booking):
    return max(settings.PAYMENT_MAX_ATTEMPTS - booking.payments.count(), 0)


def start_payment(user, hold_id):
    """Create (or reuse) the PENDING booking for a hold and a fresh Razorpay order for it."""
    with transaction.atomic():
        hold = SeatHold.objects.select_for_update().filter(pk=hold_id, user=user).first()
        if hold is None:
            raise PaymentError("Seat selection not found.")
        if hold.status != SeatHold.Status.ACTIVE or hold.expires_at <= timezone.now():
            raise PaymentError(str(seat_service.HoldExpired()))
        summary = seat_service.hold_summary(hold)

        booking = Booking.objects.select_for_update().filter(hold=hold).first()
        if booking is None:
            booking = Booking(user=user, show_id=hold.show_id, hold=hold)
        elif booking.status != Booking.Status.PENDING:
            raise PaymentError("This booking can no longer be paid.")
        attempt = booking.payments.count() + 1 if booking.pk else 1
        if attempt > settings.PAYMENT_MAX_ATTEMPTS:
            raise PaymentError(
                f"You have used all {settings.PAYMENT_MAX_ATTEMPTS} payment attempts. "
                "Please release the seats and start again."
            )
        # The amount always comes from the database, never from the browser.
        booking.seat_ids = summary["seat_ids"]
        booking.total_amount = summary["total"]
        booking.save()
        booking.payments.filter(status__in=OPEN).update(
            status=Payment.Status.CANCELLED, failure_reason="Replaced by a new attempt"
        )

        amount_paise = int(booking.total_amount * 100)
        try:
            order = gateway.create_order(
                amount_paise,
                booking.booking_ref,
                {"booking_id": str(booking.pk), "attempt": str(attempt)},
            )
        except gateway.GatewayError as exc:
            logger.warning("Razorpay order failed for %s: %s", booking.booking_ref, exc)
            raise PaymentError("Could not reach the payment provider. Please try again.") from exc
        payment = Payment.objects.create(
            booking=booking,
            provider_order_id=order["id"],
            amount=booking.total_amount,
            attempt_number=attempt,
            raw_response=clean(order),
        )
    return booking, payment


def verify_callback(user, order_id, payment_id, signature):
    """Check the browser's success callback: signature first, then ask Razorpay directly."""
    payment = (
        Payment.objects.select_related("booking")
        .filter(provider_order_id=order_id, booking__user=user)
        .first()
    )
    if payment is None:
        raise PaymentError("Payment not found.")
    if not gateway.payment_signature_valid(order_id, payment_id, signature):
        logger.warning("Bad payment signature for order %s", order_id)
        raise PaymentError("Payment verification failed.")

    try:
        remote = gateway.fetch_payment(payment_id)
        if remote.get("status") == "authorized":
            remote = gateway.capture_payment(payment_id, payment.amount_paise)
    except gateway.GatewayError as exc:
        raise PaymentError(
            "We could not confirm the payment with Razorpay yet. If money was taken, "
            "your booking will be confirmed or refunded automatically within a few minutes."
        ) from exc

    if (
        remote.get("order_id") != order_id
        or remote.get("amount") != payment.amount_paise
        or remote.get("currency") != "INR"
    ):
        logger.error("Amount or order mismatch for payment %s", payment_id)
        mark_failed(order_id, "Amount or order mismatch")
        raise PaymentError("Payment verification failed.")
    if remote.get("status") != "captured":
        Payment.objects.filter(pk=payment.pk, status__in=OPEN).update(
            status=Payment.Status.ATTEMPTED, raw_response=clean(remote)
        )
        raise PaymentError("Your payment is still processing. Please check your bookings soon.")
    return confirm_payment(payment.pk, payment_id, remote, signature_verified=True)


def confirm_payment(payment_pk, provider_payment_id, raw, signature_verified=False):
    """Record a captured payment and confirm its booking exactly once.

    Returns (booking, outcome). Money that cannot become a booking (seats lost after
    the hold expired, or a second payment for an already confirmed booking) is refunded.
    """
    booking_id = Payment.objects.values_list("booking_id", flat=True).get(pk=payment_pk)
    with transaction.atomic():
        booking = (
            Booking.objects.select_for_update(of=("self",))
            .select_related("hold")
            .get(pk=booking_id)
        )
        payment = Payment.objects.select_for_update().get(pk=payment_pk)
        if payment.status in PAID:
            return booking, ALREADY_PROCESSED

        payment.status = Payment.Status.SUCCESS
        payment.provider_payment_id = provider_payment_id
        payment.signature_verified = payment.signature_verified or signature_verified
        payment.raw_response = clean(raw)
        payment.failure_reason = ""
        payment.save()

        if booking.status == Booking.Status.CONFIRMED:
            _create_refund(payment, "Duplicate payment for an already confirmed booking")
            return booking, REFUNDED
        if booking.status in (Booking.Status.CANCELLED, Booking.Status.REFUNDED):
            _create_refund(payment, "Payment received for a cancelled booking")
            return booking, REFUNDED
        if payment.amount != booking.total_amount:
            # An older attempt for a different seat selection was paid after a newer one started.
            _create_refund(payment, "Payment was for an earlier seat selection")
            return booking, REFUNDED

        try:
            seat_service.confirm_hold_as_booked(booking.hold, booking)
        except seat_service.HoldExpired:
            booking.status = Booking.Status.FAILED
            booking.save(update_fields=["status"])
            _create_refund(payment, "Seats were released before the payment completed")
            _notify(
                booking.user,
                f"Booking {booking.booking_ref} could not be completed",
                "Your payment arrived after the 2 minute seat hold ended and the seats were "
                "taken by someone else. A full refund has been started.",
            )
            return booking, REFUNDED

        booking.status = Booking.Status.CONFIRMED
        booking.confirmed_at = timezone.now()
        booking.save(update_fields=["status", "confirmed_at"])
        # The email is queued after commit and can never fail or slow down the booking.
        ticket_services.request_email(booking)
    return booking, CONFIRMED


def mark_failed(order_id, reason, user=None):
    """A failed attempt. The booking stays payable while the hold lives and attempts remain."""
    payments = Payment.objects.filter(provider_order_id=order_id)
    if user is not None:
        payments = payments.filter(booking__user=user)
    booking_id = payments.values_list("booking_id", flat=True).first()
    if booking_id is None:
        raise PaymentError("Payment not found.")
    with transaction.atomic():
        booking = (
            Booking.objects.select_for_update(of=("self",))
            .select_related("hold")
            .get(pk=booking_id)
        )
        payment = Payment.objects.select_for_update().get(provider_order_id=order_id)
        if payment.status not in PAID:
            payment.status = Payment.Status.FAILED
            payment.failure_reason = (reason or "Payment failed")[:255]
            payment.save(update_fields=["status", "failure_reason", "updated_at"])
            _close_if_unpayable(booking)
    return booking


def cancel_payment(user, order_id):
    """The user closed the Razorpay window without paying."""
    payment = Payment.objects.filter(provider_order_id=order_id, booking__user=user).first()
    if payment is None:
        raise PaymentError("Payment not found.")
    with transaction.atomic():
        booking = (
            Booking.objects.select_for_update(of=("self",))
            .select_related("hold")
            .get(pk=payment.booking_id)
        )
        updated = Payment.objects.filter(pk=payment.pk, status__in=OPEN).update(
            status=Payment.Status.CANCELLED, failure_reason="Payment window closed by the user"
        )
        if updated:
            _close_if_unpayable(booking)
    return booking


def release_booking(user, booking_ref):
    """The user gave up on paying: free the seats straight away."""
    with transaction.atomic():
        booking = (
            Booking.objects.select_for_update().filter(booking_ref=booking_ref, user=user).first()
        )
        if booking is None:
            raise PaymentError("Booking not found.")
        if booking.status != Booking.Status.PENDING:
            raise PaymentError("Only unpaid bookings can be released.")
        booking.payments.filter(status__in=OPEN).update(
            status=Payment.Status.CANCELLED, failure_reason="Seats released by the user"
        )
        booking.status = Booking.Status.FAILED
        booking.save(update_fields=["status"])
        if booking.hold_id:
            seat_service.release_hold(user, booking.hold_id)
    return booking


def _close_if_unpayable(booking):
    """Called with the booking locked after an attempt fails or is cancelled."""
    if booking.status != Booking.Status.PENDING:
        return
    hold = booking.hold
    if hold is None or hold.status != SeatHold.Status.ACTIVE or hold.expires_at <= timezone.now():
        booking.status = Booking.Status.EXPIRED
        booking.save(update_fields=["status"])
    elif attempts_left(booking) == 0:
        booking.status = Booking.Status.FAILED
        booking.save(update_fields=["status"])
        seat_service.release_hold(booking.user, hold.pk)


def expire_pending_bookings():
    """Mark unpaid bookings whose seat hold has ended as EXPIRED."""
    return (
        Booking.objects.filter(status=Booking.Status.PENDING)
        .exclude(hold__status=SeatHold.Status.ACTIVE, hold__expires_at__gt=timezone.now())
        .exclude(payments__status__in=PAID)
        .update(status=Booking.Status.EXPIRED)
    )


def cancel_booking(user, booking_ref):
    """Cancel a confirmed booking before the cutoff, free its seats and refund in full."""
    with transaction.atomic():
        booking = (
            Booking.objects.select_for_update()
            .select_related("show")
            .filter(booking_ref=booking_ref, user=user)
            .first()
        )
        if booking is None:
            raise PaymentError("Booking not found.")
        if booking.status != Booking.Status.CONFIRMED:
            raise PaymentError("Only confirmed bookings can be cancelled.")
        if not can_cancel(booking):
            raise PaymentError(
                f"Bookings can be cancelled up to {settings.BOOKING_CANCEL_CUTOFF_HOURS} hours "
                "before the show."
            )
        seat_service.release_booked_seats(booking)
        booking.status = Booking.Status.CANCELLED
        booking.cancelled_at = timezone.now()
        booking.save(update_fields=["status", "cancelled_at"])
        payment = booking.payments.filter(status=Payment.Status.SUCCESS).first()
        if payment:
            _create_refund(payment, "Booking cancelled by the user")
        transaction.on_commit(
            lambda: ticket_services.safe_delay(send_cancellation_email, booking.pk)
        )
    return booking


def can_cancel(booking):
    cutoff = booking.show.start_time - timedelta(hours=settings.BOOKING_CANCEL_CUTOFF_HOURS)
    return booking.status == Booking.Status.CONFIRMED and timezone.now() < cutoff


def _create_refund(payment, reason):
    refund = Refund.objects.create(payment=payment, amount=payment.amount, reason=reason)
    transaction.on_commit(lambda: process_refund(refund.pk))
    return refund


def process_refund(refund_pk):
    """Send a refund to Razorpay. On an API error it is left FAILED for the reconcile job."""
    with transaction.atomic():
        refund = (
            Refund.objects.select_for_update(of=("self",))
            .select_related("payment__booking")
            .get(pk=refund_pk)
        )
        if refund.status == Refund.Status.PROCESSED or refund.provider_refund_id:
            return refund
        try:
            response = gateway.refund_payment(
                refund.payment.provider_payment_id,
                int(refund.amount * 100),
                {"booking_ref": refund.payment.booking.booking_ref},
            )
        except gateway.GatewayError as exc:
            logger.warning("Refund %s failed: %s", refund.pk, exc)
            refund.status = Refund.Status.FAILED
            refund.error = str(exc)[:255]
            refund.save(update_fields=["status", "error"])
            return refund
        refund.provider_refund_id = response["id"]
        refund.error = ""
        if response.get("status") == "processed":
            _mark_refund_processed(refund)
        else:
            refund.status = Refund.Status.PENDING
        refund.save()
    return refund


def refund_processed(provider_refund_id):
    with transaction.atomic():
        refund = (
            Refund.objects.select_for_update(of=("self",))
            .select_related("payment__booking")
            .filter(provider_refund_id=provider_refund_id)
            .first()
        )
        if refund and refund.status != Refund.Status.PROCESSED:
            _mark_refund_processed(refund)
            refund.save()
    return refund


def _mark_refund_processed(refund):
    refund.status = Refund.Status.PROCESSED
    refund.processed_at = timezone.now()
    payment = refund.payment
    Payment.objects.filter(pk=payment.pk).update(status=Payment.Status.REFUNDED)
    Booking.objects.filter(pk=payment.booking_id, status=Booking.Status.CANCELLED).update(
        status=Booking.Status.REFUNDED
    )


def _notify(user, subject, body):
    if user.email:
        transaction.on_commit(
            lambda: send_mail(subject, body, None, [user.email], fail_silently=True)
        )


def handle_webhook(event_id, payload):
    """Process a verified webhook once. Returns False when the event was already handled."""
    event, created = WebhookEvent.objects.get_or_create(
        event_id=event_id, defaults={"event_type": payload.get("event", ""), "payload": payload}
    )
    if event.processed:
        return False
    try:
        _dispatch(payload)
    except Exception as exc:
        event.error = str(exc)
        event.save(update_fields=["error"])
        raise
    event.processed = True
    event.processed_at = timezone.now()
    event.error = ""
    event.save(update_fields=["processed", "processed_at", "error"])
    return True


def _dispatch(payload):
    kind = payload.get("event")
    body = payload.get("payload", {})
    entity = body.get("payment", {}).get("entity", {})

    if kind in ("payment.captured", "order.paid"):
        payment = Payment.objects.filter(provider_order_id=entity.get("order_id")).first()
        if payment is None:
            return
        if entity.get("amount") != payment.amount_paise or entity.get("currency") != "INR":
            logger.error("Webhook amount mismatch for order %s", payment.provider_order_id)
            return
        if entity.get("status") == "captured":
            confirm_payment(payment.pk, entity["id"], entity)
    elif kind == "payment.failed":
        if Payment.objects.filter(provider_order_id=entity.get("order_id")).exists():
            mark_failed(entity["order_id"], entity.get("error_description"))
    elif kind == "refund.processed":
        refund_processed(body.get("refund", {}).get("entity", {}).get("id"))


def reconcile_payments(min_age_minutes=10):
    """Ask Razorpay about attempts that never reported back, and retry failed refunds."""
    now = timezone.now()
    stale = Payment.objects.filter(
        status__in=[*OPEN, Payment.Status.CANCELLED, Payment.Status.FAILED],
        created_at__lte=now - timedelta(minutes=min_age_minutes),
        created_at__gte=now - timedelta(days=2),
    )
    result = {"confirmed": 0, "failed": 0, "refunds_retried": 0}
    for payment in stale:
        try:
            items = gateway.order_payments(payment.provider_order_id)
            paid = next((p for p in items if p.get("status") in ("captured", "authorized")), None)
            if paid and paid.get("amount") == payment.amount_paise:
                if paid["status"] == "authorized":
                    paid = gateway.capture_payment(paid["id"], payment.amount_paise)
                confirm_payment(payment.pk, paid["id"], paid)
                result["confirmed"] += 1
            elif (
                payment.status in OPEN and items and all(p.get("status") == "failed" for p in items)
            ):
                mark_failed(payment.provider_order_id, items[-1].get("error_description"))
                result["failed"] += 1
        except (gateway.GatewayError, seat_service.SeatError) as exc:
            logger.warning("Reconcile skipped %s: %s", payment.provider_order_id, exc)

    retry = Refund.objects.filter(provider_refund_id__isnull=True).exclude(
        status=Refund.Status.PROCESSED
    )
    for refund_pk in retry.values_list("pk", flat=True):
        process_refund(refund_pk)
        result["refunds_retried"] += 1
    result["expired_bookings"] = expire_pending_bookings()
    return result
