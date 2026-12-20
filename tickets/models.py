from django.db import models


class Ticket(models.Model):
    """The PDF ticket of a booking and the state of its confirmation email.

    The PDF is kept in the database rather than the media bucket: the bucket is public,
    a ticket holds personal details, and the file is small (about 40 KB).
    """

    class EmailStatus(models.TextChoices):
        NOT_REQUESTED = "NOT_REQUESTED", "Not requested"
        PENDING = "PENDING", "Pending"
        SENT = "SENT", "Sent"
        FAILED = "FAILED", "Failed"

    booking = models.OneToOneField(
        "bookings.Booking", on_delete=models.CASCADE, related_name="ticket"
    )
    pdf_file = models.BinaryField(null=True, blank=True, editable=False)
    generated_at = models.DateTimeField(null=True, blank=True)
    email_status = models.CharField(
        max_length=14, choices=EmailStatus.choices, default=EmailStatus.NOT_REQUESTED
    )
    email_attempts = models.PositiveSmallIntegerField(default=0)
    last_error = models.TextField(blank=True)
    sent_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        indexes = [models.Index(fields=["email_status", "updated_at"], name="ticket_email_idx")]

    def __str__(self):
        return f"Ticket {self.booking_id}"
