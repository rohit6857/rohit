"""The savings checks.

Three groups, matching what a bill can and cannot tell:

* tariff savings (exact from the bill): power factor, contract demand, night tariff;
* billing errors and avoidable charges: recalculation mismatches, late payment, demand and voltage
  surcharges, estimated readings, wrong category, ToD peak use;
* usage flags (the bill shows waste exists, not where): kWh per tonne against peers and against the
  factory's own better months, DG set diesel per unit.

Each check returns ``Finding`` objects with the rupee figure, the working, the bill lines used and
what to do. All savings are charges before electricity duty and taxes; ``annual_with_taxes_inr`` adds
the bill's own duty share.
"""

from __future__ import annotations

import math
import statistics
from collections import defaultdict
from dataclasses import dataclass, field, replace
from datetime import date, timedelta
from typing import Optional

from .findings import Finding, inr, lakh
from .model import Bill, Site
from .simulate import Charges, Usage, simulate, tax_share, usage_from_bill
from .tariff import tariff_for

FULL_YEAR_DAYS = 350          # bills covering at least this many days count as a full year
RECON_REL, RECON_ABS = 0.02, 100.0  # recalculation must match the printed line within 2% or ₹100

# Benchmarks with a published source. Only sectors with a survey are listed; the rest are compared with
# their own months.
SECTOR_BENCHMARKS = {
    "steel_rerolling": {
        "kwh_per_t": (70, 170),
        "coal_kg_per_t": (62, 200),
        "source": "BEE (2022), Energy and Resource Mapping of MSMEs: Steel Re-Rolling (Mandi Gobindgarh & Ludhiana)",
    },
}
DG_KWH_PER_LITRE = (2.8, 3.4)
DG_SOURCE = "BEE Guide Book 3, Ch. 9 (DG sets), Table 9.5: 0.290-0.362 L/kWh measured on 22 sets"


FIXED_LINES = ("fixed charges",)
ENERGY_LINES = ("energy charges", "ToD surcharge", "ToD rebate")


def ceil_to(x: float, step: float) -> float:
    return math.ceil(x / step - 1e-9) * step


# --------------------------------------------------------------------------- context


@dataclass
class Reconciliation:
    bill: Bill
    charges: Optional[Charges]
    mismatches: list[tuple[str, float, float]] = field(default_factory=list)  # (line, ours, printed)
    compared: list[str] = field(default_factory=list)
    error: Optional[str] = None

    @property
    def explained(self) -> bool:
        return self.charges is not None and bool(self.compared) and not self.mismatches

    def explains(self, lines: tuple[str, ...]) -> Optional[bool]:
        """True if the named lines were on the bill and match, False if one differs, None if none was printed."""
        if self.charges is None:
            return False
        if not set(lines) & set(self.compared):
            return None
        return not any(name in lines for name, _, _ in self.mismatches)


@dataclass
class Context:
    """One connection's bills, prepared once for all checks."""

    site: Site
    bills: list[Bill]
    usages: dict[str, Usage] = field(default_factory=dict)
    recon: dict[str, Reconciliation] = field(default_factory=dict)
    notes: list[str] = field(default_factory=list)
    groups: list[list[Bill]] = field(default_factory=list)  # bills per connection, for site-wide checks

    @property
    def connection(self) -> Optional[str]:
        return self.bills[0].consumer_number if self.bills else None

    @property
    def days(self) -> int:
        return sum(b.days for b in self.bills)

    @property
    def full_year(self) -> bool:
        return self.days >= FULL_YEAR_DAYS

    @property
    def annual_factor(self) -> float:
        return 365 / self.days if self.days else 0.0

    @staticmethod
    def span(bills) -> int:
        return sum(b.days for b in bills)

    def taxes(self) -> Optional[float]:
        shares = [s for b in self.bills if (s := tax_share(b)) is not None]
        return statistics.median(shares) if shares else None

    def with_taxes(self, amount: float) -> Optional[float]:
        s = self.taxes()
        return round(amount * (1 + s), 2) if s is not None else None

    def explained(self, bills: list[Bill], lines: tuple[str, ...]) -> bool:
        """Does the tariff file reproduce these bills on the lines a saving depends on?

        A saving is only exact if it does. One or two bills out of line among many that match are billing
        errors (reported on their own), not a sign that the tariff is misunderstood; so at least 75% of the
        bills with those lines printed must match, and every bill when there are fewer than four.
        """
        results = [self.recon[b.bill_id].explains(lines) for b in bills]
        checked = [r for r in results if r is not None]
        if not checked or len(checked) < len(results) / 2:
            return False
        ok = sum(checked)
        return ok == len(checked) if len(checked) < 4 else ok / len(checked) >= 0.75

    def new(self, code: str, title: str, group, kind, summary: str) -> Finding:
        return Finding(code=code, title=title, group=group, kind=kind, summary=summary, connection=self.connection)


def prepare(site: Site, bills: list[Bill]) -> Context:
    ctx = Context(site=site, bills=sorted(bills, key=lambda b: b.period_start))
    for b in ctx.bills:
        try:
            u = usage_from_bill(b, site.industry, site.discom)
        except (ValueError, LookupError) as exc:
            ctx.recon[b.bill_id] = Reconciliation(b, None, error=str(exc))
            ctx.notes.append(str(exc))
            continue
        rec = reconcile(b, u)
        ctx.recon[b.bill_id] = rec
        if rec.error:
            ctx.notes.append(f"{b.label}: {rec.error}")
            continue
        ctx.usages[b.bill_id] = u  # only bills the tariff files can recalculate take part in the checks
    return ctx


