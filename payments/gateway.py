"""Thin wrapper around the Razorpay SDK. Tests patch these functions."""

import razorpay
from django.conf import settings


class GatewayError(Exception):
    pass


def _client():
    if not settings.RAZORPAY_KEY_ID or not settings.RAZORPAY_KEY_SECRET:
        raise GatewayError("Razorpay keys are not configured.")
    return razorpay.Client(auth=(settings.RAZORPAY_KEY_ID, settings.RAZORPAY_KEY_SECRET))


def _call(func, *args, **kwargs):
    try:
        return func(*args, **kwargs)
    except razorpay.errors.SignatureVerificationError:
        raise
    except Exception as exc:
        raise GatewayError(str(exc)) from exc


def create_order(amount_paise, receipt, notes):
    client = _client()
    data = {"amount": amount_paise, "currency": "INR", "receipt": receipt, "notes": notes}
    return _call(client.order.create, data=data)


def fetch_payment(payment_id):
    return _call(_client().payment.fetch, payment_id)


def capture_payment(payment_id, amount_paise):
    return _call(_client().payment.capture, payment_id, amount_paise, {"currency": "INR"})


def order_payments(order_id):
    return _call(_client().order.payments, order_id).get("items", [])


def refund_payment(payment_id, amount_paise, notes):
    return _call(_client().payment.refund, payment_id, {"amount": amount_paise, "notes": notes})


def payment_signature_valid(order_id, payment_id, signature):
    """HMAC-SHA256 of 'order_id|payment_id' with the key secret, as Razorpay documents."""
    params = {
        "razorpay_order_id": order_id,
        "razorpay_payment_id": payment_id,
        "razorpay_signature": signature,
    }
    if not settings.RAZORPAY_KEY_SECRET or not signature:
        return False
    try:
        _utility().verify_payment_signature(params)
    except razorpay.errors.SignatureVerificationError:
        return False
    return True


def webhook_signature_valid(body, signature):
    if not settings.RAZORPAY_WEBHOOK_SECRET or not signature:
        return False
    try:
        _utility().verify_webhook_signature(
            body.decode(), signature, settings.RAZORPAY_WEBHOOK_SECRET
        )
    except (razorpay.errors.SignatureVerificationError, UnicodeDecodeError):
        return False
    return True


def _utility():
    client = razorpay.Client(auth=(settings.RAZORPAY_KEY_ID, settings.RAZORPAY_KEY_SECRET))
    return client.utility
