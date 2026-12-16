from django.contrib import admin, messages

from . import services
from .models import Payment, Refund, WebhookEvent


class ReadOnlyAdmin(admin.ModelAdmin):
    """Payment records are written only by the payment service."""

    def has_add_permission(self, request, obj=None):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


class RefundInline(admin.TabularInline):
    model = Refund
    fields = ["amount", "status", "provider_refund_id", "reason", "error", "created_at"]
    readonly_fields = fields
    extra = 0
    can_delete = False

    def has_add_permission(self, request, obj=None):
        return False


class PaymentInline(admin.TabularInline):
    model = Payment
    fields = ["attempt_number", "provider_order_id", "provider_payment_id", "status", "amount"]
    readonly_fields = fields
    extra = 0
    can_delete = False

    def has_add_permission(self, request, obj=None):
        return False


@admin.register(Payment)
class PaymentAdmin(ReadOnlyAdmin):
    list_display = [
        "provider_order_id", "booking", "attempt_number", "status", "amount",
        "provider_payment_id", "signature_verified", "created_at",
    ]  # fmt: skip
    list_filter = ["status", "signature_verified"]
    search_fields = ["provider_order_id", "provider_payment_id", "booking__booking_ref"]
    list_select_related = ["booking"]
    date_hierarchy = "created_at"
    inlines = [RefundInline]


@admin.register(Refund)
class RefundAdmin(ReadOnlyAdmin):
    list_display = ["payment", "amount", "status", "provider_refund_id", "reason", "created_at"]
    list_filter = ["status"]
    search_fields = ["provider_refund_id", "payment__booking__booking_ref"]
    list_select_related = ["payment"]
    actions = ["retry_refunds"]

    @admin.action(description="Retry selected failed refunds")
    def retry_refunds(self, request, queryset):
        pending = queryset.filter(provider_refund_id__isnull=True).exclude(
            status=Refund.Status.PROCESSED
        )
        for refund_pk in pending.values_list("pk", flat=True):
            services.process_refund(refund_pk)
        self.message_user(request, f"Retried {len(pending)} refund(s).", messages.INFO)


@admin.register(WebhookEvent)
class WebhookEventAdmin(ReadOnlyAdmin):
    list_display = ["event_id", "event_type", "processed", "received_at", "error"]
    list_filter = ["event_type", "processed"]
    search_fields = ["event_id"]
