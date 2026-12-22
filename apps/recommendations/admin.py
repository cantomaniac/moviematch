from django.contrib import admin
from django.utils.html import format_html, format_html_join

from apps.recommendations import selectors
from apps.recommendations.models import DeckRequest


@admin.register(DeckRequest)
class DeckRequestAdmin(admin.ModelAdmin):
    list_display = ("id", "user", "mood", "era", "max_runtime", "created_at")
    list_filter = ("mood", "era", "only_my_services")
    list_select_related = ("user",)
    search_fields = ("=id", "user__email")
    raw_id_fields = ("user",)
    readonly_fields = ("id", "created_at", "updated_at", "movies")
    date_hierarchy = "created_at"

    @admin.display(description="Movies")
    def movies(self, deck: DeckRequest) -> str:
        """The deck in order, from the cache or rebuilt if it has expired."""
        if deck._state.adding:  # the "add" page: nothing to build yet
            return "-"
        cards = selectors.load_cards(deck.user, selectors.deck_order(deck))
        if not cards:
            return "No movies match these answers."
        rows = format_html_join(
            "",
            "<li>{}<br><small>{}</small></li>",
            ((card.movie, " · ".join(card.reasons)) for card in cards),
        )
        return format_html("<ol>{}</ol>", rows)
