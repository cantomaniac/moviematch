import pytest
from django.core.management import call_command
from django.urls import reverse


def test_schema_generates_without_warnings(tmp_path):
    # Fails if any endpoint is undocumented or ambiguous (same check as CI).
    call_command(
        "spectacular",
        "--validate",
        "--fail-on-warn",
        "--file",
        str(tmp_path / "schema.yml"),
    )


def test_schema_documents_jwt_and_error_format(client):
    response = client.get(reverse("schema"), {"format": "json"})

    assert response.status_code == 200
    schema = response.json()
    assert "jwtAuth" in schema["components"]["securitySchemes"]
    assert "ErrorResponse" in schema["components"]["schemas"]
    me_get = schema["paths"]["/api/v1/me/"]["get"]
    assert {"jwtAuth": []} in me_get["security"]  # session cookie also accepted
    assert "401" in me_get["responses"]


@pytest.mark.parametrize("url_name", ["docs", "redoc"])
def test_docs_pages_are_public(client, url_name):
    response = client.get(reverse(url_name))

    assert response.status_code == 200
