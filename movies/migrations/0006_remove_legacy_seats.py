from django.db import migrations


class Migration(migrations.Migration):

    dependencies = [
        ('movies', '0005_seatbooking_booking'),
        ('bookings', '0003_build_seat_maps'),
    ]

    operations = [
        migrations.RemoveField(
            model_name='seatbooking',
            name='seat',
        ),
        migrations.RemoveField(
            model_name='seatbooking',
            name='booking',
        ),
        migrations.RemoveField(
            model_name='seatbooking',
            name='movie',
        ),
        migrations.RemoveField(
            model_name='seatbooking',
            name='show',
        ),
        migrations.RemoveField(
            model_name='seatbooking',
            name='user',
        ),
        migrations.DeleteModel(
            name='Seat',
        ),
        migrations.DeleteModel(
            name='SeatBooking',
        ),
    ]
