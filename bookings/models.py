import secrets
import string
import uuid

from django.conf import settings
from django.contrib.postgres.fields import ArrayField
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
    hold = models.ForeignKey(
        "SeatHold", on_delete=models.SET_NULL, null=True, blank=True, related_name="bookings"
    )
    # The ShowSeat ids that were priced and paid for, kept even after the hold is released.
    seat_ids = ArrayField(models.IntegerField(), default=list, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    confirmed_at = models.DateTimeField(null=True, blank=True)
    cancelled_at = models.DateTimeField(null=True, blank=True)
    # Set when staff scan the ticket QR code at the entrance.
    checked_in_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-created_at"]
        constraints = [models.UniqueConstraint(fields=["hold"], name="one_booking_per_hold")]
        indexes = [
            models.Index(fields=["user", "status"], name="booking_user_status_idx"),
            models.Index(fields=["status", "confirmed_at"], name="booking_status_confirmed_idx"),
            # Dashboard: sold bookings by payment time. The included columns are everything
            # the widgets read, so most of them never touch the table itself.
            models.Index(
                fields=["confirmed_at"],
                include=["status", "total_amount", "show", "user", "seat_ids", "cancelled_at"],
                condition=models.Q(confirmed_at__isnull=False),
                name="booking_sold_covering_idx",
            ),
            models.Index(fields=["created_at"], name="booking_created_idx"),
            # Movie popularity: recent confirmed bookings per show.
            models.Index(
                fields=["show", "confirmed_at"],
                condition=models.Q(status="CONFIRMED"),
                name="booking_show_confirmed_idx",
            ),
        ]

    def __str__(self):
        return self.booking_ref

    def save(self, *args, **kwargs):
        if not self.booking_ref:
            self.booking_ref = new_booking_ref()
        super().save(*args, **kwargs)


class Seat(models.Model):
    class Category(models.TextChoices):
        SILVER = "SILVER", "Silver"
        GOLD = "GOLD", "Gold"
        PREMIUM = "PREMIUM", "Premium"

    screen = models.ForeignKey("movies.Screen", on_delete=models.CASCADE, related_name="seats")
    row_label = models.CharField(max_length=2)
    number = models.PositiveSmallIntegerField()
    category = models.CharField(max_length=10, choices=Category.choices, default=Category.SILVER)
    price_multiplier = models.DecimalField(max_digits=4, decimal_places=2, default=1)

    class Meta:
        ordering = ["row_label", "number"]
        constraints = [
            models.UniqueConstraint(
                fields=["screen", "row_label", "number"], name="unique_seat_per_screen"
            )
        ]

    def __str__(self):
        return self.label

    @property
    def label(self):
        return f"{self.row_label}{self.number}"


class SeatHold(models.Model):
    class Status(models.TextChoices):
        ACTIVE = "ACTIVE", "Active"
        CONVERTED = "CONVERTED", "Converted to booking"
        EXPIRED = "EXPIRED", "Expired"
        CANCELLED = "CANCELLED", "Cancelled"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="seat_holds"
    )
    show = models.ForeignKey("movies.Show", on_delete=models.CASCADE, related_name="holds")
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.ACTIVE)
    created_at = models.DateTimeField(default=timezone.now)
    expires_at = models.DateTimeField()

    class Meta:
        ordering = ["-created_at"]
        constraints = [
            models.UniqueConstraint(
                fields=["user", "show"],
                condition=models.Q(status="ACTIVE"),
                name="one_active_hold_per_user_show",
            )
        ]
        indexes = [models.Index(fields=["status", "expires_at"], name="hold_status_expiry_idx")]

    def __str__(self):
        return f"Hold {self.id} ({self.status})"


class ShowSeat(models.Model):
    class Status(models.TextChoices):
        AVAILABLE = "AVAILABLE", "Available"
        RESERVED = "RESERVED", "Reserved"
        BOOKED = "BOOKED", "Booked"

    show = models.ForeignKey("movies.Show", on_delete=models.CASCADE, related_name="show_seats")
    seat = models.ForeignKey(Seat, on_delete=models.PROTECT, related_name="show_seats")
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.AVAILABLE)
    reserved_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="reserved_seats",
    )
    reserved_until = models.DateTimeField(null=True, blank=True)
    hold = models.ForeignKey(
        SeatHold, on_delete=models.SET_NULL, null=True, blank=True, related_name="show_seats"
    )
    booking = models.ForeignKey(
        Booking, on_delete=models.PROTECT, null=True, blank=True, related_name="show_seats"
    )
    updated_at = models.DateTimeField(default=timezone.now)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["show", "seat"], name="unique_seat_per_show"),
            models.CheckConstraint(
                condition=~models.Q(status="RESERVED")
                | models.Q(reserved_by__isnull=False, reserved_until__isnull=False),
                name="reserved_seat_has_owner_and_expiry",
            ),
            models.CheckConstraint(
                condition=~models.Q(status="BOOKED") | models.Q(booking__isnull=False),
                name="booked_seat_has_booking",
            ),
        ]
        indexes = [
            models.Index(fields=["show", "status"], name="showseat_show_status_idx"),
            models.Index(fields=["reserved_until"], name="showseat_reserved_until_idx"),
        ]

    def __str__(self):
        return f"{self.seat.label} for show {self.show_id}: {self.status}"