def reconcile(b: Bill, u: Usage) -> Reconciliation:
    try:
        ch = simulate(u)
    except (ValueError, LookupError) as exc:
        return Reconciliation(b, None, error=str(exc))
    rec = Reconciliation(b, ch)
    lines = [("fixed charges", ch.fixed, b.v("fixed_charges_inr")),
             ("energy charges", ch.energy, b.v("energy_charges_inr"))]
    if ch.tod_from_slots:
        lines += [("ToD surcharge", ch.tod_surcharge, b.v("tod_surcharge_inr")),
                  ("ToD rebate", ch.tod_rebate, b.v("tod_rebate_inr"))]
    for name, ours, printed in lines:
        if printed is None:
            continue
        rec.compared.append(name)
        if abs(ours - printed) > max(RECON_ABS, RECON_REL * abs(printed)):
            rec.mismatches.append((name, ours, printed))
    return rec


def _bill_cost(u: Usage) -> float:
    return simulate(u).total


# --------------------------------------------------------------------------- tariff savings


def power_factor(ctx: Context) -> list[Finding]:
    target = ctx.site.target_power_factor
    rows = []
    for b in ctx.bills:
        u, kwh, pf = ctx.usages.get(b.bill_id), b.kwh(), b.power_factor()
        if u is None or not kwh or not pf:
            continue
        rows.append((b, u, kwh, pf))
    if not rows:
        return []
    worst = min(pf for *_, pf in rows)
    if worst >= target:
        f = ctx.new("power_factor_ok", "Power factor is already good", "tariff", "info",
                    f"Power factor was {worst:.3f} or better on every bill, at or above the {target} target. "
                    "Nothing to save on kVAh billing.")
        f.bills_used = len(rows)
        return [f]

    energy_part = demand_part = 0.0
    used, steps = [], []
    for b, u, kwh, pf in rows:
        if pf >= target:
            continue
        kvah_after = kwh / target
        after = u.scaled(kvah_after)
        e = _bill_cost(u) - _bill_cost(after)
        d = 0.0
        if u.max_demand_kva is not None:
            d = _bill_cost(after) - _bill_cost(replace(after, max_demand_kva=u.max_demand_kva * pf / target))
        energy_part += e
        demand_part += d
        used.append(b)
        steps.append(f"{b.label}: PF {pf:.3f}. {inr(u.kvah)} kVAh now; at PF {target} the same {inr(kwh)} kWh "
                     f"bill as {inr(kvah_after)} kVAh, {inr(u.kvah - kvah_after)} fewer, saving ₹{inr(e)}"
                     + (f" on energy, ToD and FPPAS, and ₹{inr(d)} on demand charges" if d > 0.5 else ""))

    days = ctx.span(b for b, *_ in rows)   # every bill that could be judged, including those already at target
    k = 365 / days
    full_year = days >= FULL_YEAR_DAYS
    annual_e, annual_d = energy_part * k, demand_part * k
    exact = full_year and ctx.explained(used, ENERGY_LINES)
    f = ctx.new("power_factor", "Improve power factor", "tariff", "exact" if exact else "estimate",
                f"Punjab bills energy in kVAh, so a low power factor pays for units that do no work. Lifting it from "
                f"{worst:.2f} (worst month) to {target} saves {lakh(annual_e)} a year"
                + (f", plus up to {lakh(annual_d)} on demand charges." if annual_d >= 1 else "."))
    # The energy part is exact; the demand part rests on an assumption, so it only widens the range.
    f.set_range(annual_e, annual_e + annual_d, annual_e)
    f.annual_with_taxes_inr = ctx.with_taxes(f.annual_inr)
    f.bills_used = len(used)
    f.steps = ["kVAh = kWh ÷ power factor, so at the target PF each bill's kVAh = kWh ÷ "
               f"{target}. The bill is recalculated at the tariff with the lower kVAh; ToD slots, FPPAS and "
               "voltage charges scale with the kVAh."] + steps
    if annual_d >= 1:
        f.steps.append("Demand charges: maximum demand in kVA falls by PF now ÷ target PF, which lowers the "
                       "fixed charge only in months when demand was above 80% of contract demand.")
    f.steps.append(f"Over {days} days of bills: ₹{inr(energy_part)} × 365 ÷ {days} = ₹{inr(annual_e)} a year"
                   + (f", plus up to ₹{inr(annual_d)} on demand charges" if annual_d >= 1 else ""))

    # Capacitor size: kVAr = kW × (tan φ1 − tan φ2) at the highest demand.
    peak_kw = max((u.max_demand_kva or 0) * pf for _, u, _, pf in rows)
    if peak_kw:
        kvar = peak_kw * (math.tan(math.acos(worst)) - math.tan(math.acos(target)))
        kvar = ceil_to(kvar, 25)
        lo, hi = ctx.site.apfc_inr_per_kvar
        f.capex_inr = (kvar * lo, kvar * hi)
        monthly = f.annual_inr / 12
        if monthly > 0:
            f.payback_months = (round(kvar * lo / monthly, 1), round(kvar * hi / monthly, 1))
        f.steps.append(f"Capacitor size: peak load ≈ {inr(peak_kw)} kW (max demand × PF); kVAr = kW × (tan(acos "
                       f"{worst:.3f}) − tan(acos {target})) ≈ {kvar:g} kVAr, rounded up to 25 kVAr")
        f.fix = (f"Install or repair an automatic power factor correction (APFC) panel of about {kvar:g} kVAr at "
                 f"the main incomer, set to hold PF at {target}. Rough cost {lakh(kvar * lo)}–{lakh(kvar * hi)} "
                 "(market estimate, get quotes). Check the existing capacitors first: a failed step or blown "
                 "fuse is the most common cause and costs far less.")
    else:
        f.fix = f"Install or repair an APFC panel to hold PF at {target}. Size it from the maximum demand."
    f.assumptions = [f"Target power factor {target}: a correctly sized APFC panel holds 0.98-0.99.",
                     "Overcorrecting to a leading power factor also adds kVAh; the panel must switch off steps at "
                     "light load."]
    if annual_d >= 1:
        f.assumptions.append("Demand saving assumes the power factor at the time of maximum demand equals the "
                             "month's average (estimate, shown as the upper end of the range).")
    if not full_year:
        f.assumptions.append(f"Only {days} days of bills could be used: the annual figure is scaled up.")
    for b in used:
        f.uses(b, "units_consumed_kwh", "units_consumed_kvah", "average_power_factor", "maximum_demand_kva",
               threshold=ctx.site.review_threshold)
    _unexplained(ctx, f, used, ENERGY_LINES)
    return [f]


