from django.contrib import admin
from django.core.exceptions import ValidationError
from django.forms.models import BaseInlineFormSet

from .models import (
    CastMember,
    City,
    Genre,
    Language,
    Movie,
    MovieCast,
    MoviePoster,
    Screen,
    Seat,
    SeatBooking,
    Show,
    Theater,
)


class PosterFormSet(BaseInlineFormSet):
    def clean(self):
        super().clean()
        primaries = sum(
            1
            for form in self.forms
            if form.cleaned_data.get("is_primary") and not form.cleaned_data.get("DELETE")
        )
        if primaries > 1:
            raise ValidationError("Only one poster can be marked as primary.")


class MoviePosterInline(admin.TabularInline):
    model = MoviePoster
    formset = PosterFormSet
    extra = 1


class MovieCastInline(admin.TabularInline):
    model = MovieCast
    autocomplete_fields = ["cast_member"]
    extra = 1


class ShowInline(admin.TabularInline):
    model = Show
    fields = ["movie", "start_time", "end_time", "language", "base_price", "is_active"]
    autocomplete_fields = ["movie"]
    extra = 0
    show_change_link = True


@admin.register(Movie)
class MovieAdmin(admin.ModelAdmin):
    list_display = [
        "title",
        "release_date",
        "age_certification",
        "duration_minutes",
        "average_rating",
        "rating_count",
        "is_active",
    ]
    list_filter = ["is_active", "age_certification", "genres", "languages", "release_date"]
    search_fields = ["title", "description"]
    prepopulated_fields = {"slug": ["title"]}
    filter_horizontal = ["genres", "languages"]
    readonly_fields = ["average_rating", "rating_count", "created_at"]
    inlines = [MoviePosterInline, MovieCastInline]
    actions = ["activate", "deactivate"]
    date_hierarchy = "release_date"

    @admin.action(description="Activate selected movies")
    def activate(self, request, queryset):
        updated = queryset.update(is_active=True)
        self.message_user(request, f"{updated} movie(s) activated.")

    @admin.action(description="Deactivate selected movies")
    def deactivate(self, request, queryset):
        updated = queryset.update(is_active=False)
        self.message_user(request, f"{updated} movie(s) deactivated.")


@admin.register(Genre)
class GenreAdmin(admin.ModelAdmin):
    list_display = ["name", "slug"]
    search_fields = ["name"]
    prepopulated_fields = {"slug": ["name"]}


@admin.register(Language)
class LanguageAdmin(admin.ModelAdmin):
    list_display = ["name", "code"]
    search_fields = ["name", "code"]


@admin.register(CastMember)
class CastMemberAdmin(admin.ModelAdmin):
    list_display = ["name", "role_type"]
    list_filter = ["role_type"]
    search_fields = ["name"]


@admin.register(City)
class CityAdmin(admin.ModelAdmin):
    list_display = ["name", "slug"]
    search_fields = ["name"]
    prepopulated_fields = {"slug": ["name"]}


class ScreenInline(admin.TabularInline):
    model = Screen
    extra = 0
    show_change_link = True


@admin.register(Theater)
class TheaterAdmin(admin.ModelAdmin):
    list_display = ["name", "city", "is_active"]
    list_filter = ["city", "is_active"]
    search_fields = ["name", "address", "city__name"]
    autocomplete_fields = ["city"]
    inlines = [ScreenInline]


@admin.register(Screen)
class ScreenAdmin(admin.ModelAdmin):
    list_display = ["name", "theater", "rows", "seats_per_row"]
    list_filter = ["theater__city"]
    search_fields = ["name", "theater__name"]
    autocomplete_fields = ["theater"]
    list_select_related = ["theater"]
    inlines = [ShowInline]


@admin.register(Show)
class ShowAdmin(admin.ModelAdmin):
    list_display = [
        "movie",
        "screen",
        "start_time",
        "end_time",
        "language",
        "base_price",
        "is_active",
    ]
    list_filter = ["is_active", "screen__theater__city", "screen__theater", "language"]
    search_fields = ["movie__title", "screen__theater__name"]
    autocomplete_fields = ["movie", "screen"]
    list_select_related = ["movie", "screen__theater", "language"]
    date_hierarchy = "start_time"


@admin.register(Seat)
class SeatAdmin(admin.ModelAdmin):
    list_display = ["seat_number", "show", "is_booked"]
    list_select_related = ["show__movie", "show__screen__theater"]


@admin.register(SeatBooking)
class SeatBookingAdmin(admin.ModelAdmin):
    list_display = ["user", "seat", "show", "booking", "booked_at"]
    list_select_related = ["user", "seat", "show__movie", "show__screen__theater", "booking"]
