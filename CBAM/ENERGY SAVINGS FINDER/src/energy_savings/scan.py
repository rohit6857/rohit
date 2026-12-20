"""Run every check over a factory's bills and add the findings up without double counting."""

from __future__ import annotations

import math
from dataclasses import replace
from datetime import datetime, timezone
from typing import Optional

from pydantic import BaseModel, Field

from . import __version__
from .checks import (BILLING_CHECKS, TARIFF_CHECKS, Context, dg_set, peak_hours, prepare, recommended_cd,
                     specific_energy)
from .findings import Finding, inr
from .model import Bill, Site
from .simulate import simulate
from .tariff import tariff_for


class Connection(BaseModel):
    consumer_number: Optional[str]
    bills: int
    days: int
    first: str
    last: str
    annual_bill_inr: Optional[float] = None
    combined_tariff_saving_inr: float = 0.0
    combined_steps: list[str] = Field(default_factory=list)
    bills_explained: int = 0
    notes: list[str] = Field(default_factory=list)


class ScanResult(BaseModel):
    site: Site
    connections: list[Connection]
    findings: list[Finding]
    headline_inr: float              # tariff fixes together + exact avoidable charges, a year, before taxes
    headline_with_taxes_inr: Optional[float] = None
    flagged_low_inr: float = 0.0     # usage flags and billing questions, range
    flagged_high_inr: float = 0.0
    needs_review: bool = False
    unverified_tariff_values: list[str] = Field(default_factory=list)
    duplicates_dropped: list[str] = Field(default_factory=list)
    tool_version: str = __version__
    scanned_at: str

    def by_kind(self, *kinds: str) -> list[Finding]:
        return [f for f in self.findings if f.kind in kinds]


def dedupe(bills: list[Bill]) -> tuple[list[Bill], list[str]]:
    seen: dict[tuple, Bill] = {}
    dropped = []
    for b in bills:
        consumer = (b.consumer_number or "").replace(" ", "").upper()
        # Without a consumer number two connections can share billing dates, so nothing is merged.
        key = (consumer, b.period_start, b.period_end) if consumer else ("", b.bill_id)
        if key in seen:
            dropped.append(f"{b.bill_id} repeats {seen[key].bill_id} ({b.label})")
            continue
        seen[key] = b
    return list(seen.values()), dropped


def combined(ctx: Context) -> tuple[float, list[str]]:
    """All tariff fixes applied together, in order: power factor, then contract demand, then night tariff.

    Fixes interact (a better power factor lowers maximum demand, which lets contract demand fall further),
    so the total is worked out on one recalculated bill rather than by adding the findings.
    """
    site = ctx.site
    rows = [(b, ctx.usages[b.bill_id]) for b in ctx.bills if b.bill_id in ctx.usages]
    if not rows:
        return 0.0, []
    after = []
    for b, u in rows:
        pf, kwh = b.power_factor(), b.kwh()
        v = u
        if pf and kwh and pf < site.target_power_factor:
            # kVAh only: the fall in maximum demand that should follow is an assumption, kept out of the total.
            v = u.scaled(kwh / site.target_power_factor)
        after.append([b, u, v])
    steps = []
    # Contract demand is set from demand as measured, not as it should fall after power factor correction:
    # if the capacitors fail, demand returns and a surcharge follows. Lower it again once corrected bills show it.
    mds = [u.max_demand_kva for _, u, _ in after if u.max_demand_kva is not None and u.max_demand_kva > 0]
    cd = after[-1][1].contract_demand_kva
    same_cd = all(u.contract_demand_kva == cd for _, u, _ in after)
    if mds and len(mds) < len(after):
        steps.append("Contract demand left as it is: some bills have no maximum demand read")
    elif not same_cd:
        steps.append("Contract demand left as it is: it changed during these bills (see the contract demand finding)")
    if mds and len(mds) == len(after) and same_cd and max(mds) <= cd:
        share = tariff_for(rows[-1][0].last_day, site.discom).fixed_share
        new_cd, _ = recommended_cd(max(mds), share, [u for _, u, _ in after])
        if new_cd < cd - 5:
            for row in after:
                row[2] = replace(row[2], contract_demand_kva=new_cd)
            steps.append(f"Contract demand {inr(cd)} → {inr(new_cd)} kVA (highest recorded demand "
                         f"{inr(max(mds))} kVA ÷ {share})")
    for row in after:
        b, u, v = row
        if v.has_slots and v.option == "normal":
            limit = tariff_for(v.last_day, site.discom).night_day_limit * v.kvah_night
            if v.kvah_peak + v.kvah_normal <= limit:
                row[2] = replace(v, option="night")
    if any(v.option == "night" and u.option == "normal" for _, u, v in after):
        steps.append("Night tariff on the months that certainly qualify")
    before_total = sum(simulate(u).total for _, u, _ in after)
    after_total = sum(simulate(v).total for _, _, v in after)
    days = sum(b.days for b, _, _ in after)
    saving = (before_total - after_total) * 365 / days
    if any(b.power_factor() and b.power_factor() < site.target_power_factor for b, _, _ in after):
        steps.insert(0, f"Power factor raised to {site.target_power_factor} on every bill below it")
    steps.append(f"Recalculated charges ₹{inr(before_total)} → ₹{inr(after_total)} over {days} days = "
                 f"₹{inr(saving)} a year")
    return saving, steps