def contract_demand(ctx: Context) -> list[Finding]:
    rows = [(b, ctx.usages[b.bill_id]) for b in ctx.bills if b.bill_id in ctx.usages]
    with_md = [(b, u) for b, u in rows if u.max_demand_kva is not None and u.max_demand_kva > 0]
    if not with_md:
        return []
    cds = sorted({u.contract_demand_kva for _, u in with_md})
    if len(cds) > 1:
        # Contract demand changed during the year: judge the current contract on the bills since the change.
        latest = with_md[-1][1].contract_demand_kva
        with_md = [(b, u) for b, u in with_md if u.contract_demand_kva == latest]
        rows = [(b, u) for b, u in rows if u.contract_demand_kva == latest]
    cd = with_md[-1][1].contract_demand_kva
    md_max = max(u.max_demand_kva for _, u in with_md)
    peak_bill = max(with_md, key=lambda r: r[1].max_demand_kva)[0]
    share = tariff_for(peak_bill.last_day, ctx.site.discom).fixed_share
    out: list[Finding] = []

    if md_max > cd:
        out.append(_demand_exceeded(ctx, with_md, cd, md_max))
        return out

    new_cd, floored = recommended_cd(md_max, share, [u for _, u in with_md])
    if new_cd >= cd - 5:
        f = ctx.new("contract_demand_ok", "Contract demand fits", "tariff", "info",
                    f"Highest demand was {inr(md_max)} kVA against {inr(cd)} kVA contract demand. Fixed charges "
                    f"already follow actual demand, so lowering the contract saves little.")
        f.bills_used = len(with_md)
        return [f]

    saving, steps = 0.0, []
    cats_before, cats_after = set(), set()
    for b, u in with_md:
        before, after = simulate(u), simulate(replace(u, contract_demand_kva=new_cd))
        cats_before.update(before.categories)
        cats_after.update(after.categories)
        s = before.total - after.total
        saving += s
        steps.append(f"{b.label}: max demand {inr(u.max_demand_kva)} kVA. Billed demand {inr(before.billable_demand_kva)} "
                     f"→ {inr(after.billable_demand_kva)} kVA; charges ₹{inr(before.total)} → ₹{inr(after.total)}, "
                     f"saving ₹{inr(s)}")
    days = sum(b.days for b, _ in with_md)
    annual = saving * 365 / days
    complete = days >= FULL_YEAR_DAYS and len(with_md) == len(rows)
    exact = complete and ctx.explained([b for b, _ in with_md], FIXED_LINES)
    f = ctx.new("contract_demand", "Lower the contract demand", "tariff", "exact" if exact else "estimate",
                f"Fixed charges are paid on at least {share:.0%} of contract demand. Your highest demand was "
                f"{inr(md_max)} kVA, so {inr(cd)} kVA can come down to {inr(new_cd)} kVA, saving about "
                f"{lakh(annual)} a year.")
    f.set_exact(annual)
    f.annual_with_taxes_inr = ctx.with_taxes(annual)
    f.bills_used = len(with_md)
    f.steps = [f"Billed demand = max({share:.0%} × contract demand, actual max demand), capped at contract demand.",
               f"Highest recorded demand {inr(md_max)} kVA ({peak_bill.label}). New contract demand = "
               f"{inr(md_max)} ÷ {share} = {md_max / share:,.1f}, rounded up to {inr(new_cd)} kVA. Below this the "
               f"fixed charge would not fall further (it follows actual demand), so this is the most that is "
               f"worth cutting, and it leaves {new_cd / md_max - 1:.0%} headroom above the highest peak."] + steps
    f.steps.append(f"₹{inr(saving)} over {days} days × 365 ÷ {days} = ₹{inr(annual)} a year")
    if floored:
        f.steps.append(f"{inr(new_cd)} kVA is the smallest contract demand in the Medium Supply tariff; smaller "
                       "connections move to Small Power, which this tool does not cover.")
    if cats_after != cats_before:
        f.steps.append(f"The lower contract demand moves the connection from {', '.join(sorted(cats_before))} to "
                       f"{', '.join(sorted(cats_after))}; the recalculation uses that category's rates.")
        f.assumptions.append("A category change also depends on sanctioned load and supply voltage; confirm "
                             "with PSPCL before applying.")
    f.fix = (f"Apply to PSPCL to reduce contract demand from {inr(cd)} to {inr(new_cd)} kVA. Check the Supply "
             "Code's conditions (minimum period since the last change, any fee) and plan for expansion: demand "
             "above the new contract is charged a demand surcharge.")
    f.capex_inr = (0.0, 0.0)
    if not complete:
        f.assumptions.append(f"Bills cover {days} days" + (" and some bills have no maximum demand read"
                             if len(with_md) < len(rows) else "") +
                             ": a seasonal peak may be missing. Use 12 months of bills before applying.")
    f.assumptions.append("Demand in coming months stays at or below the highest of these bills.")
    if len(cds) > 1:
        f.assumptions.append(f"Contract demand changed during these bills ({', '.join(inr(x) for x in cds)} kVA); only "
                             f"the {len(with_md)} bill(s) since the change at {inr(cd)} kVA are used.")
    for b, _ in with_md:
        f.uses(b, "contract_demand_kva", "maximum_demand_kva", threshold=ctx.site.review_threshold)
    _unexplained(ctx, f, [b for b, _ in with_md], FIXED_LINES)
    out.append(f)
    return out


