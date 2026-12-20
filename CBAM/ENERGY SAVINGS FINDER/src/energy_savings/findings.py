"""What a check returns: a rupee figure, how sure it is, how it was worked out, and what to do."""

from __future__ import annotations

from typing import Literal, Optional

from pydantic import BaseModel, Field

from .model import Bill

Kind = Literal[
    "exact",     # from the bill and the tariff alone, and the tariff file explains these bills
    "estimate",  # rests on an assumption (seasonal peak, demand at peak, day use) or on unreconciled bills
    "flag",      # money is visibly lost, but where or how much needs a site visit or the DISCOM
    "info",      # nothing to save here, worth knowing (screens out factories quickly)
]
Group = Literal["tariff", "billing", "usage"]


def lakh(x: float) -> str:
    """₹ in the way owners read it: ₹8.21 lakh, ₹68,412."""
    if abs(x) >= 100_000:
        return f"₹{x / 100_000:,.2f} lakh"
    return f"₹{inr(x)}"


def inr(x: float, decimals: int = 0) -> str:
    """Indian digit grouping: 1245600 -> 12,45,600."""
    neg = x < 0
    s = f"{abs(x):.{decimals}f}"
    whole, _, frac = s.partition(".")
    if len(whole) > 3:
        head, tail = whole[:-3], whole[-3:]
        groups = []
        while len(head) > 2:
            groups.insert(0, head[-2:])
            head = head[:-2]
        if head:
            groups.insert(0, head)
        whole = ",".join(groups + [tail])
    return ("-" if neg else "") + whole + (f".{frac}" if frac else "")


class Finding(BaseModel):
    code: str
    title: str
    group: Group
    kind: Kind
    summary: str
    annual_inr: float = 0.0               # central figure, charges before duty and taxes
    annual_low_inr: float = 0.0
    annual_high_inr: float = 0.0
    annual_with_taxes_inr: Optional[float] = None
    fix: str = ""
    capex_inr: Optional[tuple[float, float]] = None
    payback_months: Optional[tuple[float, float]] = None
    steps: list[str] = Field(default_factory=list)      # the working, one line per step, with the numbers
    evidence: list[str] = Field(default_factory=list)   # where each input was read
    assumptions: list[str] = Field(default_factory=list)
    needs_review: bool = False
    review_reasons: list[str] = Field(default_factory=list)
    bills_used: int = 0
    connection: Optional[str] = None

    def set_range(self, low: float, high: float, central: Optional[float] = None) -> None:
        self.annual_low_inr, self.annual_high_inr = round(low, 2), round(high, 2)
        self.annual_inr = round(central if central is not None else (low + high) / 2, 2)

    def set_exact(self, amount: float) -> None:
        self.set_range(amount, amount, amount)

    def uses(self, bill: Bill, *keys: str, threshold: float = 0.8) -> None:
        """Record the bill values this finding rests on, and send it to review if any is doubtful."""
        for k in keys:
            r = bill.r(k)
            if r is None:
                continue
            cite = f"{bill.label}: {k} = {r.value} ({r.cite()})"
            if cite not in self.evidence:
                self.evidence.append(cite)
            if r.needs_review or r.confidence < threshold:
                self.needs_review = True
                msg = f"{bill.label}: {k.replace('_', ' ')} = {r.value} was read with confidence {r.confidence:.2f}" \
                      + (" and is marked for review" if r.needs_review else "") + "; check it on the bill"
                if msg not in self.review_reasons:
                    self.review_reasons.append(msg)

    def review(self, reason: str) -> None:
        self.needs_review = True
        if reason not in self.review_reasons:
            self.review_reasons.append(reason)
