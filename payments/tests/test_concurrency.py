import threading
from unittest import mock

from django.db import close_old_connections, connection
from django.test import TransactionTestCase

from bookings.models import Booking, ShowSeat
from payments import services
from payments.models import Payment, Refund

from .helpers import PaymentFixture, remote_payment


class ConcurrentConfirmationTests(PaymentFixture, TransactionTestCase):
    def test_ten_simultaneous_confirmations_book_once(self):
        _, payment = services.start_payment(self.user, self.hold.pk)
        entity = remote_payment(payment, "pay_1")
        barrier = threading.Barrier(10)
        outcomes = []

        def confirm():
            try:
                barrier.wait(timeout=30)
                outcomes.append(services.confirm_payment(payment.pk, "pay_1", entity)[1])
            finally:
                connection.close()

        with mock.patch("payments.services.transaction.on_commit"):
            threads = [threading.Thread(target=confirm) for _ in range(10)]
            for thread in threads:
                thread.start()
            for thread in threads:
                thread.join(timeout=60)
                self.assertFalse(thread.is_alive(), "a worker thread is stuck")
        close_old_connections()

        self.assertEqual(outcomes.count(services.CONFIRMED), 1)
        self.assertEqual(outcomes.count(services.ALREADY_PROCESSED), 9)
        self.assertEqual(Booking.objects.filter(status=Booking.Status.CONFIRMED).count(), 1)
        self.assertEqual(ShowSeat.objects.filter(status=ShowSeat.Status.BOOKED).count(), 2)
        self.assertEqual(Payment.objects.filter(status=Payment.Status.SUCCESS).count(), 1)
        self.assertFalse(Refund.objects.exists())
