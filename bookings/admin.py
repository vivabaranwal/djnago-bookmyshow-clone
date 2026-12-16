from django.contrib import admin

from payments.admin import PaymentInline

from .models import Booking, SeatHold, ShowSeat


class ShowSeatInline(admin.TabularInline):
    model = ShowSeat
    fields = ["seat", "status"]
    readonly_fields = fields
    extra = 0
    can_delete = False

    def has_add_permission(self, request, obj=None):
        return False


@admin.register(Booking)
class BookingAdmin(admin.ModelAdmin):
    list_display = ["booking_ref", "user", "show", "status", "total_amount", "created_at"]
    list_filter = ["status"]
    search_fields = ["booking_ref", "user__username", "user__email"]
    autocomplete_fields = ["show"]
    raw_id_fields = ["user"]
    readonly_fields = ["booking_ref", "created_at", "hold", "seat_ids"]
    list_select_related = ["user", "show__movie", "show__screen__theater"]
    inlines = [ShowSeatInline, PaymentInline]


@admin.register(SeatHold)
class SeatHoldAdmin(admin.ModelAdmin):
    """Read-only: seat state may only change through the seat service."""

    list_display = ["id", "user", "show", "status", "created_at", "expires_at"]
    list_filter = ["status"]
    search_fields = ["user__username"]
    list_select_related = ["user", "show__movie"]
    inlines = [ShowSeatInline]

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False


@admin.register(ShowSeat)
class ShowSeatAdmin(admin.ModelAdmin):
    list_display = ["seat", "show", "status", "reserved_by", "reserved_until", "booking"]
    list_filter = ["status", "seat__category"]
    search_fields = ["booking__booking_ref", "reserved_by__username"]
    list_select_related = ["seat", "show__movie", "reserved_by", "booking"]
    raw_id_fields = ["show"]

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False
