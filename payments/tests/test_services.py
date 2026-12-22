from datetime import timedelta
from decimal import Decimal
from unittest import mock

from django.test import TestCase
from django.utils import timezone
from freezegun import freeze_time

from bookings.models import Booking, SeatHold, ShowSeat
from bookings.services import seat_service
from movies.tests.factories import make_user
from payments import gateway, services
from payments.models import Payment, Refund

from .helpers import PaymentFixture, remote_payment, sign_payment


class StartPaymentTests(PaymentFixture, TestCase):
    def test_creates_pending_booking_with_server_amount(self):
        booking, payment = services.start_payment(self.user, self.hold.pk)
        self.assertEqual(booking.status, Booking.Status.PENDING)
        self.assertEqual(booking.total_amount, Decimal("520.00"))
        self.assertEqual(
            sorted(booking.seat_ids), sorted([self.seat_ids["A1"], self.seat_ids["J1"]])
        )
        self.assertEqual(payment.amount_paise, 52000)
        self.assertEqual(payment.status, Payment.Status.CREATED)
        args = self.create_order.call_args.args
        self.assertEqual(args[:2], (52000, booking.booking_ref))

    def test_retry_creates_new_attempt_and_limits_to_three(self):
        services.start_payment(self.user, self.hold.pk)
        _, second = services.start_payment(self.user, self.hold.pk)
        _, third = services.start_payment(self.user, self.hold.pk)
        self.assertEqual((second.attempt_number, third.attempt_number), (2, 3))
        self.assertEqual(Payment.objects.filter(status=Payment.Status.CANCELLED).count(), 2)
        with self.assertRaisesMessage(services.PaymentError, "all 3 payment attempts"):
            services.start_payment(self.user, self.hold.pk)
        self.assertEqual(Booking.objects.count(), 1)

    def test_expired_hold_cannot_be_paid(self):
        SeatHold.objects.filter(pk=self.hold.pk).update(expires_at=timezone.now())
        with self.assertRaises(services.PaymentError):
            services.start_payment(self.user, self.hold.pk)
        self.assertFalse(Booking.objects.exists())

    def test_other_users_hold(self):
        with self.assertRaises(services.PaymentError):
            services.start_payment(make_user(), self.hold.pk)

    def test_gateway_error_leaves_nothing_behind(self):
        self.create_order.side_effect = gateway.GatewayError("down")
        with self.assertRaisesMessage(services.PaymentError, "payment provider"):
            services.start_payment(self.user, self.hold.pk)
        self.assertFalse(Booking.objects.exists())

    def test_amount_follows_changed_seats(self):
        services.start_payment(self.user, self.hold.pk)
        seat_service.modify_hold(self.user, self.hold.pk, [self.seat_ids["A1"]])
        booking, payment = services.start_payment(self.user, self.hold.pk)
        self.assertEqual(booking.total_amount, Decimal("200.00"))
        self.assertEqual(payment.amount_paise, 20000)


