import pytest

from agent_backend.builtin_tools.services.document_validator import normalize_type, validate_document_number


@pytest.mark.parametrize(
    ("document_type", "number", "expected"),
    [
        ("cedula_ciudadania", "1234567890", "1234567890"),
        ("CC", "1.234.567.890", "1234567890"),
        ("cédula", "1 234 567", "1234567"),
        ("ppt", "1234567", "1234567"),
        ("PPT", "123-456", "123456"),
        ("cedula_ciudadania", 1234567, "1234567"),
    ],
)
def test_a_numeric_number_of_the_right_length_is_valid(document_type, number, expected):
    """Six to ten digits are valid for a cédula and for a PPT; separators are ignored."""
    result = validate_document_number(document_type, number)
    assert result["valid"] is True and result["normalized_number"] == expected and result["reason"] is None


@pytest.mark.parametrize(
    ("document_type", "number", "reason"),
    [
        ("cedula_ciudadania", "12345", "too_short"),
        ("ppt", "12345678901", "too_long"),
        ("cc", "12ab4567", "not_numeric"),
        ("cc", "abc", "not_numeric"),
        ("cc", "", "empty_number"),
        ("cc", None, "empty_number"),
        ("other", "1234567", "unsupported_type"),
        ("pasaporte", "1234567", "unsupported_type"),
        (None, "1234567", "missing_type"),
        ("", "1234567", "missing_type"),
    ],
)
def test_an_invalid_number_says_why(document_type, number, reason):
    """An invalid number gives no normalized number and the reason."""
    result = validate_document_number(document_type, number)
    assert result["valid"] is False and result["normalized_number"] is None and result["reason"] == reason
    assert result["errors"]


def test_the_type_is_normalized():
    """CC, cédula and the long names are the same type; anything else is not recognised."""
    assert normalize_type("CC") == normalize_type("Cédula de ciudadanía") == "cedula_ciudadania"
    assert normalize_type("Permiso por protección temporal") == "ppt"
    assert normalize_type("passport") is None
