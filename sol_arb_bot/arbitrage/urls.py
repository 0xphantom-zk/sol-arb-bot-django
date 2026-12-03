from django.urls import path

from . import views

urlpatterns = [
    path("", views.index, name="arbitrage-index"),
    path(
        "pools-version/",
        views.pools_version,
        name="arbitrage-pools-version",
    ),
]
