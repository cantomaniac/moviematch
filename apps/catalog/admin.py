from django.contrib import admin

from apps.catalog.models import Genre, Movie, MovieAvailability, Provider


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
