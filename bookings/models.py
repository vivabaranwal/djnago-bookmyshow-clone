import secrets
import string

from django.conf import settings
from django.db import models
from django.utils import timezone

REF_ALPHABET = string.ascii_uppercase + string.digits


def new_booking_ref():
    suffix = "".join(secrets.choice(REF_ALPHABET) for _ in range(6))
    return f"BMS-{timezone.localdate():%Y%m%d}-{suffix}"


class Booking(models.Model):
    class Status(models.TextChoices):
        PENDING = "PENDING", "Pending"
        CONFIRMED = "CONFIRMED", "Confirmed"
        FAILED = "FAILED", "Failed"
        CANCELLED = "CANCELLED", "Cancelled"
        REFUNDED = "REFUNDED", "Refunded"
        EXPIRED = "EXPIRED", "Expired"

    booking_ref = models.CharField(max_length=24, unique=True, editable=False)
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="bookings"
    )
    show = models.ForeignKey("movies.Show", on_delete=models.PROTECT, related_name="bookings")
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.PENDING)
    total_amount = models.DecimalField(max_digits=10, decimal_places=2, default=0)
    created_at = models.DateTimeField(auto_now_add=True)
    confirmed_at = models.DateTimeField(null=True, blank=True)
    cancelled_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-created_at"]
        indexes = [
            models.Index(fields=["user", "status"], name="booking_user_status_idx"),
            models.Index(fields=["status", "confirmed_at"], name="booking_status_confirmed_idx"),
        ]

    def __str__(self):
        return self.booking_ref

    def save(self, *args, **kwargs):
        if not self.booking_ref:
            self.booking_ref = new_booking_ref()
        super().save(*args, **kwargs)