def scan(bills: list[Bill], site: Optional[Site] = None) -> ScanResult:
    site = site or Site()
    bills, dropped = dedupe(bills)
    groups: dict[str, list[Bill]] = {}
    for b in bills:
        # A bill with no consumer number read is grouped by its contract demand, the next best sign of
        # which connection it belongs to.
        key = (b.consumer_number or "").replace(" ", "").upper() or f"UNKNOWN-CD{b.v('contract_demand_kva')}"
        groups.setdefault(key, []).append(b)

    findings: list[Finding] = []
    connections: list[Connection] = []
    headline = 0.0
    tax_shares = []
    unverified: set[str] = set()
    ctxs = []
    for _, group in sorted(groups.items()):
        ctx = prepare(site, group)
        ctxs.append(ctx)
        for check in TARIFF_CHECKS + BILLING_CHECKS + (peak_hours,):
            findings += check(ctx)
        comb, comb_steps = combined(ctx)
        charges = [r.charges.total for r in ctx.recon.values() if r.charges]
        conn = Connection(
            consumer_number=ctx.connection, bills=len(ctx.bills), days=ctx.days,
            first=ctx.bills[0].period_start.isoformat(), last=ctx.bills[-1].period_end.isoformat(),
            annual_bill_inr=round(sum(charges) * 365 / ctx.days, 2) if charges and ctx.days else None,
            combined_tariff_saving_inr=round(comb, 2), combined_steps=comb_steps,
            bills_explained=sum(r.explained for r in ctx.recon.values()), notes=ctx.notes)
        connections.append(conn)
        headline += comb
        if (s := ctx.taxes()) is not None:
            tax_shares.append(s)
        for b in ctx.bills:
            try:
                unverified.update(tariff_for(b.last_day, site.discom).unverified())
            except LookupError:
                pass

    # Site-wide usage checks: production and DG logs belong to the factory, not to one connection.
    if ctxs:
        if len(ctxs) > 1:
            site_ctx = prepare(site, bills)
            site_ctx.groups = [c.bills for c in ctxs]
        else:
            site_ctx = ctxs[0]
        findings += specific_energy(site_ctx) + dg_set(site_ctx)

    exact_extra = sum(f.annual_inr for f in findings
                      if f.group == "billing" and f.kind == "exact" and f.code in ("late_payment", "demand_exceeded"))
    headline += exact_extra
    flagged = [f for f in findings if f.kind == "flag" or (f.kind == "estimate" and f.group in ("usage", "billing"))]
    order = {"exact": 0, "estimate": 1, "flag": 2, "info": 3}
    findings.sort(key=lambda f: (order[f.kind], -f.annual_inr))
    tax = sum(tax_shares) / len(tax_shares) if tax_shares else None
    return ScanResult(
        site=site, connections=connections, findings=findings,
        headline_inr=round(headline, 2),
        headline_with_taxes_inr=round(headline * (1 + tax), 2) if tax is not None else None,
        flagged_low_inr=round(sum(f.annual_low_inr for f in flagged), 2),
        flagged_high_inr=round(sum(f.annual_high_inr for f in flagged), 2),
        needs_review=any(f.needs_review for f in findings if f.kind != "info"),
        unverified_tariff_values=sorted(unverified),
        duplicates_dropped=dropped,
        scanned_at=datetime.now(timezone.utc).isoformat(timespec="seconds"),
    )
