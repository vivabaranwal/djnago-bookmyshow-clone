from django import forms

from .models import Review, ReviewReport


class ReviewForm(forms.ModelForm):
    rating = forms.TypedChoiceField(
        choices=[(i, f"{i} / 5") for i in range(5, 0, -1)],
        coerce=int,
        widget=forms.Select(attrs={"class": "form-control"}),
    )

    class Meta:
        model = Review
        fields = ["rating", "title", "body"]
        widgets = {
            "title": forms.TextInput(attrs={"class": "form-control", "maxlength": 120}),
            "body": forms.Textarea(attrs={"class": "form-control", "rows": 4}),
        }
        labels = {"body": "Your review"}


class ReportForm(forms.ModelForm):
    class Meta:
        model = ReviewReport
        fields = ["reason", "details"]
        widgets = {
            "reason": forms.Select(attrs={"class": "form-control form-control-sm"}),
            "details": forms.Textarea(
                attrs={
                    "class": "form-control form-control-sm",
                    "rows": 2,
                    "placeholder": "Optional details",
                }
            ),
        }