class VerifyTests(PaymentFixture, TestCase):
    def setUp(self):
        super().setUp()
        self.booking, self.payment = services.start_payment(self.user, self.hold.pk)
        patcher = mock.patch("payments.gateway.fetch_payment")
        self.fetch = patcher.start()
        self.addCleanup(patcher.stop)
        self.fetch.side_effect = lambda pid: remote_payment(self.payment, pid)

    def verify(self, payment_id="pay_1", signature=None):
        order_id = self.payment.provider_order_id
        return services.verify_callback(
            self.user, order_id, payment_id, signature or sign_payment(order_id, payment_id)
        )

    def test_success_confirms_booking_and_books_seats(self):
        booking, outcome = self.verify()
        self.assertEqual(outcome, services.CONFIRMED)
        self.assertEqual(booking.status, Booking.Status.CONFIRMED)
        self.assertEqual(self.statuses("A1", "J1"), {"A1": "BOOKED", "J1": "BOOKED"})
        self.payment.refresh_from_db()
        self.assertEqual(self.payment.status, Payment.Status.SUCCESS)
        self.assertEqual(self.payment.provider_payment_id, "pay_1")
        self.assertTrue(self.payment.signature_verified)
        self.assertNotIn("card", self.payment.raw_response)
        self.assertNotIn("email", self.payment.raw_response)
        self.assertEqual(SeatHold.objects.get().status, SeatHold.Status.CONVERTED)

    def test_invalid_signature_is_rejected(self):
        with self.assertRaisesMessage(services.PaymentError, "verification failed"):
            self.verify(signature="0" * 64)
        self.fetch.assert_not_called()
        self.booking.refresh_from_db()
        self.assertEqual(self.booking.status, Booking.Status.PENDING)
        self.assertEqual(self.statuses("A1")["A1"], "RESERVED")

    def test_signature_with_wrong_secret_is_rejected(self):
        order_id = self.payment.provider_order_id
        with self.assertRaises(services.PaymentError):
            self.verify(signature=sign_payment(order_id, "pay_1", secret="guess"))

    def test_amount_tampering_is_rejected(self):
        self.fetch.side_effect = lambda pid: remote_payment(self.payment, pid, amount=100)
        with self.assertRaisesMessage(services.PaymentError, "verification failed"):
            self.verify()
        self.payment.refresh_from_db()
        self.assertEqual(self.payment.status, Payment.Status.FAILED)
        self.assertEqual(self.statuses("A1")["A1"], "RESERVED")

    def test_authorized_payment_is_captured(self):
        self.fetch.side_effect = lambda pid: remote_payment(self.payment, pid, status="authorized")
        with mock.patch("payments.gateway.capture_payment") as capture:
            capture.side_effect = lambda pid, amount: remote_payment(self.payment, pid)
            _, outcome = self.verify()
        capture.assert_called_once_with("pay_1", 52000)
        self.assertEqual(outcome, services.CONFIRMED)

    def test_unfinished_payment_is_left_for_reconcile(self):
        self.fetch.side_effect = lambda pid: remote_payment(self.payment, pid, status="created")
        with self.assertRaisesMessage(services.PaymentError, "still processing"):
            self.verify()
        self.payment.refresh_from_db()
        self.assertEqual(self.payment.status, Payment.Status.ATTEMPTED)

    def test_duplicate_callback_creates_one_booking(self):
        self.verify()
        _, outcome = self.verify()
        self.assertEqual(outcome, services.ALREADY_PROCESSED)
        self.assertEqual(Booking.objects.filter(status=Booking.Status.CONFIRMED).count(), 1)
        self.assertEqual(ShowSeat.objects.filter(status=ShowSeat.Status.BOOKED).count(), 2)
        self.assertFalse(Refund.objects.exists())

    def test_paid_after_expiry_with_free_seats_still_confirms(self):
        with freeze_time(timezone.now() + timedelta(minutes=3)):
            seat_service.release_expired_holds()
            booking, outcome = self.verify()
        self.assertEqual(outcome, services.CONFIRMED)
        self.assertEqual(self.statuses("A1", "J1"), {"A1": "BOOKED", "J1": "BOOKED"})

    def test_paid_after_expiry_with_seats_taken_is_refunded(self):
        later = timezone.now() + timedelta(minutes=3)
        with freeze_time(later):
            seat_service.hold_seats(make_user("rival"), self.show, [self.seat_ids["A1"]])
            with self.captureOnCommitCallbacks(execute=True):
                booking, outcome = self.verify()
        self.assertEqual(outcome, services.REFUNDED)
        self.assertEqual(booking.status, Booking.Status.FAILED)
        self.assertEqual(self.statuses("J1")["J1"], "AVAILABLE")
        refund = Refund.objects.get()
        self.assertEqual(
            (refund.status, refund.amount), (Refund.Status.PROCESSED, Decimal("520.00"))
        )
        self.payment.refresh_from_db()
        self.assertEqual(self.payment.status, Payment.Status.REFUNDED)
        self.refund_api.assert_called_once()

    def test_second_paid_attempt_is_refunded(self):
        self.verify()
        other = Payment.objects.create(
            booking=self.booking, provider_order_id="order_old", amount=self.booking.total_amount,
            attempt_number=2,
        )  # fmt: skip
        with self.captureOnCommitCallbacks(execute=True):
            _, outcome = services.confirm_payment(other.pk, "pay_2", {})
        self.assertEqual(outcome, services.REFUNDED)
        self.assertEqual(Refund.objects.get().payment, other)


