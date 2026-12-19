from dataclasses import dataclass
from datetime import date, datetime, time, timedelta

from django import forms
from django.utils import timezone

from movies.models import Movie, Theater

MAX_RANGE_DAYS = 3 * 366
PRESETS = [
    ("today", "Today"),
    ("7d", "Last 7 days"),
    ("30d", "Last 30 days"),
    ("month", "This month"),
    ("year", "This year"),
]
GRANULARITIES = [("day", "Day"), ("week", "Week"), ("month", "Month"), ("year", "Year")]


def preset_range(preset, today):
    if preset == "today":
        return today, today
    if preset == "7d":
        return today - timedelta(days=6), today
    if preset == "month":
        return today.replace(day=1), today
    if preset == "year":
        return today.replace(month=1, day=1), today
    return today - timedelta(days=29), today


def auto_granularity(days):
    if days <= 62:
        return "day"
    if days <= 366:
        return "week"
    return "month"


def local_midnight(day):
    return timezone.make_aware(datetime.combine(day, time.min))


@dataclass(frozen=True)
class Filters:
    date_from: date
    date_to: date
    granularity: str
    theater_id: int | None = None
    movie_id: int | None = None

    @property
    def start(self):
        return local_midnight(self.date_from)

    @property
    def end(self):
        """Exclusive end: midnight after `date_to`."""
        return local_midnight(self.date_to + timedelta(days=1))

    @property
    def days(self):
        return (self.date_to - self.date_from).days + 1

    @property
    def prev_start(self):
        """Start of the previous period of the same length."""
        return local_midnight(self.date_from - timedelta(days=self.days))

    def show_filter(self, prefix):
        """Theater and movie conditions for a lookup path that ends at a Show."""
        conditions = {}
        if self.theater_id:
            conditions[f"{prefix}screen__theater_id"] = self.theater_id
        if self.movie_id:
            conditions[f"{prefix}movie_id"] = self.movie_id
        return conditions

    def cache_key(self, name):
        return (
            f"dashboard:{name}:{self.date_from}:{self.date_to}:{self.granularity}:"
            f"{self.theater_id or 0}:{self.movie_id or 0}"
        )

    def query_string(self):
        parts = f"from={self.date_from}&to={self.date_to}&granularity={self.granularity}"
        if self.theater_id:
            parts += f"&theater={self.theater_id}"
        if self.movie_id:
            parts += f"&movie={self.movie_id}"
        return parts


class FilterForm(forms.Form):
    preset = forms.ChoiceField(choices=PRESETS, required=False)
    date_from = forms.DateField(required=False)
    date_to = forms.DateField(required=False)
    granularity = forms.ChoiceField(choices=GRANULARITIES, required=False)
    theater = forms.ModelChoiceField(Theater.objects.all(), required=False)
    movie = forms.ModelChoiceField(Movie.objects.all(), required=False)

    def __init__(self, data=None):
        data = data.copy() if data is not None else {}
        # Short names in the URL: ?from=...&to=...
        for short, field in (("from", "date_from"), ("to", "date_to")):
            if short in data and field not in data:
                data[field] = data[short]
        super().__init__(data)

    def clean(self):
        cleaned = super().clean()
        today = timezone.localdate()
        date_from, date_to = cleaned.get("date_from"), cleaned.get("date_to")
        if cleaned.get("preset") or not (date_from or date_to):
            date_from, date_to = preset_range(cleaned.get("preset") or "30d", today)
        elif not date_from or not date_to:
            raise forms.ValidationError("Choose both a start and an end date.")
        if date_from > date_to:
            raise forms.ValidationError("The start date must be on or before the end date.")
        if (date_to - date_from).days + 1 > MAX_RANGE_DAYS:
            raise forms.ValidationError("Choose a range of at most three years.")
        cleaned["date_from"], cleaned["date_to"] = date_from, date_to
        return cleaned

    def filters(self):
        data = self.cleaned_data
        days = (data["date_to"] - data["date_from"]).days + 1
        return Filters(
            date_from=data["date_from"],
            date_to=data["date_to"],
            granularity=data.get("granularity") or auto_granularity(days),
            theater_id=data["theater"].pk if data.get("theater") else None,
            movie_id=data["movie"].pk if data.get("movie") else None,
        )
