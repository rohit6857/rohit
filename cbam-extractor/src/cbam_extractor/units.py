"""Unit normalisation for Indian commercial documents.

Canonical units follow what the calculation engine needs: tonnes for solids
and LPG, kilolitres for liquid fuels sold by volume, standard cubic metres for
gas, MWh for electricity.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Optional


@dataclass(frozen=True)
class Converted:
    value: float
    unit: str
    factor: float
    original_unit: str


# alias -> (canonical unit, factor to canonical)
_ALIASES: dict[str, tuple[str, float]] = {}


def _add(canonical: str, factor: float, *aliases: str) -> None:
    for a in aliases:
        _ALIASES[_key(a)] = (canonical, factor)


def _key(unit: str) -> str:
    return re.sub(r"[\s.\-_/()]", "", unit.lower())


# mass
_add("t", 1.0, "t", "mt", "m.t.", "ton", "tons", "tonne", "tonnes", "metric ton", "metric tonne", "mts", "tn", "टन", "ਟਨ")
_add("t", 0.001, "kg", "kgs", "kilogram", "kilograms", "किलो", "ਕਿਲੋ")
_add("t", 0.1, "qtl", "quintal", "quintals", "क्विंटल")
# volume of liquid fuel
_add("kL", 1.0, "kl", "kilolitre", "kiloliter", "kls", "m3 liquid")
_add("kL", 0.001, "l", "ltr", "ltrs", "litre", "litres", "liter", "liters", "लीटर")
# gas
_add("Sm3", 1.0, "scm", "sm3", "nm3", "m3", "cum", "standard cubic metre", "standard cubic meter")
_add("MMBtu", 1.0, "mmbtu")
# electricity
_add("MWh", 0.001, "kwh", "unit", "units", "kwhr")
_add("MWh", 1.0, "mwh")
_add("MVAh", 0.001, "kvah")
_add("MVAh", 1.0, "mvah")


def normalise(value: float, unit: Optional[str], default: Optional[str] = None) -> Optional[Converted]:
    """Convert ``value`` printed in ``unit`` to its canonical unit, or None if the unit is unknown."""
    raw = unit if unit else default
    if raw is None:
        return None
    hit = _ALIASES.get(_key(raw))
    if hit is None:
        return None
    canonical, factor = hit
    return Converted(value=value * factor, unit=canonical, factor=factor, original_unit=raw)


def is_known(unit: Optional[str]) -> bool:
    return unit is not None and _key(unit) in _ALIASES