def recommended_cd(md_max: float, share: float, usages: list[Usage]) -> tuple[float, bool]:
    """Lowest contract demand worth asking for: highest demand ÷ 80%, rounded up to 5 kVA, but not below the
    smallest category every bill's tariff year covers. Returns (kVA, whether the category floor applied)."""
    new_cd = ceil_to(md_max / share, 5)
    floor = 0.0
    for u in usages:
        for d in {u.start, u.last_day}:
            t = tariff_for(d, u.discom)
            floor = max(floor, min(c.above_kva for c in t.categories if c.industry == u.industry))
    floor = ceil_to(floor + 1, 5)
    return (floor, True) if new_cd < floor else (new_cd, False)


def _demand_exceeded(ctx: Context, rows, cd: float, md_max: float) -> Finding:
    over = [(b, u) for b, u in rows if u.max_demand_kva > cd]
    printed = sum(b.v("demand_surcharge_inr") or 0.0 for b, _ in over)
    by_tariff = sum(simulate(u).demand_surcharge for _, u in over)
    paid = printed if printed else by_tariff
    new_cd = ceil_to(md_max * 1.05, 5)
    extra_fixed = sum(simulate(replace(u, contract_demand_kva=new_cd)).fixed - simulate(u).fixed for _, u in rows)
    days = sum(b.days for b, _ in rows)
    net = (paid - extra_fixed) * 365 / days
    kind = "exact" if printed and days >= FULL_YEAR_DAYS else "estimate"
    f = ctx.new("demand_exceeded", "Demand went above the contract", "billing", kind,
                f"Demand went above the {inr(cd)} kVA contract on {len(over)} bill(s), up to {inr(md_max)} kVA. "
                + (f"The bills charged ₹{inr(printed)} in demand surcharge." if printed else
                   f"At the tariff's demand surcharge that costs about ₹{inr(by_tariff)}."))
    f.set_exact(max(net, 0.0))
    f.annual_with_taxes_inr = ctx.with_taxes(f.annual_inr)
    f.bills_used = len(rows)
    f.steps = [f"{b.label}: max demand {inr(u.max_demand_kva)} kVA, {inr(u.max_demand_kva - cd)} kVA over contract"
               + (f", demand surcharge on bill ₹{inr(b.v('demand_surcharge_inr'))}" if b.v("demand_surcharge_inr") else "")
               for b, u in over]
    f.steps.append(f"Raising contract demand to {inr(new_cd)} kVA (5% above the highest peak) adds ₹{inr(extra_fixed)} "
                   f"in fixed charges over the same bills, against ₹{inr(paid)} of surcharge avoided.")
    f.fix = (f"Either control the peak (stagger furnace and motor starts, a demand controller) or apply to raise "
             f"contract demand to about {inr(new_cd)} kVA." if net > 0 else
             "The surcharge is smaller than the extra fixed charges of a higher contract: control the peak instead "
             "(stagger starts, a demand controller).")
    if not printed:
        f.assumptions.append("No demand surcharge line was read; the tariff file's rate is from the FY 2023-24 "
                             "conditions and is not confirmed for this year.")
    for b, _ in over:
        f.uses(b, "contract_demand_kva", "maximum_demand_kva", "demand_surcharge_inr", threshold=ctx.site.review_threshold)
    return f


