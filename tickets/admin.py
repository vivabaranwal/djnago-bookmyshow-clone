from django.contrib import admin, messages

from . import services
from .models import Ticket


@admin.register(Ticket)
class TicketAdmin(admin.ModelAdmin):
    list_display = ["booking", "email_status", "email_attempts", "sent_at", "generated_at"]
    list_filter = ["email_status"]
    search_fields = ["booking__booking_ref", "booking__user__username", "booking__user__email"]
    list_select_related = ["booking"]
    raw_id_fields = ["booking"]
    readonly_fields = ["generated_at", "sent_at", "email_attempts", "last_error", "created_at"]
    actions = ["resend_ticket_email"]

    @admin.action(description="Resend ticket email")
    def resend_ticket_email(self, request, queryset):
        count = services.resend(queryset)
        messages.success(request, f"Queued {count} ticket email(s).")
