import io
import time
from datetime import timedelta
from smtplib import SMTPException, SMTPServerDisconnected
from unittest import mock

import zxingcpp
from django.contrib.auth import get_user_model
from django.core import mail
from django.core.mail import EmailMultiAlternatives
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone
from kombu.exceptions import OperationalError
from PIL import Image
from pypdf import PdfReader

from bookings.models import Booking
from movies.tests.factories import make_user
from payments import services as payments
from payments.tests.helpers import PaymentFixture
from tickets import pdf, services, tasks
from tickets.models import Ticket


class TicketFixture(PaymentFixture):
    def setUp(self):
        super().setUp()
        self.booking, self.payment = payments.start_payment(self.user, self.hold.pk)

    def confirm(self):
        with self.captureOnCommitCallbacks(execute=True):
            booking, outcome = payments.confirm_payment(self.payment.pk, "pay_TEST123", {})
        self.booking = booking
        return outcome

    def ticket(self):
        return Ticket.objects.get(booking=self.booking)


class PdfTests(TicketFixture, TestCase):
    def setUp(self):
        super().setUp()
        self.confirm()
        self.content = bytes(self.ticket().pdf_file)
        self.page = PdfReader(io.BytesIO(self.content)).pages[0]

    def test_pdf_has_every_detail(self):
        text = self.page.extract_text()
        show = self.booking.show
        for expected in [
            self.booking.booking_ref,
            "pay_TEST123",
            show.movie.title,
            show.screen.theater.name,
            show.screen.name,
            "Silver: A1",
            "Premium: J1",
            f"INR {self.booking.total_amount:,.2f}",
            "payer",
            "Issued",
        ]:
            self.assertIn(expected, text)

    def test_qr_code_opens_a_signed_verification_url(self):
        images = [Image.open(io.BytesIO(image.data)) for image in self.page.images]
        decoded = [r.text for image in images for r in zxingcpp.read_barcodes(image)]
        url = pdf.verify_url(self.booking.booking_ref)
        self.assertEqual(decoded, [url])
        self.assertNotIn("payer", url)
        ref, signature = url.rstrip("/").split("/")[-2:]
        self.assertTrue(pdf.signature_is_valid(ref, signature))

    def test_tampered_signature_is_rejected(self):
        signature = pdf.signature(self.booking.booking_ref)
        tampered = signature[:-1] + ("A" if signature[-1] != "A" else "B")
        self.assertFalse(pdf.signature_is_valid(self.booking.booking_ref, tampered))
        other_ref = "BMS-20260101-ZZZZZZ"
        self.assertFalse(pdf.signature_is_valid(other_ref, signature))
        response = self.client.get(
            reverse("ticket_verify", args=[self.booking.booking_ref, tampered])
        )
        self.assertContains(response, "INVALID", status_code=404)
        self.assertNotContains(response, self.booking.show.movie.title, status_code=404)

    def test_rebuilding_gives_the_same_file(self):
        ticket = self.ticket()
        Ticket.objects.filter(pk=ticket.pk).update(pdf_file=None)
        ticket.refresh_from_db()
        self.assertEqual(services.ensure_pdf(ticket), self.content)


