from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_POST

from movies.models import Movie

from . import services
from .forms import ReportForm, ReviewForm
from .models import Review


@login_required
def review_create(request, slug):
    movie = get_object_or_404(Movie, slug=slug, is_active=True)
    if services.qualifying_booking(request.user, movie) is None:
        messages.error(request, services.NOT_ELIGIBLE)
        return redirect(movie)

    form = ReviewForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        try:
            services.create_review(request.user, movie, **form.cleaned_data)
        except services.ReviewError as exc:
            messages.error(request, str(exc))
        else:
            messages.success(request, "Thanks, your review has been posted.")
        return redirect(movie)
    return render(request, "reviews/review_form.html", {"form": form, "movie": movie})


@login_required
def review_edit(request, pk):
    # Other users get a 404, not a 403, so review ownership is not revealed.
    review = get_object_or_404(Review.objects.select_related("movie"), pk=pk, user=request.user)
    form = ReviewForm(request.POST or None, instance=review)
    if request.method == "POST" and form.is_valid():
        services.update_review(review, request.user, **form.cleaned_data)
        messages.success(request, "Your review has been updated.")
        return redirect(review.movie)
    return render(
        request, "reviews/review_form.html", {"form": form, "movie": review.movie, "review": review}
    )


@login_required
@require_POST
def review_report(request, pk):
    review = get_object_or_404(Review.objects.select_related("movie"), pk=pk, is_hidden=False)
    form = ReportForm(request.POST)
    if not form.is_valid():
        messages.error(request, "Please choose a reason for the report.")
    else:
        try:
            services.report_review(review, request.user, **form.cleaned_data)
        except services.ReviewError as exc:
            messages.error(request, str(exc))
        else:
            messages.success(request, "Thanks, the review has been reported to our moderators.")
    return redirect(review.movie)
