from django.urls import path

from apps.swipes.api import views

app_name = "swipes"

urlpatterns = [
    path("swipes/", views.SwipeListView.as_view(), name="swipes"),
    path("watchlist/", views.WatchlistView.as_view(), name="watchlist"),
    path(
        "watchlist/<int:movie_id>/",
        views.WatchlistItemView.as_view(),
        name="watchlist-item",
    ),
]
