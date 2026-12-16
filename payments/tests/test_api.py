from unittest import mock

from django.test import TestCase
from django.urls import reverse
from rest_framework.test import APIClient

from bookings.models import Booking, ShowSeat
from movies.tests.factories import make_user
from payments import services
from payments.models import Payment, Refund, WebhookEvent

from .helpers import KEY_SECRET, PaymentFixture, remote_payment, sign_payment


class PaymentApiTests(PaymentFixture, TestCase):
    def setUp(self):
        super().setUp()
        self.api = APIClient()
        self.api.force_authenticate(self.user)

    def start(self):
        return self.api.post(
            reverse("api_payment_start"), {"hold_id": str(self.hold.pk)}, format="json"
        )

    def test_start_returns_public_key_only(self):
        response = self.start()
        self.assertEqual(response.status_code, 201)
        self.assertEqual(response.data["amount"], 52000)
        self.assertTrue(response.data["key_id"].startswith("rzp_test_"))
        self.assertNotIn(KEY_SECRET, str(response.content))

    def test_client_amount_is_ignored(self):
        response = self.api.post(
            reverse("api_payment_start"),
            {"hold_id": str(self.hold.pk), "amount": 1},
            format="json",
        )
        self.assertEqual(response.data["amount"], 52000)

    def test_login_required(self):
        self.assertIn(APIClient().post(reverse("api_payment_start")).status_code, (401, 403))

    def test_verify_flow(self):
        order_id = self.start().data["order_id"]
        payment = Payment.objects.get(provider_order_id=order_id)
        with mock.patch(
            "payments.gateway.fetch_payment", return_value=remote_payment(payment, "pay_1")
        ):
            response = self.api.post(
                reverse("api_payment_verify"),
                {
                    "razorpay_order_id": order_id,
                    "razorpay_payment_id": "pay_1",
                    "razorpay_signature": sign_payment(order_id, "pay_1"),
                },
                format="json",
            )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data["outcome"], "confirmed")
        self.assertEqual(response.data["redirect"], f"/bookings/{response.data['booking_ref']}/")

    def test_verify_with_bad_signature(self):
        order_id = self.start().data["order_id"]
        response = self.api.post(
            reverse("api_payment_verify"),
            {
                "razorpay_order_id": order_id,
                "razorpay_payment_id": "pay_1",
                "razorpay_signature": "bad",
            },
            format="json",
        )
        self.assertEqual(response.status_code, 400)

    def test_cancel_then_failed_report_retry_state(self):
        order_id = self.start().data["order_id"]
        response = self.api.post(
            reverse("api_payment_cancel"), {"razorpay_order_id": order_id}, format="json"
        )
        self.assertEqual(response.data["attempts_left"], 2)
        self.assertTrue(response.data["can_retry"])
        order_id = self.start().data["order_id"]
        response = self.api.post(
            reverse("api_payment_failed"),
            {"razorpay_order_id": order_id, "reason": "Card declined"},
            format="json",
        )
        self.assertEqual(response.data["attempts_left"], 1)
        self.assertEqual(
            Payment.objects.get(provider_order_id=order_id).failure_reason, "Card declined"
        )

    def test_release(self):
        ref = self.start().data["booking_ref"]
        url = reverse("api_booking_release", args=[ref])
        self.assertEqual(self.api.post(url).status_code, 204)
        self.assertFalse(ShowSeat.objects.filter(status=ShowSeat.Status.RESERVED).exists())

    def test_history_is_private(self):
        booking, payment = services.start_payment(self.user, self.hold.pk)
        other = APIClient()
        other.force_authenticate(make_user("nosy"))
        self.assertEqual(other.get(reverse("api_booking_history")).data["count"], 0)
        self.assertEqual(other.get(reverse("api_payment_history")).data["count"], 0)
        mine = self.api.get(reverse("api_payment_history")).data["results"]
        self.assertEqual(mine[0]["booking_ref"], booking.booking_ref)
        filtered = self.api.get(reverse("api_booking_history"), {"status": "CONFIRMED"})
        self.assertEqual(filtered.data["count"], 0)


