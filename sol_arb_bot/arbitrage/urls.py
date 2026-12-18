from django.urls import path

from . import views

urlpatterns = [
    path("", views.index, name="arbitrage-index"),
    path(
        "live-data/",
        views.live_data,
        name="arbitrage-live-data",
    ),
    path(
        "pools-version/",
        views.pools_version,
        name="arbitrage-pools-version",
    ),
    path(
        "wallet-status/",
        views.wallet_status,
        name="arbitrage-wallet-status",
    ),
]