class EmailTests(TicketFixture, TestCase):
    def test_confirmation_emails_the_ticket_once(self):
        self.assertEqual(self.confirm(), payments.CONFIRMED)
        self.assertEqual(len(mail.outbox), 1)
        message = mail.outbox[0]
        self.assertEqual(message.to, ["payer@example.com"])
        self.assertEqual(
            message.subject,
            f"Your ticket for {self.booking.show.movie.title} | {self.booking.booking_ref}",
        )
        self.assertIn(self.booking.booking_ref, message.body)
        self.assertEqual(message.alternatives[0].mimetype, "text/html")
        name, content, mimetype = message.attachments[0]
        self.assertEqual(name, f"ticket-{self.booking.booking_ref}.pdf")
        self.assertEqual(mimetype, "application/pdf")
        self.assertTrue(content.startswith(b"%PDF"))
        ticket = self.ticket()
        self.assertEqual(ticket.email_status, Ticket.EmailStatus.SENT)
        self.assertEqual(ticket.email_attempts, 1)
        self.assertIsNotNone(ticket.sent_at)

        tasks.send_ticket_email.delay(self.booking.pk)  # a duplicate or late retry
        self.assertEqual(len(mail.outbox), 1)

    def test_smtp_failure_is_retried_until_it_works(self):
        failures = [SMTPServerDisconnected("down"), ConnectionError("reset"), 1]
        with mock.patch.object(EmailMultiAlternatives, "send", side_effect=failures) as send:
            self.confirm()
        self.assertEqual(send.call_count, 3)
        ticket = self.ticket()
        self.assertEqual(ticket.email_status, Ticket.EmailStatus.SENT)
        self.assertEqual(ticket.email_attempts, 3)
        self.assertEqual(ticket.last_error, "")

    def test_status_is_failed_after_the_last_retry(self):
        with mock.patch.object(EmailMultiAlternatives, "send", side_effect=SMTPException("no")):
            outcome = self.confirm()
        self.assertEqual(outcome, payments.CONFIRMED)
        ticket = self.ticket()
        self.assertEqual(ticket.email_status, Ticket.EmailStatus.FAILED)
        self.assertEqual(ticket.email_attempts, 6)  # first try + 5 retries
        self.assertIn("SMTPException", ticket.last_error)
        self.booking.refresh_from_db()
        self.assertEqual(self.booking.status, Booking.Status.CONFIRMED)

    def test_booking_never_waits_for_a_broken_email(self):
        with mock.patch.object(EmailMultiAlternatives, "send", side_effect=RuntimeError("bug")):
            started = time.monotonic()
            outcome = self.confirm()
        self.assertLess(time.monotonic() - started, 5)
        self.assertEqual(outcome, payments.CONFIRMED)
        self.assertEqual(self.ticket().email_status, Ticket.EmailStatus.PENDING)

    def test_broker_down_does_not_break_the_booking(self):
        with mock.patch("celery.chain") as chain:
            chain.return_value.apply_async.side_effect = OperationalError("Redis is down")
            with self.assertLogs("tickets.services", level="ERROR"):
                outcome = self.confirm()
        self.assertEqual(outcome, payments.CONFIRMED)
        self.booking.refresh_from_db()
        self.assertEqual(self.booking.status, Booking.Status.CONFIRMED)
        self.assertEqual(self.ticket().email_status, Ticket.EmailStatus.PENDING)
        self.assertEqual(len(mail.outbox), 0)

    def test_cancellation_sends_a_short_email(self):
        self.confirm()
        with self.captureOnCommitCallbacks(execute=True):
            payments.cancel_booking(self.user, self.booking.booking_ref)
        self.assertEqual(len(mail.outbox), 2)
        self.assertTrue(mail.outbox[1].subject.startswith("Booking cancelled:"))
        self.assertIn("refund", mail.outbox[1].body)

    def test_user_without_email_gets_none(self):
        get_user_model().objects.filter(pk=self.user.pk).update(email="")
        self.assertEqual(self.confirm(), payments.CONFIRMED)
        self.assertEqual(len(mail.outbox), 0)
        self.assertEqual(self.ticket().email_status, Ticket.EmailStatus.NOT_REQUESTED)

    def test_plain_text_email_is_not_html_escaped(self):
        movie = self.booking.show.movie
        movie.title = "Schindler's List"
        movie.save()
        self.confirm()
        self.assertIn("Schindler's List", mail.outbox[0].body)


class SweepTests(TicketFixture, TestCase):
    def setUp(self):
        super().setUp()
        with mock.patch("celery.chain") as chain:  # the broker is down at confirmation
            chain.return_value.apply_async.side_effect = OperationalError("down")
            with self.assertLogs("tickets.services", level="ERROR"):
                self.confirm()

    def age(self, **delta):
        Ticket.objects.filter(booking=self.booking).update(
            updated_at=timezone.now() - timedelta(**delta)
        )

    def test_sweep_sends_leftover_emails(self):
        self.age(minutes=15)
        self.assertEqual(services.sweep(), 1)
        self.assertEqual(len(mail.outbox), 1)
        self.assertEqual(self.ticket().email_status, Ticket.EmailStatus.SENT)
        self.age(minutes=15)
        self.assertEqual(services.sweep(), 0)

    def test_sweep_skips_recent_old_and_exhausted_tickets(self):
        self.assertEqual(services.sweep(), 0)  # still inside the first attempt's window
        self.age(minutes=15)
        Ticket.objects.filter(booking=self.booking).update(
            email_attempts=services.MAX_TOTAL_ATTEMPTS
        )
        self.age(minutes=15)
        self.assertEqual(services.sweep(), 0)
        Ticket.objects.filter(booking=self.booking).update(email_attempts=0)
        Booking.objects.filter(pk=self.booking.pk).update(
            confirmed_at=timezone.now() - timedelta(hours=25)
        )
        self.age(minutes=15)
        self.assertEqual(services.sweep(), 0)
        self.assertEqual(len(mail.outbox), 0)

    def test_admin_resend(self):
        self.age(minutes=15)
        services.sweep()
        services.resend(Ticket.objects.filter(booking=self.booking))
        self.assertEqual(len(mail.outbox), 2)


