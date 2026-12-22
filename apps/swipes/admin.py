from django.contrib import admin

from apps.swipes.models import Swipe


@admin.register(Swipe)
class SwipeAdmin(admin.ModelAdmin):
    list_display = ("user", "movie", "decision", "updated_at")
    list_filter = ("decision",)
    list_select_related = ("user", "movie")
    search_fields = ("user__email", "movie__title")
    raw_id_fields = ("user", "movie", "deck")
    readonly_fields = ("created_at", "updated_at")
    date_hierarchy = "updated_at"
