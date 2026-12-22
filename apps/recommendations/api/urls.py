from django.urls import path

from apps.recommendations.api import views

app_name = "recommendations"

urlpatterns = [
    path("questionnaire/", views.QuestionnaireView.as_view(), name="questionnaire"),
    path("decks/", views.DeckListView.as_view(), name="decks"),
    path(
        "decks/<uuid:deck_id>/cards/",
        views.DeckCardsView.as_view(),
        name="deck-cards",
    ),
]
