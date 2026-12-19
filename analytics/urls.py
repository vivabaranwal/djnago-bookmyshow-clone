from django.urls import path

from . import views

app_name = "analytics"

urlpatterns = [
    path("", views.dashboard, name="dashboard"),
    path("api/<slug:name>/", views.widget, name="widget"),
    path("export/<slug:name>.csv", views.export, name="export"),
]
