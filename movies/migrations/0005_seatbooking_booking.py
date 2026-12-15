import secrets
import string

import django.db.models.deletion
from django.db import migrations, models

REF_ALPHABET = string.ascii_uppercase + string.digits


def group_legacy_bookings(apps, schema_editor):
    """The base project stored one row per seat; group them into one booking per user and show."""
    SeatBooking = apps.get_model("movies", "SeatBooking")
    Booking = apps.get_model("bookings", "Booking")

    groups = {}
    for row in SeatBooking.objects.order_by("booked_at", "id"):
        groups.setdefault((row.user_id, row.show_id), []).append(row)

    used = set(Booking.objects.values_list("booking_ref", flat=True))
    for (user_id, show_id), rows in groups.items():
        first = rows[0].booked_at
        while True:
            suffix = "".join(secrets.choice(REF_ALPHABET) for _ in range(6))
            ref = f"BMS-{first:%Y%m%d}-{suffix}"
            if ref not in used:
                used.add(ref)
                break
        booking = Booking.objects.create(
            booking_ref=ref,
            user_id=user_id,
            show_id=show_id,
            status="CONFIRMED",
            confirmed_at=first,
        )
        Booking.objects.filter(pk=booking.pk).update(created_at=first)
        SeatBooking.objects.filter(pk__in=[r.pk for r in rows]).update(booking=booking)


class Migration(migrations.Migration):
    dependencies = [
        ("bookings", "0001_initial"),
        ("movies", "0004_catalog_constraints"),
    ]

    operations = [
        migrations.AddField(
            model_name="seatbooking",
            name="booking",
            field=models.ForeignKey(
                null=True,
                on_delete=django.db.models.deletion.CASCADE,
                related_name="seat_bookings",
                to="bookings.booking",
            ),
        ),
        migrations.RunPython(group_legacy_bookings, migrations.RunPython.noop),
    ]
