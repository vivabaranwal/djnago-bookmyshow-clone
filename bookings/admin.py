from django.contrib import admin

from .models import Booking


@admin.register(Booking)
class BookingAdmin(admin.ModelAdmin):
    list_display = ["booking_ref", "user", "show", "status", "total_amount", "created_at"]
    list_filter = ["status"]
    search_fields = ["booking_ref", "user__username", "user__email"]
    autocomplete_fields = ["show"]
    raw_id_fields = ["user"]
    readonly_fields = ["booking_ref", "created_at"]
    list_select_related = ["user", "show__movie", "show__screen__theater"]
