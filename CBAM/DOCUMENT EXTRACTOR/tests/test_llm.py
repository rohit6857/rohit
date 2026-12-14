"""ClaudeBackend request shape, with a fake Anthropic client."""

from types import SimpleNamespace

import pytest

from cbam_extractor.documents import Classification, DocType, ElectricityBill
from cbam_extractor.llm import (
    FALLBACK_BETA,
    ClaudeBackend,
    ExtractionIncomplete,
    ExtractionRefused,
)
from cbam_extractor.loaders import load_document

from conftest import DOCS, recorded_output


class FakeMessages:
    def __init__(self, parsed, stop_reason="end_turn", model="claude-opus-5-5"):
        self.parsed, self.stop_reason, self.model = parsed, stop_reason, model
        self.kwargs = None

    def parse(self, **kwargs):
        self.kwargs = kwargs
        return SimpleNamespace(parsed_output=self.parsed, stop_reason=self.stop_reason, model=self.model,
                               stop_details=SimpleNamespace(category="cyber"),
                               usage=SimpleNamespace(input_tokens=5000, output_tokens=900))


class FakeClient:
    def __init__(self, parsed, **kw):
        self.messages = FakeMessages(parsed, **kw)
        self.beta = SimpleNamespace(messages=FakeMessages(parsed, **kw))


@pytest.fixture(scope="module")
def bill():
    return load_document(DOCS / "electricity_bill_2026-10.pdf")


def test_extract_request(bill):
    parsed = ElectricityBill.model_validate(recorded_output("electricity_bill_2026-10"))
    client = FakeClient(parsed)
    out, info = ClaudeBackend(client).extract(bill, DocType.electricity_bill)
    assert out is parsed and info.input_tokens == 5000
    kw = client.beta.messages.kwargs
    assert kw["model"] == "claude-opus-5-5"
    assert kw["output_format"] is ElectricityBill
    assert kw["thinking"] == {"type": "adaptive"}
    assert kw["output_config"] == {"effort": "high"}
    assert kw["betas"] == [FALLBACK_BETA] and kw["fallbacks"] == "default"
    content = kw["messages"][0]["content"]
    images = [b for b in content if b["type"] == "image"]
    assert len(images) == 1 and images[0]["source"]["media_type"] == "image/png"
    assert any("<text_layer page=1>" in b.get("text", "") for b in content)
    assert client.messages.kwargs is None  # non-beta path unused


def test_classify_uses_small_model_without_fallbacks(bill):
    parsed = Classification(doc_type=DocType.electricity_bill, confidence=0.99, language="en", reason="DISCOM bill", printed_page_total=0)
    client = FakeClient(parsed, model="claude-haiku-5-5")
    c, info = ClaudeBackend(client).classify(bill)
    assert c.doc_type == DocType.electricity_bill
    kw = client.messages.kwargs
    assert kw["model"] == "claude-haiku-5-5" and kw["output_format"] is Classification
    assert kw["output_config"] == {"effort": "low"}
    assert "fallbacks" not in kw


def test_no_fallbacks_option(bill):
    parsed = ElectricityBill.model_validate(recorded_output("electricity_bill_2026-10"))
    client = FakeClient(parsed)
    ClaudeBackend(client, use_fallbacks=False).extract(bill, DocType.electricity_bill)
    assert client.messages.kwargs is not None and client.beta.messages.kwargs is None


def test_refusal_and_truncation(bill):
    with pytest.raises(ExtractionRefused):
        ClaudeBackend(FakeClient(None, stop_reason="refusal")).extract(bill, DocType.electricity_bill)
    with pytest.raises(ExtractionIncomplete):
        ClaudeBackend(FakeClient(None, stop_reason="max_tokens")).extract(bill, DocType.electricity_bill)


def test_spreadsheet_sent_as_text():
    doc = load_document(DOCS / "production_register_2026-10.xlsx")
    client = FakeClient(object())
    ClaudeBackend(client).extract(doc, DocType.production_log)
    content = client.beta.messages.kwargs["messages"][0]["content"]
    assert not [b for b in content if b["type"] == "image"]
    assert "Oct-2026!" not in content[0]["text"] and "E4=" in content[0]["text"]


def test_chunk_note_and_unreliable_text_layer_reach_the_prompt():
    from cbam_extractor.llm import page_blocks
    from cbam_extractor.loaders import split_for_extraction

    doc = load_document(DOCS / "electricity_bill_2026-10.pdf")
    doc.pages[0].text_layer_ok = False
    assert not any("<text_layer" in b.get("text", "") for b in page_blocks(doc.pages[0], 1))

    client = FakeClient(parsed=None)
    chunk = split_for_extraction(load_document(DOCS / "tally_sales_register_2026-10.csv"), max_rows=3)[1]
    assert "rows 4 to 6" in chunk.chunk_note
    try:
        ClaudeBackend(client=client).extract(chunk, DocType.sales_register)
    except Exception:
        pass
    prompt = client.beta.messages.kwargs["messages"][0]["content"][-1]["text"]
    assert "rows 4 to 6" in prompt
