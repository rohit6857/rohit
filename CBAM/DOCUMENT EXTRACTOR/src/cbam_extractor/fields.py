"""Field primitives that Claude fills in.

Every extracted value carries its own evidence (where on which page it was
read, verbatim) and the model's own confidence. The pipeline later adds a
grounded bounding box and an adjusted confidence; see ``grounding.py``.

These models are sent to the Messages API as a JSON schema (structured
outputs). Union types (``anyOf``, nullable types) make the compiled grammar
grow fast and the API caps them per request, so the wire schema has none:
absence is a ``found: false`` flag, an empty string or an all-zero box. On
the Python side those become ``None`` again, so the rest of the code can test
``field.value is None``.
"""

from __future__ import annotations

from enum import Enum
from typing import Annotated, Any, Optional

from pydantic import BaseModel, ConfigDict, Field, WithJsonSchema, model_validator


class _Closed(BaseModel):
    model_config = ConfigDict(extra="forbid")


class PixelBox(_Closed):
    """A box in absolute pixels on the page image that was sent to Claude."""

    x0: float
    y0: float
    x1: float
    y1: float


_BOX_WIRE = {
    "type": "object",
    "description": "Bounding box of source_text in absolute pixels of the page image (origin top-left). "
    "All zeros for spreadsheets or when not found.",
    "properties": {k: {"type": "number"} for k in ("x0", "y0", "x1", "y1")},
    "required": ["x0", "y0", "x1", "y1"],
    "additionalProperties": False,
}


def _str(description: str) -> WithJsonSchema:
    return WithJsonSchema({"type": "string", "description": description})


class Evidence(_Closed):
    """Where a value was read."""

    page: int = Field(description="1-based page number (or sheet number for spreadsheets). 0 when not found.")
    source_text: str = Field(
        description=(
            "The exact characters on the page the value was read from, copied verbatim in the "
            "original script (Devanagari, Gurmukhi or Latin), including the label when it sits on "
            "the same line, e.g. 'Units Consumed (kWh) 1,24,560'. Never paraphrase or translate. "
            "Empty when not found."
        )
    )
    box: Annotated[Optional[PixelBox], WithJsonSchema(_BOX_WIRE)]
    cell: Annotated[Optional[str], _str(
        "For spreadsheets and CSV only: the cell reference such as 'Sheet1!D14'. Empty otherwise.")]

    @model_validator(mode="after")
    def _empty_to_none(self) -> "Evidence":
        if self.box is not None and not any((self.box.x0, self.box.y0, self.box.x1, self.box.y1)):
            self.box = None
        if self.cell is not None and not self.cell.strip():
            self.cell = None
        return self


class Legibility(str, Enum):
    """How the value appears on the page. Feeds the confidence score and the review queue."""

    printed = "printed"  # clean machine print or a spreadsheet cell
    faint_or_blurred = "faint_or_blurred"  # readable but blurred, faded, skewed or low resolution
    handwritten = "handwritten"  # written by hand (kachha slips, registers, meter cards)
    stamped_over = "stamped_over"  # a stamp, signature or tape covers part of it
    corrected = "corrected"  # struck through, overwritten or cut and rewritten
    ditto = "ditto"  # a ditto mark or "do" repeating the value above


class _Valued(_Closed):
    found: bool = Field(description="True if the value is printed in the document. When false, fill the "
                                    "other fields with 0 or empty strings.")
    evidence: Evidence
    legibility: Legibility = Field(description=(
        "How the value appears: printed, faint_or_blurred, handwritten, stamped_over (a stamp or signature "
        "covers part of it), corrected (struck through or overwritten: report the final value), ditto (a ditto "
        "mark or 'do' repeats the value above: report that value). 'printed' when not found."))

    @model_validator(mode="before")
    @classmethod
    def _accept_nulls(cls, data: Any) -> Any:
        # Recorded outputs and hand-written fixtures may say value=None instead of found=false.
        if isinstance(data, dict):
            data = dict(data)
            if "found" not in data:
                data["found"] = data.get("value") is not None
            if data.get("evidence") is None:
                data["evidence"] = {"page": 0, "source_text": "", "box": None, "cell": None}
            data.setdefault("value", None)
            data.setdefault("legibility", "printed")
            data.setdefault("confidence", 0.0)
            if "unit" in cls.model_fields:
                data.setdefault("unit", None)
        return data

    @model_validator(mode="after")
    def _absent_to_none(self):
        if not self.found:
            self.value = None
            if "unit" in type(self).model_fields:
                self.unit = None
        if isinstance(self.value, str) and not self.value.strip():
            self.value = None
        return self


class NumberField(_Valued):
    value: Annotated[Optional[float], WithJsonSchema({
        "type": "number",
        "description": "The number as printed, with Indian digit grouping removed (1,24,560 -> 124560). "
        "0 when not found.",
    })]
    unit: Annotated[Optional[str], _str(
        "The unit exactly as printed (kWh, KVAH, MT, KL, SCM, Kgs ...). Empty when none is printed.")]
    confidence: float = Field(
        description="Your confidence from 0 to 1 that value and unit are correct. Use below 0.7 for blurred, "
        "handwritten or ambiguous text. 0 when not found."
    )

    @model_validator(mode="after")
    def _empty_unit(self) -> "NumberField":
        if self.unit is not None and not self.unit.strip():
            self.unit = None
        return self


class TextField(_Valued):
    value: Annotated[Optional[str], _str(
        "The value, transliterated to English if printed in Hindi or Punjabi. Empty when not found.")]
    confidence: float = Field(description="Your confidence from 0 to 1. 0 when not found.")


class DateField(_Valued):
    value: Annotated[Optional[str], _str(
        "ISO date YYYY-MM-DD. Indian documents print DD/MM/YYYY or DD-MM-YY. Empty when not found.")]
    confidence: float = Field(description="Your confidence from 0 to 1. 0 when not found.")


AnyField = NumberField | TextField | DateField
