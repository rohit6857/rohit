"""Traced numbers: every value knows where it came from.

A ``Q`` (quantity) is either an *input* (read from a bill, typed in by a user, or taken from a
published table) or a *result* (worked out from other quantities by a named formula). Results keep
links to their inputs, so any number in a report can be unfolded down to the bills, cells and
published tables it rests on. This is the audit trail a verifier walks.
"""

from __future__ import annotations

import itertools
from dataclasses import dataclass, field
from typing import Callable, Iterable, Literal, Optional

Basis = Literal[
    "document",     # read from a source document (bill, invoice, register) by the extractor
    "reviewed",     # read from a document, then corrected by a person on the review screen
    "user",         # typed in by a person (no document behind it yet)
    "supplier",     # from a supplier's emissions communication
    "published",    # official / standard value (EU default, benchmark, IPCC factor)
    "assumption",   # a choice the tool or user made that a verifier must agree with
    "calculated",   # worked out from other quantities
]


@dataclass(frozen=True)
class Source:
    """Where an input value was read."""

    kind: Literal["document", "publication", "person", "supplier"]
    title: str                       # file name, regulation, or person
    document_id: Optional[str] = None
    sha256: Optional[str] = None
    field: Optional[str] = None
    page: Optional[int] = None
    cell: Optional[str] = None
    quote: Optional[str] = None
    reference: Optional[str] = None  # table / article / URL
    note: Optional[str] = None

    def short(self) -> str:
        bits = [self.title]
        if self.page:
            bits.append(f"p.{self.page}")
        if self.cell:
            bits.append(self.cell)
        if self.reference:
            bits.append(self.reference)
        if self.quote:
            bits.append(f'"{self.quote}"')
        return ", ".join(bits)


_ids = itertools.count(1)


@dataclass
class Q:
    """A traced quantity."""

    label: str
    value: float
    unit: str
    basis: Basis
    formula: Optional[str] = None             # human-readable, e.g. "AD × NCV × EF × OxF / 1000"
    inputs: dict[str, "Q"] = field(default_factory=dict)
    sources: list[Source] = field(default_factory=list)
    note: Optional[str] = None
    key: Optional[str] = None                 # stable name used in reports and tests
    id: int = field(default_factory=lambda: next(_ids))

    # ------------------------------------------------------------------ constructors

    @classmethod
    def input(cls, label: str, value: float, unit: str, basis: Basis, *sources: Source,
              note: str | None = None, key: str | None = None) -> "Q":
        return cls(label=label, value=float(value), unit=unit, basis=basis, sources=list(sources),
                   note=note, key=key)

    @classmethod
    def published(cls, label: str, value: float, unit: str, title: str, reference: str | None = None,
                  note: str | None = None, key: str | None = None) -> "Q":
        return cls.input(label, value, unit, "published",
                         Source(kind="publication", title=title, reference=reference), note=note, key=key)

    @classmethod
    def assumption(cls, label: str, value: float, unit: str, why: str, key: str | None = None) -> "Q":
        return cls.input(label, value, unit, "assumption", Source(kind="person", title="Assumption", note=why),
                         note=why, key=key)

    # ------------------------------------------------------------------ tree helpers

    def walk(self) -> Iterable["Q"]:
        seen: set[int] = set()
        stack = [self]
        while stack:
            q = stack.pop()
            if q.id in seen:
                continue
            seen.add(q.id)
            yield q
            stack.extend(reversed(list(q.inputs.values())))

    def leaves(self) -> list["Q"]:
        return [q for q in self.walk() if not q.inputs]

    def explain(self, depth: int = 0, max_depth: int = 8) -> str:
        pad = "  " * depth
        line = f"{pad}{self.label} = {fmt(self.value)} {self.unit}"
        if self.formula:
            line += f"   [{self.formula}]"
        elif self.sources:
            line += f"   <- {'; '.join(s.short() for s in self.sources)}"
        out = [line]
        if depth < max_depth:
            for name, q in self.inputs.items():
                out.append(q.explain(depth + 1, max_depth))
        return "\n".join(out)

    def __repr__(self) -> str:  # pragma: no cover - debugging aid
        return f"Q({self.label!r}={self.value!r} {self.unit})"


def calc(label: str, unit: str, formula: str, fn: Callable[..., float], key: str | None = None,
         note: str | None = None, **inputs: Q) -> Q:
    """Work out a result from named inputs, keeping the formula and the links."""
    value = float(fn(**{k: v.value for k, v in inputs.items()}))
    return Q(label=label, value=value, unit=unit, basis="calculated", formula=formula, inputs=dict(inputs),
             key=key, note=note)


def total(label: str, unit: str, parts: list[Q], key: str | None = None) -> Q:
    """Sum of several quantities (e.g. monthly bills)."""
    if not parts:
        return Q.input(label, 0.0, unit, "calculated", note="no entries", key=key)
    names = {f"{i + 1}. {p.label}": p for i, p in enumerate(parts)}
    return Q(label=label, value=float(sum(p.value for p in parts)), unit=unit, basis="calculated",
             formula="sum of " + str(len(parts)) + " entries", inputs=names, key=key)


def fmt(x: float) -> str:
    if x == 0:
        return "0"
    a = abs(x)
    if a >= 1000:
        return f"{x:,.1f}"
    if a >= 1:
        return f"{x:,.4f}".rstrip("0").rstrip(".")
    return f"{x:.6f}".rstrip("0").rstrip(".")
