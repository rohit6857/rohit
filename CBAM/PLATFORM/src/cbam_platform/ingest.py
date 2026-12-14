"""Turn extractor output into data points the review screen and the calculation use.

The extractor (``CBAM/DOCUMENT EXTRACTOR``) returns one ``EvidenceDocument`` per uploaded file with
CBAM records: fuel activity, precursor purchases, production, electricity, sales. Each record keeps
references to the exact fields (page, box or cell, quoted text) it came from. Here each record becomes
one ``DataPoint`` dict; the evidence travels with it so every number in a report can be traced back
to the uploaded file.

Works on plain dicts (``EvidenceDocument.model_dump()``), so the platform does not need the extractor
installed to read saved results.
"""

from __future__ import annotations

from typing import Any, Optional


def _evidence(doc: dict, rec: dict, prefer: tuple[str, ...]) -> dict:
    refs = rec.get("evidence") or []
    pick = None
    for name in prefer:
        pick = next((r for r in refs if r.get("field", "").endswith(name)), None)
        if pick:
            break
    pick = pick or (refs[0] if refs else {})
    return dict(document_id=doc.get("document_id"), document_title=doc.get("file_name"), sha256=doc.get("sha256"),
                field=pick.get("field"), page=pick.get("page"), cell=pick.get("cell"), quote=pick.get("source_text"))


def _base(doc: dict, rec: dict, **kw) -> dict:
    out = dict(record_id=rec.get("record_id"), confidence=rec.get("confidence"),
               needs_review=(rec.get("data_quality") == "needs_review") or doc.get("status") == "needs_review",
               basis="document", note="; ".join(rec.get("notes") or []) or None)
    out.update(kw)
    return out


def _cn_from_hsn(hsn: Optional[str]) -> Optional[str]:
    if not hsn:
        return None
    d = "".join(ch for ch in str(hsn) if ch.isdigit())
    return d[:8] if len(d) >= 8 else (d or None)


def data_points_from_document(doc: dict) -> list[dict]:
    """One data point per CBAM record in an extracted document."""
    if doc.get("status") in ("duplicate", "failed", "unsupported"):
        return []
    out: list[dict] = []
    for rec in doc.get("records") or []:
        t = rec.get("record_type")
        if t == "fuel":
            out.append(_base(doc, rec, category="fuel", kind="purchase", name=rec["source_stream"],
                             period=rec.get("period"), value=rec["quantity"], unit=rec["unit"],
                             label=rec.get("description") or rec["source_stream"],
                             **_evidence(doc, rec, ("quantity",)),
                             extra={"invoice": rec.get("invoice_number"), "supplier": rec.get("supplier_name"),
                                    "document_kind": rec.get("document_kind")}))
            if rec.get("ncv") is not None:
                out.append(_base(doc, rec, category="fuel", kind="ncv", name=rec["source_stream"],
                                 period=rec.get("period"), value=rec["ncv"], unit=rec.get("ncv_unit") or "kcal/kg",
                                 label=f"{rec['source_stream']} NCV on invoice", **_evidence(doc, rec, ("ncv", "gcv"))))
        elif t == "precursor":
            good = rec["precursor_good"]
            category = "material" if good == "scrap" else "precursor"
            out.append(_base(doc, rec, category=category, kind="purchase", name=good, period=rec.get("period"),
                             value=rec["quantity_t"], unit="t", label=rec.get("description") or good,
                             **_evidence(doc, rec, ("quantity",)),
                             extra={"cn_code": _cn_from_hsn(rec.get("hsn_code")), "supplier": rec.get("supplier_name"),
                                    "supplier_gstin": rec.get("supplier_gstin"),
                                    "supplier_address": rec.get("supplier_installation_address"),
                                    "invoice": rec.get("invoice_number"), "heats": rec.get("heat_numbers")}))
        elif t == "output":
            if rec.get("cbam_good") is False:
                continue
            cn = rec.get("cn_code_suggestion") or _cn_from_hsn(rec.get("hsn_code")) or "unknown"
            out.append(_base(doc, rec, category="output", kind="production", name=cn, period=rec.get("period"),
                             value=rec["tonnes"], unit="t", label=rec.get("product_description") or cn,
                             **_evidence(doc, rec, ("tonnes", "good_output", "quantity"))))
        elif t == "electricity":
            out.append(_base(doc, rec, category="electricity", kind="consumption", name=rec.get("source") or "grid",
                             period=rec.get("period"), value=rec["quantity_mwh"], unit="MWh",
                             label=f"Electricity {rec.get('consumer_number') or ''}".strip(),
                             **_evidence(doc, rec, ("units", "kwh", "billed")),
                             extra={"consumer_number": rec.get("consumer_number"),
                                    "estimated_from_kvah": rec.get("estimated_from_kvah")}))
        elif t == "sale":
            if rec.get("cbam_good") is False:
                continue
            out.append(_base(doc, rec, category="sale", kind="shipment",
                             name=_cn_from_hsn(rec.get("hsn_code")) or "unknown", period=rec.get("period"),
                             value=rec["tonnes"], unit="t", label=rec.get("product_description") or "sale",
                             **_evidence(doc, rec, ("tonnes", "quantity")),
                             extra={"buyer": rec.get("buyer_name"), "country": rec.get("destination_country"),
                                    "is_eu": rec.get("is_eu"), "date": rec.get("date"),
                                    "voucher": rec.get("voucher_number")}))
    return out


def quarter_of(period: Optional[str]) -> Optional[str]:
    if not period or len(period) < 7:
        return None
    y, m = period[:4], int(period[5:7])
    return f"{y}-Q{(m - 1) // 3 + 1}"


def as_value_kwargs(dp: Any) -> dict:
    """Fields for an engine ``Value`` from a data point (dict or ORM row)."""
    g = (lambda k: dp.get(k)) if isinstance(dp, dict) else (lambda k: getattr(dp, k, None))
    evidence = []
    if g("document_title") or g("document_id"):
        evidence.append(dict(kind="document", title=g("document_title") or "document",
                             document_id=str(g("document_id")) if g("document_id") is not None else None,
                             sha256=g("sha256"), field=g("field"), page=g("page"), cell=g("cell"), quote=g("quote"),
                             note=g("note")))
    elif g("source_note"):
        evidence.append(dict(kind="person", title=g("source_note")))
    return dict(value=g("value"), unit=g("unit"), period=g("period"), basis=g("basis") or "user",
                evidence=evidence, label=g("label"), note=g("note"))