def night_tariff(ctx: Context) -> list[Finding]:
    rows = [(b, ctx.usages[b.bill_id]) for b in ctx.bills if b.bill_id in ctx.usages]
    slotted = [(b, u) for b, u in rows if u.has_slots and u.option == "normal"]
    if not slotted:
        if rows and not any(u.has_slots for _, u in rows):
            f = ctx.new("night_tariff_no_data", "Night tariff: slot units not on the bill", "tariff", "info",
                        "The bills do not print units by time of day, so night tariff fit cannot be worked out. "
                        "Ask PSPCL for the meter's time-of-day (MRI) data.")
            return [f]
        return []
    sure = sure_saving = maybe_saving = 0.0
    sure_bills, maybe_bills, steps = [], [], []
    for b, u in slotted:
        limit = ctx_limit(u) * u.kvah_night
        day_upper = u.kvah_peak + u.kvah_normal  # includes 6-10 AM, which the night tariff allows
        if day_upper > u.kvah_night:
            continue  # mostly a day-time factory this month
        s = _bill_cost(u) - _bill_cost(replace(u, option="night"))
        if day_upper <= limit:
            sure_saving += s
            sure_bills.append(b)
            steps.append(f"{b.label}: night {inr(u.kvah_night)} kVAh, all other slots {inr(day_upper)} kVAh ≤ 10% "
                         f"limit {inr(limit)}; night tariff saves ₹{inr(s)}")
        else:
            maybe_saving += s
            maybe_bills.append(b)
            steps.append(f"{b.label}: night {inr(u.kvah_night)} kVAh, other slots {inr(day_upper)} kVAh, above the "
                         f"10% limit {inr(limit)} unless most of it is 6-10 AM; would save ₹{inr(s)} if within")
    if not sure_bills and not maybe_bills:
        f = ctx.new("night_tariff_no_fit", "Night tariff does not fit", "tariff", "info",
                    "The factory uses most of its power by day, so the special night tariff would not apply.")
        f.bills_used = len(slotted)
        return [f]
    days = ctx.span(b for b, _ in slotted)
    k = 365 / days
    exact = (bool(sure_bills) and not maybe_bills and days >= FULL_YEAR_DAYS
             and ctx.explained(sure_bills, FIXED_LINES + ENERGY_LINES))
    f = ctx.new("night_tariff", "Switch to the night tariff", "tariff", "exact" if exact else "estimate",
                f"The factory runs mainly 10 PM to 6 AM. The special night tariff halves fixed charges and bills "
                f"night units at ₹5.50/kVAh: about {lakh((sure_saving + maybe_saving) * k)} a year"
                + (" if day use stays within the limit." if maybe_bills else "."))
    f.set_range(sure_saving * k, (sure_saving + maybe_saving) * k, (sure_saving + maybe_saving) * k)
    f.annual_with_taxes_inr = ctx.with_taxes(f.annual_inr)
    f.bills_used = len(slotted)
    f.steps = ["Night tariff: 10 PM-6 AM at ₹5.50/kVAh, 6 AM-10 AM at normal rates, 50% fixed charges, no ToD "
               "rebate. Use between 10 AM and 10 PM may be at most 10% of night units, or the month is billed "
               "normally. The bill's day and peak slots include 6-10 AM, so they are an upper bound."] + steps
    f.fix = ("Apply to PSPCL for the night tariff with one month's written notice. Keep 10 AM-10 PM use under "
             "10% of night units every month (lighting, office, maintenance only).")
    if maybe_bills:
        f.assumptions.append(f"{len(maybe_bills)} bill(s) pass only if most day-slot units fall between 6 and "
                             "10 AM. Get the meter's hourly (MRI) data from PSPCL to confirm.")
    unverified = [x for x in tariff_for(slotted[-1][0].last_day, ctx.site.discom).unverified()
                  if "night" in x or "floor" in x]
    if unverified:
        f.assumptions.append("Not confirmed for this year in the tariff file: " + ", ".join(unverified) + ".")
    for b in sure_bills + maybe_bills:
        f.uses(b, "kvah_night", "kvah_peak", "kvah_normal", threshold=ctx.site.review_threshold)
    _unexplained(ctx, f, sure_bills + maybe_bills, FIXED_LINES + ENERGY_LINES)
    return [f]


def ctx_limit(u: Usage) -> float:
    return tariff_for(u.last_day, u.discom).night_day_limit


# --------------------------------------------------------------------------- billing errors and avoidable charges


def recalculation(ctx: Context) -> list[Finding]:
    over, under, steps, bills = 0.0, 0.0, [], []
    for b in ctx.bills:
        rec = ctx.recon.get(b.bill_id)
        if not rec or not rec.mismatches:
            continue
        bills.append(b)
        for name, ours, printed in rec.mismatches:
            diff = printed - ours
            if diff > 0:
                over += diff
            else:
                under += -diff
            steps.append(f"{b.label}: {name} on bill ₹{inr(printed)}, recalculated ₹{inr(ours)} "
                         f"({'+' if diff > 0 else '−'}₹{inr(abs(diff))})")
    if not bills:
        return []
    f = ctx.new("recalculation_mismatch", "Bill lines that do not match the tariff", "billing", "flag",
                f"{len(bills)} bill(s) have charges that differ from a recalculation at the published tariff: "
                f"₹{inr(over)} more than expected" + (f" and ₹{inr(under)} less" if under else "") + ".")
    f.set_range(0.0, over, over)
    f.bills_used = len(bills)
    f.steps = ["Each bill is recalculated from its contract demand, maximum demand, kVAh and ToD slots at the "
               "tariff for its dates, and compared line by line (tolerance 2% or ₹100)."] + steps
    f.fix = ("Ask PSPCL (the SDO's office) to explain these lines. Typical causes: wrong category or contract "
             "demand in their system, a wrong multiplying factor, an arrears or adjustment folded into a line. "
             "Excess billing is refundable as a credit on later bills.")
    f.assumptions = ["A mismatch can also mean the bill was read wrongly or the tariff file is missing a rule. "
                     "Confirm on the paper bill before raising it."]
    f.review("Recalculation differences must be checked by a person before telling the factory")
    for b in bills:
        f.uses(b, "fixed_charges_inr", "energy_charges_inr", "tod_surcharge_inr", "tod_rebate_inr",
               "contract_demand_kva", "maximum_demand_kva", "units_consumed_kvah", threshold=ctx.site.review_threshold)
    return [f]


def late_payment(ctx: Context) -> list[Finding]:
    hits = [b for b in ctx.bills if (b.v("late_payment_surcharge_inr") or 0) > 0]
    if not hits:
        return []
    paid = sum(b.v("late_payment_surcharge_inr") for b in hits)
    annual = paid * ctx.annual_factor
    f = ctx.new("late_payment", "Late payment surcharge", "billing", "exact",
                f"Late payment surcharge of ₹{inr(paid)} was charged on {len(hits)} of {len(ctx.bills)} bills.")
    f.set_exact(annual)
    f.bills_used = len(hits)
    f.steps = [f"{b.label}: late payment surcharge ₹{inr(b.v('late_payment_surcharge_inr'))}" for b in hits]
    f.steps.append(f"₹{inr(paid)} × 365 ÷ {ctx.days} days = ₹{inr(annual)} a year")
    f.fix = "Pay by the due date: set up auto-debit or a calendar reminder for the PSPCL due date."
    for b in hits:
        f.uses(b, "late_payment_surcharge_inr", threshold=ctx.site.review_threshold)
    return [f]


