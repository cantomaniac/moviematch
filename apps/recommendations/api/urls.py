from django.urls import path

from apps.recommendations.api import views

app_name = "recommendations"

urlpatterns = [
    path("questionnaire/", views.QuestionnaireView.as_view(), name="questionnaire"),
]
