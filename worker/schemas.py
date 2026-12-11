"""Pydantic models for what the model may return from each page: one source of truth for the tool schema sent to
Bedrock and for validating what comes back.

Validation is field by field: a value in the wrong shape (an ID number with a letter in it, a date as "10 April 1998")
is dropped and recorded in the audit, so the rules engine sees "not found" and refers the case to a person. Values that
pass are then grounded against the OCR text (extract.grounded) as before.
"""
from __future__ import annotations

from pydantic import BaseModel, ConfigDict, Field, ValidationError

DATE = r"^\d{4}-\d{2}-\d{2}$"


class Page(BaseModel):
    model_config = ConfigDict(extra="ignore", str_strip_whitespace=True)


class IdDocument(Page):
    first_names: str = Field("", max_length=80, description="Forenames as printed")
    surname: str = Field("", max_length=80, description="Surname as printed")
    id_number: str = Field("", pattern=r"^(\d{13})?$", description="13-digit South African ID number, digits only")
    date_of_birth: str = Field("", pattern=rf"^(\d{{4}}-\d{{2}}-\d{{2}})?$", description="YYYY-MM-DD")


class ProofOfAddress(Page):
    name: str = Field("", max_length=120, description="Name of the account holder on the document")
    line1: str = Field("", max_length=120, description="Street address line")
    suburb: str = Field("", max_length=80)
    city: str = Field("", max_length=80)
    postal_code: str = Field("", pattern=r"^(\d{4})?$", description="4-digit postal code")
    issue_date: str = Field("", pattern=rf"^(\d{{4}}-\d{{2}}-\d{{2}})?$", description="Date the document was issued, YYYY-MM-DD")
    issuer: str = Field("", max_length=120, description="Municipality or company that issued the document")


class BankLetter(Page):
    account_holder: str = Field("", max_length=120)
    bank: str = Field("", max_length=60)
    branch_code: str = Field("", pattern=r"^(\d{6})?$", description="6-digit branch code")
    account_number: str = Field("", pattern=r"^(\d{9,11})?$", description="Account number, digits only")
    issue_date: str = Field("", pattern=rf"^(\d{{4}}-\d{{2}}-\d{{2}})?$", description="YYYY-MM-DD")


MODELS: dict[str, type[Page]] = {"id_document": IdDocument, "proof_of_address": ProofOfAddress, "bank_letter": BankLetter}


def tool_schema(kind: str) -> dict:
    """JSON schema for the Bedrock tool: field names, types and descriptions. Patterns and lengths stay on our side
    (they are enforced by validate()), so the prompt the model sees is unchanged in substance."""
    props = {}
    for name, spec in MODELS[kind].model_json_schema()["properties"].items():
        props[name] = {"type": "string", **({"description": spec["description"]} if "description" in spec else {})}
    return {"type": "object", "properties": props}


def validate(kind: str, raw: dict) -> tuple[dict, list[dict]]:
    """Returns (valid fields, rejected [{field, model_value, reason}]). Never raises on bad model output."""
    model = MODELS[kind]
    good, rejected = {}, []
    for name in model.model_fields:
        if name not in raw:
            continue
        value = "" if raw[name] is None else str(raw[name])
        try:
            good[name] = getattr(model.model_validate({name: value}), name)
        except ValidationError as e:
            rejected.append({"field": name, "model_value": value[:80], "reason": e.errors()[0]["msg"]})
    return good, rejected