def voltage_surcharge(ctx: Context) -> list[Finding]:
    hits = [b for b in ctx.bills if (b.v("voltage_surcharge_inr") or 0) > 0]
    if not hits:
        return []
    paid = sum(b.v("voltage_surcharge_inr") for b in hits)
    f = ctx.new("voltage_surcharge", "Voltage surcharge", "billing", "flag",
                f"₹{inr(paid)} of voltage surcharge was charged: supply is taken at a lower voltage than the "
                "tariff specifies for this load.")
    f.set_range(0.0, paid * ctx.annual_factor, paid * ctx.annual_factor)
    f.bills_used = len(hits)
    f.steps = [f"{b.label}: voltage surcharge ₹{inr(b.v('voltage_surcharge_inr'))}" for b in hits]
    f.fix = ("Shifting to supply at the specified voltage removes it, but needs a substation and transformer. "
             "Worth costing only for large loads; first confirm the surcharge is correct for your supply voltage.")
    for b in hits:
        f.uses(b, "voltage_surcharge_inr", "supply_voltage_kv", threshold=ctx.site.review_threshold)
    return [f]


def estimated_readings(ctx: Context) -> list[Finding]:
    hits = [b for b in ctx.bills if b.reading_status == "estimated"]
    if not hits:
        return []
    f = ctx.new("estimated_reading", "Estimated meter readings", "billing", "flag",
                f"{len(hits)} bill(s) were raised on an estimated reading. Estimated bills are later corrected "
                "in one lump, often with a large arrears line.")
    f.bills_used = len(hits)
    f.steps = [f"{b.label}: reading marked estimated / provisional" for b in hits]
    f.fix = "Ask PSPCL for an actual reading and a corrected bill; keep a photo of the meter on the reading date."
    return [f]


def category(ctx: Context) -> list[Finding]:
    out = []
    for b in ctx.bills:
        printed = (b.tariff_category or "").upper()
        rec = ctx.recon.get(b.bill_id)
        if not printed or not rec or not rec.charges:
            continue
        ours = rec.charges.categories[-1]
        printed_ms = "MS" in printed.split() or "MEDIUM" in printed
        printed_ls = "LS" in printed.split() or "LARGE" in printed
        printed_piu = "PIU" in printed or "POWER INTENSIVE" in printed
        problem = None
        if printed_ms and ours.startswith("LS"):
            problem = f"billed as Medium Supply but contract demand {inr(b.v('contract_demand_kva'))} kVA is Large Supply"
        elif printed_ls and ours.startswith("MS"):
            problem = f"billed as Large Supply but contract demand {inr(b.v('contract_demand_kva'))} kVA is Medium Supply"
        elif printed_piu != ("PIU" in ours):
            problem = ("billed as a power intensive unit (PIU) but the factory is set up as general industry"
                       if printed_piu else "factory is set up as PIU but the bill shows general industry")
        if problem:
            out.append((b, problem))
    if not out:
        return []
    f = ctx.new("category_mismatch", "Tariff category does not match", "billing", "flag",
                f"{len(out)} bill(s): " + out[0][1] + ".")
    f.bills_used = len(out)
    f.steps = [f"{b.label}: printed category '{b.tariff_category}': {p}" for b, p in out]
    f.fix = ("Confirm the category with PSPCL. A PIU or wrong-size category raises both fixed and energy rates; "
             "a correction is refundable for the months affected.")
    f.review("Check the factory's industry type (general or PIU) in the scan settings before raising this")
    return [f]


def bill_arithmetic(ctx: Context) -> list[Finding]:
    hits = [(b, i) for b in ctx.bills for i in b.extraction_issues
            if i.split(":")[0] in ("meter_mismatch", "meters_do_not_add_up", "tod_slots_do_not_add_up")]
    if not hits:
        return []
    f = ctx.new("bill_arithmetic", "Meter arithmetic on the bill does not add up", "billing", "flag",
                f"{len(hits)} bill(s) where readings × multiplying factor do not give the units charged. "
                "Either the bill is wrong (often the multiplying factor) or it was read wrongly.")
    f.steps = [f"{b.label}: {i}" for b, i in hits]
    f.fix = "Check the readings on the paper bill and the meter; if they hold, ask PSPCL to correct the bill."
    f.review("Meter arithmetic failures need the paper bill checked first")
    return [f]


def peak_hours(ctx: Context) -> list[Finding]:
    paid, steps, used = 0.0, [], []
    for b in ctx.bills:
        u = ctx.usages.get(b.bill_id)
        if u is None:
            continue
        printed = b.v("tod_surcharge_inr")
        amount = printed if printed is not None else (simulate(u).tod_surcharge if u.has_slots else 0.0)
        if amount > 0:
            paid += amount
            used.append(b)
            steps.append(f"{b.label}: ToD surcharge ₹{inr(amount)}"
                         + (f" on {inr(u.kvah_peak)} kVAh used 6-10 PM" if u.kvah_peak else ""))
    if not used:
        return []
    # The surcharge runs 16 June to 15 October (122 days). Scale what was paid to one season, whether the bills
    # cover part of a season or more than one. Only bills the tariff covers (in ctx.usages) are counted.
    season_days = 0
    for b in ctx.bills:
        u = ctx.usages.get(b.bill_id)
        if u is None:
            continue
        for i in range(b.days):
            d = b.period_start + timedelta(days=i)
            season_days += tariff_for(d, ctx.site.discom).peak_season.contains(d)
    if not season_days:
        return []
    full_season = 120 <= season_days <= 124
    annual = paid * 122 / season_days
    f = ctx.new("peak_hours", "Evening peak use in June to October", "usage", "flag" if full_season else "estimate",
                f"About ₹{inr(annual)} a year goes on the ₹2/kVAh surcharge for 6-10 PM use between 16 June and "
                "15 October. Moving that load to other hours saves it.")
    f.set_range(0.0, annual, annual)
    f.bills_used = len(used)
    f.steps = steps + ([] if full_season else [f"Bills cover {season_days} surcharge days against 122 in a season: "
                                                f"₹{inr(paid)} × 122 ÷ {season_days} = ₹{inr(annual)} a season"])
    f.fix = ("Schedule furnace heating, compressors and other shiftable loads outside 6-10 PM from mid-June to "
             "mid-October. The figure is the most that can be saved, if all of that load moves.")
    for b in used:
        f.uses(b, "kvah_peak", "tod_surcharge_inr", threshold=ctx.site.review_threshold)
    return [f]


