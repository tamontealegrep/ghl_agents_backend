"""Built-in tool: checks that an identity document number has a valid shape for its type."""

from fastapi import APIRouter

from agent_backend.builtin_tools.schemas.document import (
    ValidateDocumentNumberRequest,
    ValidateDocumentNumberResponse,
)
from agent_backend.builtin_tools.services.document_validator import validate_document_number as validate_service

router = APIRouter()


@router.post("/validate-document-number", response_model=ValidateDocumentNumberResponse)
async def validate_document_number(req: ValidateDocumentNumberRequest):
    """Checks that a document number is numeric and has the length its type allows (cédula de ciudadanía or PPT).

    A number that is not valid is a normal answer (`valid` false and a `reason`), not an error.
    """
    try:
        return ValidateDocumentNumberResponse(success=True, **validate_service(req.document_type, req.document_number))
    except Exception as e:
        return ValidateDocumentNumberResponse(success=False, errors=str(e))
