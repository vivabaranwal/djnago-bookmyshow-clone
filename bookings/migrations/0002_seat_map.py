import django.db.models.deletion
import django.utils.timezone
import uuid
from django.conf import settings
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('bookings', '0001_initial'),
        ('movies', '0005_seatbooking_booking'),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.CreateModel(
            name='Seat',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('row_label', models.CharField(max_length=2)),
                ('number', models.PositiveSmallIntegerField()),
                ('category', models.CharField(choices=[('SILVER', 'Silver'), ('GOLD', 'Gold'), ('PREMIUM', 'Premium')], default='SILVER', max_length=10)),
                ('price_multiplier', models.DecimalField(decimal_places=2, default=1, max_digits=4)),
                ('screen', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='seats', to='movies.screen')),
            ],
            options={
                'ordering': ['row_label', 'number'],
            },
        ),
        migrations.CreateModel(
            name='SeatHold',
            fields=[
                ('id', models.UUIDField(default=uuid.uuid4, editable=False, primary_key=True, serialize=False)),
                ('status', models.CharField(choices=[('ACTIVE', 'Active'), ('CONVERTED', 'Converted to booking'), ('EXPIRED', 'Expired'), ('CANCELLED', 'Cancelled')], default='ACTIVE', max_length=10)),
                ('created_at', models.DateTimeField(default=django.utils.timezone.now)),
                ('expires_at', models.DateTimeField()),
                ('show', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='holds', to='movies.show')),
                ('user', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='seat_holds', to=settings.AUTH_USER_MODEL)),
            ],
            options={
                'ordering': ['-created_at'],
            },
        ),
        migrations.CreateModel(
            name='ShowSeat',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('status', models.CharField(choices=[('AVAILABLE', 'Available'), ('RESERVED', 'Reserved'), ('BOOKED', 'Booked')], default='AVAILABLE', max_length=10)),
                ('reserved_until', models.DateTimeField(blank=True, null=True)),
                ('updated_at', models.DateTimeField(default=django.utils.timezone.now)),
                ('booking', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, related_name='show_seats', to='bookings.booking')),
                ('hold', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='show_seats', to='bookings.seathold')),
                ('reserved_by', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='reserved_seats', to=settings.AUTH_USER_MODEL)),
                ('seat', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name='show_seats', to='bookings.seat')),
                ('show', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='show_seats', to='movies.show')),
            ],
        ),
        migrations.AddConstraint(
            model_name='seat',
            constraint=models.UniqueConstraint(fields=('screen', 'row_label', 'number'), name='unique_seat_per_screen'),
        ),
        migrations.AddIndex(
            model_name='seathold',
            index=models.Index(fields=['status', 'expires_at'], name='hold_status_expiry_idx'),
        ),
        migrations.AddConstraint(
            model_name='seathold',
            constraint=models.UniqueConstraint(condition=models.Q(('status', 'ACTIVE')), fields=('user', 'show'), name='one_active_hold_per_user_show'),
        ),
        migrations.AddIndex(
            model_name='showseat',
            index=models.Index(fields=['show', 'status'], name='showseat_show_status_idx'),
        ),
        migrations.AddIndex(
            model_name='showseat',
            index=models.Index(fields=['reserved_until'], name='showseat_reserved_until_idx'),
        ),
        migrations.AddConstraint(
            model_name='showseat',
            constraint=models.UniqueConstraint(fields=('show', 'seat'), name='unique_seat_per_show'),
        ),
        migrations.AddConstraint(
            model_name='showseat',
            constraint=models.CheckConstraint(condition=models.Q(models.Q(('status', 'RESERVED'), _negated=True), models.Q(('reserved_by__isnull', False), ('reserved_until__isnull', False)), _connector='OR'), name='reserved_seat_has_owner_and_expiry'),
        ),
        migrations.AddConstraint(
            model_name='showseat',
            constraint=models.CheckConstraint(condition=models.Q(models.Q(('status', 'BOOKED'), _negated=True), ('booking__isnull', False), _connector='OR'), name='booked_seat_has_booking'),
        ),
    ]
