from django.conf import settings
from django.conf.urls.static import static
from django.contrib import admin
from django.urls import include, path

from movies.api import MovieList

urlpatterns = [
    path("admin/", admin.site.urls),
    path("", include("reviews.urls")),
    path("", include("tickets.urls")),
    path("", include("bookings.urls")),
    path("", include("payments.urls")),
    path("api/movies/", MovieList.as_view(), name="api_movie_list"),
    path("movies/", include("movies.urls")),
    path("dashboard/", include("analytics.urls")),
    path("", include("users.urls")),
]

if settings.DEBUG:
    urlpatterns += static(settings.MEDIA_URL, document_root=settings.MEDIA_ROOT)
