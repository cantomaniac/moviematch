from typing import Any

from django.contrib import admin
from django.http import HttpRequest

from apps.catalog.models import Genre, Movie, MovieAvailability, Provider, SyncRun


@admin.register(Genre)
class GenreAdmin(admin.ModelAdmin):
    list_display = ("name", "tmdb_id")
    search_fields = ("name",)


@admin.register(Provider)
class ProviderAdmin(admin.ModelAdmin):
    list_display = ("name", "display_priority", "tmdb_id")
    search_fields = ("name",)


class MovieAvailabilityInline(admin.TabularInline):
    model = MovieAvailability
    extra = 0
    autocomplete_fields = ("provider",)


@admin.register(Movie)
class MovieAdmin(admin.ModelAdmin):
    list_display = (
        "title",
        "release_date",
        "vote_average",
        "vote_count",
        "popularity",
        "adult",
    )
    list_filter = ("adult", "genres", "original_language")
    search_fields = ("title", "original_title", "=tmdb_id")
    filter_horizontal = ("genres",)
    readonly_fields = ("tmdb_synced_at", "created_at", "updated_at")
    date_hierarchy = "release_date"
    inlines = (MovieAvailabilityInline,)


@admin.register(MovieAvailability)
class MovieAvailabilityAdmin(admin.ModelAdmin):
    list_display = ("movie", "provider", "country", "kind")
    list_filter = ("country", "kind", "provider")
    search_fields = ("movie__title",)
    autocomplete_fields = ("movie", "provider")
    list_select_related = ("movie", "provider")


@admin.register(SyncRun)
class SyncRunAdmin(admin.ModelAdmin):
    """Sync history. Runs are written by the sync tasks only, so it's read-only."""

    list_display = ("started_at", "kind", "status", "duration", "stats")
    list_filter = ("kind", "status")
    date_hierarchy = "started_at"

    def has_add_permission(self, request: HttpRequest) -> bool:
        return False

    def has_change_permission(
        self, request: HttpRequest, obj: Any | None = None
    ) -> bool:
        return False
