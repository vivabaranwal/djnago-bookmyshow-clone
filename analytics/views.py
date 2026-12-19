from django.conf import settings
from django.contrib.auth.decorators import login_required, permission_required
from django.core.cache import cache
from django.http import Http404, HttpResponseBadRequest, JsonResponse
from django.shortcuts import render

from movies.models import Movie, Theater

from . import exports, services
from .filters import GRANULARITIES, PRESETS, FilterForm

PERMISSION = "analytics.view_dashboard"


def admin_only(view):
    return login_required(permission_required(PERMISSION, raise_exception=True)(view))


def form_errors(form):
    return [str(e) for errors in form.errors.values() for e in errors]


@admin_only
def dashboard(request):
    form = FilterForm(request.GET)
    valid = form.is_valid()
    context = {
        "filters": form.filters() if valid else None,
        "errors": [] if valid else form_errors(form),
        "presets": PRESETS,
        "granularities": GRANULARITIES,
        "theaters": Theater.objects.order_by("name").values("id", "name"),
        "movies": Movie.objects.order_by("title").values("id", "title"),
        "widgets": list(services.WIDGETS),
        "reports": list(exports.REPORTS),
        "refresh_seconds": settings.DASHBOARD_REFRESH_SECONDS,
    }
    return render(request, "analytics/dashboard.html", context)


@admin_only
def widget(request, name):
    if name not in services.WIDGETS:
        raise Http404
    form = FilterForm(request.GET)
    if not form.is_valid():
        return JsonResponse({"errors": form_errors(form)}, status=400)
    f = form.filters()
    # The view has already checked the permission, and every admin sees the same numbers,
    # so one cache entry per filter set is safe to share between them.
    data = cache.get_or_set(
        f.cache_key(name), lambda: services.WIDGETS[name](f), settings.DASHBOARD_CACHE_SECONDS
    )
    return JsonResponse(data)


@admin_only
def export(request, name):
    if name not in exports.REPORTS:
        raise Http404
    form = FilterForm(request.GET)
    if not form.is_valid():
        return HttpResponseBadRequest("; ".join(form_errors(form)))
    return exports.export(name, form.filters())