def coverage(ctx: Context) -> list[Finding]:
    gaps = []
    for a, b in zip(ctx.bills, ctx.bills[1:]):
        if (b.period_start - a.period_end).days > 3:
            gaps.append(f"{a.period_end:%d %b %y} to {b.period_start:%d %b %y}")
    errors = [r.error for r in ctx.recon.values() if r.error]
    if ctx.full_year and not gaps and not errors:
        return []
    msg = [f"Bills cover {ctx.days} days" + ("" if ctx.full_year else " (fewer than 12 months, so annual figures are "
                                                                     "scaled up and seasonal checks are estimates)")]
    if gaps:
        msg.append("missing: " + "; ".join(gaps))
    f = ctx.new("coverage", "Bills missing", "billing", "info", ". ".join(msg) + ".")
    f.steps = errors
    f.fix = "Upload the missing months (PSPCL's website or app shows past bills by account number)."
    return [f]


# --------------------------------------------------------------------------- usage flags


def _monthly_kwh(bills: list[Bill]) -> dict[str, float]:
    """Bill kWh spread over calendar months by days."""
    out: dict[str, float] = defaultdict(float)
    for b in bills:
        kwh = b.kwh()
        if not kwh or b.days <= 0:
            continue
        for i in range(b.days):
            d = b.period_start + timedelta(days=i)
            out[f"{d:%Y-%m}"] += kwh / b.days
    return dict(out)


def _avg_cost_per_kwh(ctx: Context) -> Optional[float]:
    """Energy-side cost of one more kWh: energy + ToD + FPPAS + voltage per kWh, from the recalculation."""
    tot = kwh = 0.0
    for b in ctx.bills:
        rec, k = ctx.recon.get(b.bill_id), b.kwh()
        if rec and rec.charges and k:
            c = rec.charges
            tot += c.energy + c.tod_net + c.fppas + c.voltage
            kwh += k
    return tot / kwh if kwh else None