class FailureAndCancelTests(PaymentFixture, TestCase):
    def setUp(self):
        super().setUp()
        self.booking, self.payment = services.start_payment(self.user, self.hold.pk)

    def test_failed_attempt_keeps_seats_for_retry(self):
        booking = services.mark_failed(self.payment.provider_order_id, "Card declined", self.user)
        self.assertEqual(booking.status, Booking.Status.PENDING)
        self.payment.refresh_from_db()
        self.assertEqual(
            (self.payment.status, self.payment.failure_reason), ("FAILED", "Card declined")
        )
        self.assertEqual(self.statuses("A1")["A1"], "RESERVED")
        _, retry = services.start_payment(self.user, self.hold.pk)
        self.assertEqual(retry.attempt_number, 2)

    def test_final_failed_attempt_releases_seats(self):
        services.mark_failed(self.payment.provider_order_id, "declined")
        for _ in range(2):
            _, payment = services.start_payment(self.user, self.hold.pk)
            booking = services.mark_failed(payment.provider_order_id, "declined")
        self.assertEqual(booking.status, Booking.Status.FAILED)
        self.assertEqual(self.statuses("A1", "J1"), {"A1": "AVAILABLE", "J1": "AVAILABLE"})

    def test_failure_after_hold_expiry_expires_booking(self):
        SeatHold.objects.filter(pk=self.hold.pk).update(expires_at=timezone.now())
        booking = services.mark_failed(self.payment.provider_order_id, "declined")
        self.assertEqual(booking.status, Booking.Status.EXPIRED)

    def test_cancelled_payment_can_be_retried(self):
        booking = services.cancel_payment(self.user, self.payment.provider_order_id)
        self.payment.refresh_from_db()
        self.assertEqual(self.payment.status, Payment.Status.CANCELLED)
        self.assertEqual(booking.status, Booking.Status.PENDING)
        _, retry = services.start_payment(self.user, self.hold.pk)
        self.assertEqual(retry.attempt_number, 2)

    def test_cancel_by_other_user(self):
        with self.assertRaises(services.PaymentError):
            services.cancel_payment(make_user(), self.payment.provider_order_id)

    def test_release_frees_seats(self):
        services.release_booking(self.user, self.booking.booking_ref)
        self.booking.refresh_from_db()
        self.assertEqual(self.booking.status, Booking.Status.FAILED)
        self.assertEqual(self.statuses("A1", "J1"), {"A1": "AVAILABLE", "J1": "AVAILABLE"})

    def test_late_failure_does_not_undo_success(self):
        services.confirm_payment(self.payment.pk, "pay_9", {})
        services.mark_failed(self.payment.provider_order_id, "late event")
        self.payment.refresh_from_db()
        self.assertEqual(self.payment.status, Payment.Status.SUCCESS)

    def test_expire_pending_bookings(self):
        SeatHold.objects.filter(pk=self.hold.pk).update(expires_at=timezone.now())
        self.assertEqual(services.expire_pending_bookings(), 1)
        self.booking.refresh_from_db()
        self.assertEqual(self.booking.status, Booking.Status.EXPIRED)