class WebhookTests(PaymentFixture, TestCase):
    def setUp(self):
        super().setUp()
        self.booking, self.payment = services.start_payment(self.user, self.hold.pk)

    def test_rejects_bad_signature(self):
        entity = remote_payment(self.payment, "pay_1")
        response = self.webhook(self.client, "payment.captured", "payment", entity, secret="nope")
        self.assertEqual(response.status_code, 400)
        self.assertFalse(WebhookEvent.objects.exists())
        self.booking.refresh_from_db()
        self.assertEqual(self.booking.status, Booking.Status.PENDING)

    def test_rejects_missing_signature(self):
        response = self.client.post(
            reverse("razorpay_webhook"), data=b"{}", content_type="application/json"
        )
        self.assertEqual(response.status_code, 400)

    def test_captured_delivered_three_times_books_once(self):
        entity = remote_payment(self.payment, "pay_1")
        for _ in range(3):
            response = self.webhook(self.client, "payment.captured", "payment", entity, "evt_same")
            self.assertEqual(response.status_code, 200)
        self.assertEqual(WebhookEvent.objects.count(), 1)
        self.booking.refresh_from_db()
        self.assertEqual(self.booking.status, Booking.Status.CONFIRMED)
        self.assertEqual(ShowSeat.objects.filter(status=ShowSeat.Status.BOOKED).count(), 2)

    def test_callback_plus_webhook_books_once(self):
        entity = remote_payment(self.payment, "pay_1")
        services.confirm_payment(self.payment.pk, "pay_1", entity, signature_verified=True)
        self.webhook(self.client, "payment.captured", "payment", entity)
        self.webhook(self.client, "order.paid", "payment", entity)
        self.assertEqual(Booking.objects.filter(status=Booking.Status.CONFIRMED).count(), 1)
        self.assertEqual(ShowSeat.objects.filter(status=ShowSeat.Status.BOOKED).count(), 2)
        self.assertFalse(Refund.objects.exists())

    def test_webhook_amount_mismatch_is_ignored(self):
        entity = remote_payment(self.payment, "pay_1", amount=100)
        self.webhook(self.client, "payment.captured", "payment", entity)
        self.booking.refresh_from_db()
        self.assertEqual(self.booking.status, Booking.Status.PENDING)

    def test_payment_failed_event(self):
        entity = remote_payment(
            self.payment, "pay_1", status="failed", error_description="Bank declined"
        )
        self.webhook(self.client, "payment.failed", "payment", entity)
        self.payment.refresh_from_db()
        self.assertEqual(
            (self.payment.status, self.payment.failure_reason), ("FAILED", "Bank declined")
        )

    def test_refund_processed_event(self):
        services.confirm_payment(self.payment.pk, "pay_1", {})
        self.refund_api.side_effect = lambda *a: {"id": "rfnd_1", "status": "pending"}
        with self.captureOnCommitCallbacks(execute=True):
            services.cancel_booking(self.user, self.booking.booking_ref)
        self.assertEqual(Refund.objects.get().status, Refund.Status.PENDING)
        self.webhook(self.client, "refund.processed", "refund", {"id": "rfnd_1"})
        self.assertEqual(Refund.objects.get().status, Refund.Status.PROCESSED)
        self.booking.refresh_from_db()
        self.assertEqual(self.booking.status, Booking.Status.REFUNDED)


class HistoryPageTests(PaymentFixture, TestCase):
    def setUp(self):
        super().setUp()
        self.booking, self.payment = services.start_payment(self.user, self.hold.pk)
        services.confirm_payment(self.payment.pk, "pay_77", {})

    def test_owner_sees_bookings_and_payments(self):
        self.client.force_login(self.user)
        page = self.client.get(reverse("history"))
        self.assertContains(page, self.booking.booking_ref)
        page = self.client.get(reverse("history"), {"tab": "payments"})
        self.assertContains(page, "pay_77")
        page = self.client.get(reverse("history"), {"status": "CANCELLED"})
        self.assertNotContains(page, self.booking.booking_ref)

    def test_other_user_sees_nothing(self):
        self.client.force_login(make_user("nosy"))
        self.assertNotContains(self.client.get(reverse("history")), self.booking.booking_ref)
        detail = reverse("booking_detail", args=[self.booking.booking_ref])
        self.assertEqual(self.client.get(detail).status_code, 404)

    def test_detail_and_cancel(self):
        self.client.force_login(self.user)
        detail = reverse("booking_detail", args=[self.booking.booking_ref])
        self.assertContains(self.client.get(detail), "Cancel booking")
        with self.captureOnCommitCallbacks(execute=True):
            response = self.client.post(reverse("cancel_booking", args=[self.booking.booking_ref]))
        self.assertRedirects(response, detail)
        self.booking.refresh_from_db()
        self.assertEqual(self.booking.status, Booking.Status.REFUNDED)
