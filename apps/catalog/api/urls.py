from django.urls import path

from apps.catalog.api import views

app_name = "catalog"

urlpatterns = [
    path("movies/", views.MovieListView.as_view(), name="movie-list"),
    path("movies/<int:pk>/", views.MovieDetailView.as_view(), name="movie-detail"),
    path("genres/", views.GenreListView.as_view(), name="genre-list"),
    path("providers/", views.ProviderListView.as_view(), name="provider-list"),
]
