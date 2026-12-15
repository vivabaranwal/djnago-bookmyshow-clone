from django.contrib import admin
from django.db.models import Count, Q

from . import services
from .models import Review, ReviewReport


class ReviewReportInline(admin.TabularInline):
    model = ReviewReport
    fields = ["reporter", "reason", "details", "status", "created_at"]
    readonly_fields = fields
    extra = 0
    can_delete = False


class OpenReportsFilter(admin.SimpleListFilter):
    title = "open reports"
    parameter_name = "reported"

    def lookups(self, request, model_admin):
        return [("yes", "Has open reports")]

    def queryset(self, request, queryset):
        if self.value() == "yes":
            return queryset.filter(open_reports__gt=0)
        return queryset


@admin.action(description="Hide review")
def hide_reviews(modeladmin, request, queryset):
    for review in queryset:
        services.hide_review(review)
    modeladmin.message_user(request, f"{len(queryset)} review(s) hidden.")


@admin.action(description="Dismiss reports (and show the review again)")
def dismiss_reports(modeladmin, request, queryset):
    for review in queryset:
        services.dismiss_reports(review)
    modeladmin.message_user(request, f"Reports dismissed on {len(queryset)} review(s).")


@admin.register(Review)
class ReviewAdmin(admin.ModelAdmin):
    list_display = [
        "movie",
        "user",
        "rating",
        "title",
        "is_verified",
        "is_hidden",
        "is_edited",
        "open_reports",
        "created_at",
    ]
    list_filter = [OpenReportsFilter, "is_hidden", "is_verified", "rating"]
    search_fields = ["title", "body", "user__username", "movie__title"]
    readonly_fields = [
        "user",
        "movie",
        "booking",
        "is_verified",
        "is_edited",
        "created_at",
        "updated_at",
    ]
    list_select_related = ["movie", "user"]
    inlines = [ReviewReportInline]
    actions = [hide_reviews, dismiss_reports]

    def get_queryset(self, request):
        return (
            super()
            .get_queryset(request)
            .annotate(
                open_reports=Count("reports", filter=Q(reports__status=ReviewReport.Status.OPEN))
            )
        )

    @admin.display(ordering="open_reports")
    def open_reports(self, obj):
        return obj.open_reports


@admin.register(ReviewReport)
class ReviewReportAdmin(admin.ModelAdmin):
    list_display = ["review", "reporter", "reason", "status", "created_at"]
    list_filter = ["status", "reason"]
    search_fields = ["review__title", "reporter__username", "details"]
    list_select_related = ["review__movie", "review__user", "reporter"]
    raw_id_fields = ["review", "reporter"]
