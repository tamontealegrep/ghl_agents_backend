"""Shape check of an identity document number (numeric and the right length for its type).

It checks only what can be known from the number itself, before anything is looked up: that it has only digits
and a plausible length. Whether the document exists is for the lookup that follows (ADRES, a registry...).
"""

import re
from typing import Any

# Accepted document types -> (minimum digits, maximum digits). Add a type here to accept it in every company.
DOCUMENT_RULES: dict[str, tuple[int, int]] = {
    "cedula_ciudadania": (6, 10),
    "ppt": (6, 10),
}

_ALIASES = {
    "cc": "cedula_ciudadania",
    "c.c": "cedula_ciudadania",
    "cedula": "cedula_ciudadania",
    "cedula_ciudadania": "cedula_ciudadania",
    "cedula_de_ciudadania": "cedula_ciudadania",
    "ppt": "ppt",
    "permiso_por_proteccion_temporal": "ppt",
    "permiso_de_proteccion_temporal": "ppt",
}
_ACCENTS = str.maketrans("áéíóúüñ", "aeiouun")
_SEPARATORS = re.compile(r"[\s.\-]")  # "1.234.567.890", "1 234 567 890", "123-456"


def normalize_type(raw: Any) -> str | None:
    """The canonical document type (``cedula_ciudadania`` or ``ppt``) for what the caller sent, or None."""
    if raw is None:
        return None
    text = re.sub(r"[\s\-]+", "_", str(raw).strip().lower().translate(_ACCENTS))
    return _ALIASES.get(text)


def validate_document_number(raw_type: Any, raw_number: Any) -> dict[str, Any]:
    """Checks that a document number is numeric and has the length its type allows.

    Spaces, dots and hyphens are ignored (``1.234.567.890`` is ``1234567890``).

    Args:
        raw_type: Document type: ``cedula_ciudadania`` or ``ppt`` (also ``CC``, ``cédula``...).
        raw_number: The number as the person typed it.

    Returns:
        ``valid``; ``document_type`` (canonical, when recognised); ``normalized_number`` (only the digits, when the
        number is valid); ``reason`` when it is not (``missing_type``, ``unsupported_type``, ``empty_number``,
        ``not_numeric``, ``too_short`` or ``too_long``); ``errors`` with the same reason in words.
    """
    document_type = normalize_type(raw_type)
    if document_type is None:
        reason = "missing_type" if raw_type is None or not str(raw_type).strip() else "unsupported_type"
        return _invalid(None, reason, "Only the cédula de ciudadanía and the PPT are supported.")
    number = _SEPARATORS.sub("", "" if raw_number is None else str(raw_number))
    if not number:
        return _invalid(document_type, "empty_number", "The document number is empty.")
    if not number.isdigit():
        return _invalid(document_type, "not_numeric", "The document number must have only digits.")
    minimum, maximum = DOCUMENT_RULES[document_type]
    if len(number) < minimum:
        return _invalid(document_type, "too_short", f"The number has fewer than {minimum} digits.")
    if len(number) > maximum:
        return _invalid(document_type, "too_long", f"The number has more than {maximum} digits.")
    return {
        "valid": True,
        "document_type": document_type,
        "normalized_number": number,
        "reason": None,
        "errors": None,
    }


def _invalid(document_type: str | None, reason: str, message: str) -> dict[str, Any]:
    return {
        "valid": False,
        "document_type": document_type,
        "normalized_number": None,
        "reason": reason,
        "errors": message,
    }
