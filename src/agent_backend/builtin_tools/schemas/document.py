from typing import Any

from pydantic import BaseModel, Field


class ValidateDocumentNumberRequest(BaseModel):
    document_type: Any | None = Field(
        default=None,
        examples=["cedula_ciudadania", "ppt", "CC"],
        description="Tipo de documento: cedula_ciudadania o ppt (también CC, cédula...).",
    )
    document_number: Any | None = Field(
        default=None,
        examples=["1234567890", "1.234.567.890"],
        description="Número del documento tal como lo escribió la persona; se ignoran espacios, puntos y guiones.",
    )


class ValidateDocumentNumberResponse(BaseModel):
    success: bool
    valid: bool | None = Field(default=None, description="True si el número es numérico y tiene el largo de su tipo.")
    document_type: str | None = Field(default=None, description="Tipo canónico, cuando se reconoce.")
    normalized_number: str | None = Field(default=None, description="Solo los dígitos, cuando el número es válido.")
    reason: str | None = Field(
        default=None,
        description="Motivo cuando no es válido: missing_type, unsupported_type, empty_number, not_numeric, too_short, too_long.",
    )
    errors: str | None = None