class DownloadTests(TicketFixture, TestCase):
    def setUp(self):
        super().setUp()
        self.confirm()
        self.url = reverse("ticket_download", args=[self.booking.booking_ref])

    def test_owner_downloads_the_pdf(self):
        self.client.force_login(self.user)
        response = self.client.get(self.url)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response["Content-Type"], "application/pdf")
        self.assertEqual(
            response["Content-Disposition"],
            f'attachment; filename="ticket-{self.booking.booking_ref}.pdf"',
        )
        self.assertTrue(response.content.startswith(b"%PDF"))

    def test_other_users_get_404_and_anonymous_users_log_in(self):
        self.client.force_login(make_user("stranger"))
        self.assertEqual(self.client.get(self.url).status_code, 404)
        self.client.logout()
        response = self.client.get(self.url)
        self.assertRedirects(
            response, f"{reverse('login')}?next={self.url}", fetch_redirect_response=False
        )

    def test_staff_can_download(self):
        self.client.force_login(make_user("staff", is_staff=True))
        self.assertEqual(self.client.get(self.url).status_code, 200)

    def test_missing_file_is_rebuilt(self):
        Ticket.objects.filter(booking=self.booking).delete()
        self.client.force_login(self.user)
        self.assertEqual(self.client.get(self.url).status_code, 200)
        self.assertTrue(self.ticket().pdf_file)

    def test_cancelled_booking_has_no_ticket(self):
        payments.cancel_booking(self.user, self.booking.booking_ref)
        self.client.force_login(self.user)
        self.assertEqual(self.client.get(self.url).status_code, 404)

    def test_history_and_detail_link_to_the_ticket(self):
        self.client.force_login(self.user)
        self.assertContains(self.client.get(reverse("history")), self.url)
        self.assertContains(
            self.client.get(reverse("booking_detail", args=[self.booking.booking_ref])), self.url
        )


class VerifyTests(TicketFixture, TestCase):
    def setUp(self):
        super().setUp()
        self.confirm()
        ref = self.booking.booking_ref
        self.url = reverse("ticket_verify", args=[ref, pdf.signature(ref)])
        self.check_in_url = reverse("ticket_check_in", args=[ref, pdf.signature(ref)])
        self.staff = make_user("gate", is_staff=True)

    def test_valid_ticket_shows_show_details_but_not_the_customer(self):
        response = self.client.get(self.url)
        self.assertContains(response, "VALID")
        self.assertContains(response, self.booking.show.movie.title)
        self.assertContains(response, "A1")
        self.assertNotContains(response, "payer")
        self.assertNotContains(response, "Mark as used")

    def test_staff_check_in_once(self):
        self.client.force_login(self.staff)
        self.assertContains(self.client.get(self.url), "Mark as used")
        self.client.post(self.check_in_url)
        self.booking.refresh_from_db()
        self.assertIsNotNone(self.booking.checked_in_at)
        first = self.booking.checked_in_at
        self.assertContains(self.client.get(self.url), "ALREADY USED")
        self.client.post(self.check_in_url)
        self.booking.refresh_from_db()
        self.assertEqual(self.booking.checked_in_at, first)

    def test_customers_cannot_check_in(self):
        self.client.force_login(self.user)
        response = self.client.post(self.check_in_url)
        self.assertEqual(response.status_code, 302)
        self.assertIn(reverse("admin:login"), response["Location"])
        self.booking.refresh_from_db()
        self.assertIsNone(self.booking.checked_in_at)

    def test_check_in_needs_post(self):
        self.client.force_login(self.staff)
        self.assertEqual(self.client.get(self.check_in_url).status_code, 405)

    def test_cancelled_ticket(self):
        payments.cancel_booking(self.user, self.booking.booking_ref)
        response = self.client.get(self.url)
        self.assertContains(response, "CANCELLED")
        self.client.force_login(self.staff)
        self.client.post(self.check_in_url)
        self.booking.refresh_from_db()
        self.assertIsNone(self.booking.checked_in_at)
