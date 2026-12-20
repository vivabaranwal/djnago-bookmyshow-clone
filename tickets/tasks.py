from smtplib import SMTPException

from celery import shared_task

from bookings.models import Booking

from . import services

# ConnectionError and the SMTP errors are subclasses of OSError in Python 3, but they are
# listed so the intent is clear.
RETRY_ON = (SMTPException, ConnectionError, OSError)


@shared_task(acks_late=True)
def generate_ticket_pdf(booking_id):
    booking = Booking.objects.get(pk=booking_id)
    services.ensure_pdf(services.ticket_for(booking))
    return booking_id


@shared_task(
    bind=True,
    autoretry_for=RETRY_ON,
    retry_backoff=True,
    retry_backoff_max=600,
    retry_jitter=True,
    max_retries=5,
    acks_late=True,
)
def send_ticket_email(self, booking_id):
    try:
        return services.send_ticket_email(booking_id)
    except RETRY_ON as exc:
        services.record_failure(booking_id, exc, final=self.request.retries >= self.max_retries)
        raise


@shared_task(
    bind=True,
    autoretry_for=RETRY_ON,
    retry_backoff=True,
    retry_backoff_max=600,
    max_retries=5,
    acks_late=True,
)
def send_cancellation_email(self, booking_id):
    return services.send_cancellation_email(booking_id)


@shared_task
def sweep_ticket_emails():
    return services.sweep()
