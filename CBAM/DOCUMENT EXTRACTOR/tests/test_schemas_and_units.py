import json

import pytest
from anthropic.lib._parse._transform import transform_schema
from pydantic import TypeAdapter

from cbam_extractor.documents import SCHEMA_BY_TYPE, Classification
from cbam_extractor.units import is_known, normalise

from conftest import OUTPUTS, SAMPLE_TYPES


def _objects(schema):
    if isinstance(schema, dict):
        if schema.get("type") == "object":
            yield schema
        for v in schema.values():
            yield from _objects(v)
    elif isinstance(schema, list):
        for v in schema:
            yield from _objects(v)


@pytest.mark.parametrize("schema", [Classification, *SCHEMA_BY_TYPE.values()], ids=lambda s: s.__name__)
def test_schema_is_valid_for_structured_outputs(schema):
    sent = transform_schema(TypeAdapter(schema).json_schema())
    # Union types are capped per request (16) and costly to compile; the wire schema uses none.
    assert "anyOf" not in json.dumps(sent) and '"null"' not in json.dumps(sent)
    objects = list(_objects(sent))
    assert objects, "schema has no objects"
    for obj in objects:
        assert obj.get("additionalProperties") is False
        assert set(obj.get("required", [])) == set(obj.get("properties", {})), "every property must be required"


@pytest.mark.parametrize("name,doc_type", SAMPLE_TYPES.items())
def test_recorded_outputs_validate(name, doc_type):
    stem = name.rsplit(".", 1)[0]
    SCHEMA_BY_TYPE[doc_type].model_validate_json((OUTPUTS / f"{stem}.json").read_text())


@pytest.mark.parametrize("value,unit,expected,canon", [
    (48.5, "MT", 48.5, "t"),
    (48.5, "M.T.", 48.5, "t"),
    (1850, "Kgs", 1.85, "t"),
    (12, "KL", 12, "kL"),
    (12000, "Ltr", 12, "kL"),
    (1245600, "kWh", 1245.6, "MWh"),
    (1245600, "Units", 1245.6, "MWh"),
    (10, "Qtl", 1.0, "t"),
    (5, "टन", 5, "t"),
    (900, "SCM", 900, "Sm3"),
])
def test_unit_normalisation(value, unit, expected, canon):
    c = normalise(value, unit)
    assert c.unit == canon
    assert c.value == pytest.approx(expected)


def test_unknown_unit():
    assert normalise(5, "bundles") is None
    assert not is_known("bundles")
    assert normalise(5, None, default="MT").unit == "t"


def test_wire_absence_becomes_none():
    from cbam_extractor.fields import NumberField

    f = NumberField.model_validate({
        "found": False, "value": 0, "unit": "", "confidence": 0,
        "evidence": {"page": 0, "source_text": "", "box": {"x0": 0, "y0": 0, "x1": 0, "y1": 0}, "cell": ""},
    })
    assert f.value is None and f.unit is None and f.evidence.box is None and f.evidence.cell is None
    g = NumberField.model_validate({
        "found": True, "value": 0, "unit": "kWh", "confidence": 0.9,
        "evidence": {"page": 1, "source_text": "Open Access Units 0", "box": {"x0": 1, "y0": 2, "x1": 3, "y1": 4}, "cell": ""},
    })
    assert g.value == 0 and g.unit == "kWh" and g.evidence.box is not None