class CancelBookingTests(PaymentFixture, TestCase):
    def setUp(self):
        super().setUp()
        self.booking, self.payment = services.start_payment(self.user, self.hold.pk)
        self.booking, _ = services.confirm_payment(self.payment.pk, "pay_1", {})

    def test_cancel_frees_seats_and_refunds(self):
        with self.captureOnCommitCallbacks(execute=True):
            services.cancel_booking(self.user, self.booking.booking_ref)
        self.booking.refresh_from_db()
        self.assertEqual(self.booking.status, Booking.Status.REFUNDED)
        self.assertIsNotNone(self.booking.cancelled_at)
        self.assertEqual(self.statuses("A1", "J1"), {"A1": "AVAILABLE", "J1": "AVAILABLE"})
        refund = Refund.objects.get()
        self.assertEqual(refund.amount, Decimal("520.00"))
        self.refund_api.assert_called_once_with("pay_1", 52000, mock.ANY)

    def test_cannot_cancel_after_cutoff(self):
        with freeze_time(self.show.start_time - timedelta(hours=1)):
            with self.assertRaisesMessage(services.PaymentError, "2 hours"):
                services.cancel_booking(self.user, self.booking.booking_ref)

    def test_refund_api_failure_is_retried_by_reconcile(self):
        self.refund_api.side_effect = gateway.GatewayError("timeout")
        with self.captureOnCommitCallbacks(execute=True):
            services.cancel_booking(self.user, self.booking.booking_ref)
        refund = Refund.objects.get()
        self.assertEqual(refund.status, Refund.Status.FAILED)
        self.booking.refresh_from_db()
        self.assertEqual(self.booking.status, Booking.Status.CANCELLED)

        self.refund_api.side_effect = lambda *a: {"id": "rfnd_ok", "status": "processed"}
        services.reconcile_payments()
        refund.refresh_from_db()
        self.assertEqual((refund.status, refund.provider_refund_id), ("PROCESSED", "rfnd_ok"))
        self.booking.refresh_from_db()
        self.assertEqual(self.booking.status, Booking.Status.REFUNDED)


class ReconcileTests(PaymentFixture, TestCase):
    def test_finds_captured_payment_that_never_reported_back(self):
        booking, payment = services.start_payment(self.user, self.hold.pk)
        Payment.objects.filter(pk=payment.pk).update(
            created_at=timezone.now() - timedelta(minutes=15)
        )
        with mock.patch("payments.gateway.order_payments") as order_payments:
            order_payments.return_value = [
                {"id": "pay_x", "status": "failed", "amount": payment.amount_paise},
                remote_payment(payment, "pay_y"),
            ]
            result = services.reconcile_payments()
        self.assertEqual(result["confirmed"], 1)
        booking.refresh_from_db()
        self.assertEqual(booking.status, Booking.Status.CONFIRMED)

    def test_marks_all_failed_order_as_failed(self):
        _, payment = services.start_payment(self.user, self.hold.pk)
        Payment.objects.filter(pk=payment.pk).update(
            created_at=timezone.now() - timedelta(minutes=15)
        )
        with mock.patch("payments.gateway.order_payments") as order_payments:
            order_payments.return_value = [{"id": "pay_x", "status": "failed"}]
            services.reconcile_payments()
        payment.refresh_from_db()
        self.assertEqual(payment.status, Payment.Status.FAILED)


class LoadtestRefundMigrationTests(PaymentFixture, TestCase):
    def test_fixes_seeded_refunds_and_leaves_real_ones(self):
        from importlib import import_module

        from django.apps import apps

        migration = import_module("payments.migrations.0002_fix_loadtest_refunds")
        booking, payment = services.start_payment(self.user, self.hold.pk)
        fake = Payment.objects.create(
            booking=booking,
            provider_order_id="order_lt_1",
            provider_payment_id="pay_lt_1",
            amount=payment.amount,
            attempt_number=9,
            status=Payment.Status.SUCCESS,
        )
        stuck = Refund.objects.create(
            payment=fake, amount=fake.amount, status=Refund.Status.FAILED, error="x", reason="r"
        )
        real = Refund.objects.create(
            payment=payment, amount=payment.amount, status=Refund.Status.FAILED, reason="r"
        )

        migration.fix_loadtest_refunds(apps, None)

        stuck.refresh_from_db()
        real.refresh_from_db()
        self.assertEqual(stuck.provider_refund_id, f"rfnd_lt_{fake.pk}")
        self.assertEqual(stuck.status, Refund.Status.PENDING)
        self.assertEqual(stuck.error, "")
        self.assertIsNone(real.provider_refund_id)
        self.assertEqual(real.status, Refund.Status.FAILED)
