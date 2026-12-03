"""Prueba el endpoint /validate-document-number de punta a punta. Sin dependencias externas."""

from fastapi.testclient import TestClient
from tests.builtin_tools.app_factory import app

client = TestClient(app)


def test_a_valid_number_is_returned_clean():
    """A number with dots is valid and comes back with only its digits."""
    response = client.post(
        "/api/v1/validate-document-number", json={"document_type": "cedula_ciudadania", "document_number": "1.234.567.890"}
    )
    body = response.json()
    assert response.status_code == 200
    assert body["success"] is True and body["valid"] is True
    assert body["normalized_number"] == "1234567890" and body["reason"] is None


def test_an_invalid_number_is_a_normal_answer():
    """A number that is not valid is not an HTTP error: valid is false and the reason says why."""
    response = client.post("/api/v1/validate-document-number", json={"document_type": "ppt", "document_number": "12ab"})
    body = response.json()
    assert response.status_code == 200
    assert body["success"] is True and body["valid"] is False and body["reason"] == "not_numeric"


def test_the_tool_is_a_shared_builtin_route():
    """It is mounted with the shared tools, so every company can use it."""
    from agent_backend.tool_client import _builtin_tool_names

    assert "validate-document-number" in _builtin_tool_names()
