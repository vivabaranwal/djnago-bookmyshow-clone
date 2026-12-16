import hashlib
import hmac
import itertools
import json
from decimal import Decimal
from unittest import mock

from django.test import override_settings

from bookings.models import ShowSeat
from bookings.services import seat_service
from movies.tests.factories import make_movie, make_show, make_user

KEY_ID = "rzp_test_dummykey"
KEY_SECRET = "test_secret_123"
WEBHOOK_SECRET = "webhook_secret_456"
_ids = itertools.count(1)

razorpay_settings = override_settings(
    RAZORPAY_KEY_ID=KEY_ID,
    RAZORPAY_KEY_SECRET=KEY_SECRET,
    RAZORPAY_WEBHOOK_SECRET=WEBHOOK_SECRET,
)


def sign_payment(order_id, payment_id, secret=KEY_SECRET):
    message = f"{order_id}|{payment_id}".encode()
    return hmac.new(secret.encode(), message, hashlib.sha256).hexdigest()


def sign_body(body, secret=WEBHOOK_SECRET):
    return hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()


def fake_order(amount_paise, receipt, notes):
    return {
        "id": f"order_{next(_ids)}",
        "entity": "order",
        "amount": amount_paise,
        "currency": "INR",
        "receipt": receipt,
        "status": "created",
        "notes": notes,
    }


def remote_payment(payment, payment_id, status="captured", **extra):
    return {
        "id": payment_id,
        "entity": "payment",
        "order_id": payment.provider_order_id,
        "amount": payment.amount_paise,
        "currency": "INR",
        "status": status,
        "method": "card",
        "card": {"last4": "1111", "network": "Visa"},
        "email": "someone@example.com",
        "contact": "+919999999999",
        **extra,
    }


def fake_refund(payment_id, amount_paise, notes):
    return {"id": f"rfnd_{next(_ids)}", "amount": amount_paise, "status": "processed"}


class PaymentFixture:
    """A show with a user holding two seats (A1 Silver, J1 Premium at base price 200)."""

    def setUp(self):
        super().setUp()
        self.settings_override = razorpay_settings
        self.settings_override.enable()
        self.addCleanup(self.settings_override.disable)
        patcher = mock.patch("payments.gateway.create_order", side_effect=fake_order)
        self.create_order = patcher.start()
        self.addCleanup(patcher.stop)
        patcher = mock.patch("payments.gateway.refund_payment", side_effect=fake_refund)
        self.refund_api = patcher.start()
        self.addCleanup(patcher.stop)

        self.user = make_user("payer")
        self.show = make_show(make_movie(), base_price=Decimal("200.00"))
        self.seat_ids = {
            r.seat.label: r.pk
            for r in ShowSeat.objects.filter(show=self.show).select_related("seat")
        }
        self.hold = seat_service.hold_seats(
            self.user, self.show, [self.seat_ids["A1"], self.seat_ids["J1"]]
        )

    def statuses(self, *labels):
        rows = ShowSeat.objects.filter(pk__in=[self.seat_ids[x] for x in labels]).select_related(
            "seat"
        )
        return {r.seat.label: r.status for r in rows}

    def webhook(self, client, event, entity_key, entity, event_id=None, secret=WEBHOOK_SECRET):
        body = json.dumps(
            {"event": event, "payload": {entity_key: {"entity": entity}}, "created_at": 1}
        ).encode()
        return client.post(
            "/payments/webhook/razorpay/",
            data=body,
            content_type="application/json",
            HTTP_X_RAZORPAY_SIGNATURE=sign_body(body, secret),
            HTTP_X_RAZORPAY_EVENT_ID=event_id or f"evt_{next(_ids)}",
        )