def specific_energy(ctx: Context) -> list[Finding]:
    prod = {p.month: p for p in ctx.site.production if p.tonnes > 0}
    if not prod:
        return []
    monthly = _monthly_kwh(ctx.bills)
    dg = {d.month: d.kwh_generated for d in ctx.site.dg}
    months = sorted(m for m in prod if m in monthly)
    # Keep months the bills cover fully (spreading by days leaves part-months at the edges).
    groups = ctx.groups or [ctx.bills]
    months = [m for m in months if all(_month_covered(g, m) for g in groups)]
    if len(months) < 3:
        return []
    sec = {m: (monthly[m] + dg.get(m, 0.0)) / prod[m].tonnes for m in months}
    med = statistics.median(sec.values())
    rate = _avg_cost_per_kwh(ctx) or 0.0
    out = []
    bench = SECTOR_BENCHMARKS.get(ctx.site.sector)
    if bench:
        lo, hi = bench["kwh_per_t"]
        if med > hi:
            tonnes = sum(prod[m].tonnes for m in months)
            excess_hi = (med - (lo + hi) / 2) * tonnes * rate * 12 / len(months)
            excess_lo = (med - hi) * tonnes * rate * 12 / len(months)
            f = ctx.new("sec_above_peers", "Electricity per tonne above peers", "usage", "flag",
                        f"The factory uses {med:,.0f} kWh per tonne (median month), above the {lo}-{hi} kWh/t "
                        f"range found in its sector. Reaching the top of that range is worth about "
                        f"{lakh(excess_lo)}-{lakh(excess_hi)} a year.")
            f.set_range(excess_lo, excess_hi)
            f.steps = [f"{m}: {inr(monthly[m] + dg.get(m, 0))} kWh ÷ {prod[m].tonnes:,.1f} t = {sec[m]:,.0f} kWh/t"
                       for m in months]
            f.steps.append(f"Saving range: (median − {hi}) to (median − {(lo + hi) / 2:g}) kWh/t × tonnes × "
                           f"₹{rate:.2f}/kWh (energy-side cost from the bills), scaled to 12 months")
            f.fix = ("A walk-through audit of the main motors, the mill drive and the furnace blower finds where. "
                     "Clamp-on meters on the 3-5 biggest loads for two weeks size it.")
            f.assumptions = [f"Benchmark: {bench['source']}. Product mix and section size change kWh/t; "
                             "treat as a pointer, not a saving."]
            out.append(f)
        coal_lo, coal_hi = bench["coal_kg_per_t"]
        coal = {m: prod[m].coal_kg / prod[m].tonnes for m in months if prod[m].coal_kg}
        if coal and statistics.median(coal.values()) > coal_hi:
            cm = statistics.median(coal.values())
            f = ctx.new("coal_above_peers", "Coal per tonne above peers", "usage", "flag",
                        f"The reheating furnace uses {cm:,.0f} kg coal per tonne (median month), above the "
                        f"{coal_lo}-{coal_hi} kg/t range in the sector survey.")
            f.steps = [f"{m}: {coal[m]:,.0f} kg/t" for m in coal]
            f.fix = "Check furnace insulation, air-fuel ratio and the recuperator; a flue gas analysis is a good start."
            f.assumptions = [f"Benchmark: {bench['source']}."]
            out.append(f)

    worse = [m for m in months if sec[m] > med * 1.15]
    if worse:
        best_q = sorted(sec.values())[max(0, len(sec) // 4 - 1)]
        excess_lo = sum((sec[m] - med * 1.15) * prod[m].tonnes for m in worse) * rate
        excess_hi = sum((sec[m] - med) * prod[m].tonnes for m in worse) * rate
        k = 12 / len(months)
        f = ctx.new("sec_spread", "Some months use far more power per tonne", "usage", "flag",
                    f"In {len(worse)} of {len(months)} months the factory used over 15% more electricity per tonne "
                    f"than its typical month. Running every month like a typical one is worth about "
                    f"{lakh(excess_lo * k)}-{lakh(excess_hi * k)} a year.")
        f.set_range(excess_lo * k, excess_hi * k)
        f.steps = [f"{m}: {sec[m]:,.0f} kWh/t" + (" (high)" if m in worse else "") for m in months]
        f.steps.append(f"Median {med:,.0f} kWh/t, best quarter about {best_q:,.0f} kWh/t. Excess units in high months "
                       f"× ₹{rate:.2f}/kWh, scaled to 12 months.")
        f.fix = ("Look at what was different in the high months: low output with machines left running (idle "
                 "load), a breakdown, a product change. Idle running is the most common cause.")
        f.assumptions = ["Production figures are as entered; kWh is spread across calendar months by billing days."]
        out.append(f)
    return out


def _month_covered(bills: list[Bill], month: str) -> bool:
    y, m = map(int, month.split("-"))
    first = date(y, m, 1)
    last = date(y + (m == 12), m % 12 + 1, 1)
    days = sum(1 for b in bills for i in range(b.days) if first <= b.period_start + timedelta(days=i) < last)
    return days >= (last - first).days - 1


def dg_set(ctx: Context) -> list[Finding]:
    logs = [d for d in ctx.site.dg if d.diesel_litres > 0 and d.kwh_generated > 0]
    if not logs:
        return []
    litres = sum(d.diesel_litres for d in logs)
    kwh = sum(d.kwh_generated for d in logs)
    seg = kwh / litres
    priced = [d for d in logs if d.diesel_inr]
    price = sum(d.diesel_inr for d in priced) / sum(d.diesel_litres for d in priced) if priced else None
    out = []  # DG use is seasonal (power cuts), so figures cover the logged months only, not a year
    lo_b, hi_b = DG_KWH_PER_LITRE
    steps = [f"{d.month}: {inr(d.kwh_generated)} kWh ÷ {inr(d.diesel_litres)} L = {d.kwh_generated / d.diesel_litres:.2f} kWh/L"
             for d in logs]
    if seg < 3.0 and price:
        save_lo = (litres - kwh / 3.0) * price
        save_hi = (litres - kwh / hi_b) * price
        f = ctx.new("dg_efficiency", "DG set uses too much diesel per unit", "usage", "flag",
                    f"The DG set makes {seg:.2f} kWh per litre; well-run sets make {lo_b}-{hi_b}. Reaching 3.0-"
                    f"{hi_b} would have saved {lakh(save_lo)}-{lakh(save_hi)} of diesel in the {len(logs)} "
                    f"month(s) logged.")
        f.set_range(save_lo, save_hi)
        f.steps = steps + [f"Diesel saved = (litres − kWh ÷ 3.0 to {hi_b} kWh/L) × ₹{price:.2f}/L over the logged months "
                           "(not scaled to a year: DG use follows power cuts)"]
        f.fix = ("Keep DG load above 50-60% of rating (run a smaller set at light load), service injectors and "
                 "air filters, and log fuel against units every day.")
        f.assumptions = [DG_SOURCE, "DG kWh and litres are from the log book and diesel bills as entered."]
        out.append(f)
    grid = _avg_cost_per_kwh(ctx)
    if price and grid:
        dg_cost = price / seg
        f = ctx.new("dg_cost", "Cost of DG power against grid power", "usage", "info",
                    f"DG power costs ₹{dg_cost:.2f}/kWh in diesel alone, against about ₹{grid:.2f}/kWh for grid "
                    "energy. Every hour the DG covers a load the grid could carry costs the difference.")
        f.steps = steps + [f"₹{price:.2f}/L ÷ {seg:.2f} kWh/L = ₹{dg_cost:.2f}/kWh"]
        out.append(f)
    return out


def _unexplained(ctx: Context, f: Finding, bills: list[Bill], lines: tuple[str, ...]) -> None:
    what = {FIXED_LINES: "fixed charge", ENERGY_LINES: "energy and ToD"}.get(lines, "fixed, energy and ToD")
    results = {b.bill_id: ctx.recon[b.bill_id].explains(lines) for b in bills}
    mism = [b for b in bills if results[b.bill_id] is False]
    no_lines = [b for b in bills if results[b.bill_id] is None]
    if mism:
        f.assumptions.append(f"{len(mism)} bill(s) ({', '.join(b.label for b in mism)}) do not match a recalculation "
                             f"on the {what} lines; see 'Bill lines that do not match'. "
                             + ("The other bills match, so the saving stands." if f.kind == "exact" else
                                "The saving is an estimate until that is explained."))
    if no_lines:
        f.assumptions.append(f"{len(no_lines)} bill(s) had no {what} lines read, so the tariff "
                             "could not be checked against them.")


TARIFF_CHECKS = (power_factor, contract_demand, night_tariff)
BILLING_CHECKS = (recalculation, late_payment, voltage_surcharge, estimated_readings, category, bill_arithmetic,
                  coverage)
USAGE_CHECKS = (peak_hours, specific_energy, dg_set)
ALL_CHECKS = TARIFF_CHECKS + BILLING_CHECKS + USAGE_CHECKS
