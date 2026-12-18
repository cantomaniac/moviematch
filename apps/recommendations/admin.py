from django.contrib import admin

from apps.recommendations.models import DeckRequest


@admin.register(DeckRequest)
class DeckRequestAdmin(admin.ModelAdmin):
    list_display = ("id", "user", "mood", "era", "max_runtime", "created_at")
    list_filter = ("mood", "era", "only_my_services")
    list_select_related = ("user",)
    search_fields = ("=id", "user__email")
    raw_id_fields = ("user",)
    readonly_fields = ("id", "created_at", "updated_at")
    date_hierarchy = "created_at"
