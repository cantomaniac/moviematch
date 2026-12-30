from typing import Any

from django.conf import settings
from django.db import migrations, models


def copy_from_users(apps: Any, schema_editor: Any) -> None:
    """Give existing decks what they used until now: the user's current settings."""
    DeckRequest = apps.get_model("recommendations", "DeckRequest")
    decks = DeckRequest.objects.select_related("user").prefetch_related(
        "user__streaming_services"
    )
    for deck in decks:
        deck.country = deck.user.country or settings.DEFAULT_COUNTRY
        deck.service_ids = [p.pk for p in deck.user.streaming_services.all()]
        deck.save(update_fields=["country", "service_ids"])


class Migration(migrations.Migration):
    dependencies = [
        ("recommendations", "0003_deck_genre_weights"),
        ("users", "0002_user_streaming_services"),
    ]

    operations = [
        migrations.AddField(
            model_name="deckrequest",
            name="country",
            field=models.CharField(
                blank=True,
                help_text="Where the user was when it was made.",
                max_length=2,
            ),
        ),
        migrations.AddField(
            model_name="deckrequest",
            name="service_ids",
            field=models.JSONField(
                blank=True,
                default=list,
                help_text="IDs of the user's streaming services when it was made.",
            ),
        ),
        migrations.RunPython(copy_from_users, migrations.RunPython.noop),
    ]
