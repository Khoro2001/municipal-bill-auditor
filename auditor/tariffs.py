"""The published 2026/27 municipal tariffs, and what a correct bill line should cost.

Every rate comes from seeds/tariffs_2026_27.json, which records the official source of each
figure. The functions here are the "second opinion": given what was really used, they return
what the municipality should have charged.
"""
from __future__ import annotations

import json
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

SEED = Path(__file__).resolve().parent.parent / "seeds" / "tariffs_2026_27.json"


@lru_cache(maxsize=1)
def catalogue() -> dict:
    return json.loads(SEED.read_text())


def vat_rate() -> float:
    return catalogue()["vat_rate"]


def r2(x: float) -> float:
    """Round to cents the way a bill does (half away from zero)."""
    return float(f"{x + (1e-9 if x >= 0 else -1e-9):.2f}")


@dataclass(frozen=True)
class Line:
    service: str        # electricity | water | sanitation | rates
    code: str           # e.g. ELEC_ENERGY, ELEC_SERVICE
    description: str
    quantity: float | None
    unit: str | None
    rate: float | None
    amount: float       # excluding VAT
    vatable: bool


def electricity(muni: str, tariff: str, kwh: float, month: int, months_covered: int = 1) -> list[Line]:
    """Energy by inclining block, fixed charges and surcharges.

    When a bill's consumption covers more than one month (for example a catch-up after estimated
    readings), the block sizes are multiplied by the number of months, so the customer is not pushed
    into the expensive top blocks just because several months of use arrive on one bill. Fixed
    charges stay at one month: the estimated months were already billed their fixed charges.
    """
    t = catalogue()["municipalities"][muni]["electricity"][tariff]
    season = "winter" if month in t["seasons"]["winter_months"] else "summer"
    rates = t["energy_r_kwh"][season]
    lines: list[Line] = []
    remaining, lower = kwh, 0.0
    for i, (upper, rate) in enumerate(zip(t["blocks_kwh"], rates)):
        top = None if upper is None else upper * months_covered
        size = remaining if top is None else max(min(remaining, top - lower), 0.0)
        if size > 0:
            label = f"Energy block {i + 1} ({season})" if len(rates) > 1 else f"Energy ({season})"
            lines.append(Line("electricity", f"ELEC_ENERGY_B{i + 1}", label, round(size, 3), "kWh", rate,
                              r2(size * rate), t["vat_on"]))
        remaining -= size
        if top is not None:
            lower = top
        if remaining <= 1e-9:
            break
    energy = sum(ln.amount for ln in lines)
    if t["network_surcharge_c_kwh"]:
        lines.append(Line("electricity", "ELEC_NETWORK_SURCHARGE", "Network surcharge", kwh, "kWh",
                          t["network_surcharge_c_kwh"] / 100, r2(kwh * t["network_surcharge_c_kwh"] / 100), True))
    fixed = t["service_charge_r_month"] + t["capacity_charge_r_month"]
    lines.append(Line("electricity", "ELEC_SERVICE", "Service charge", 1, "month",
                      t["service_charge_r_month"], r2(t["service_charge_r_month"]), True))
    if t["capacity_charge_r_month"]:
        lines.append(Line("electricity", "ELEC_CAPACITY", "Capacity charge", 1, "month",
                          t["capacity_charge_r_month"], r2(t["capacity_charge_r_month"]), True))
    if t["tariff_surcharge_pct"]:
        base = energy + fixed
        lines.append(Line("electricity", "ELEC_TARIFF_SURCHARGE", f"Surcharge {t['tariff_surcharge_pct']:g}%", None, None,
                          t["tariff_surcharge_pct"] / 100, r2(base * t["tariff_surcharge_pct"] / 100), True))
    return lines


def water(muni: str, kl: float, meter_mm: int | None = None, months_covered: int = 1) -> list[Line]:
    t = catalogue()["municipalities"][muni]["water"]["COMMERCIAL"]
    lines = [Line("water", "WATER_CONSUMPTION", "Water consumption", round(kl, 3), "kl", t["rate_r_kl"],
                  r2(kl * t["rate_r_kl"]), t["vat_on"])]
    if "demand_management_levy_r_month" in t:
        lv = t["demand_management_levy_r_month"]
        lines.append(Line("water", "WATER_DEMAND_LEVY", "Water demand management levy", months_covered, "month", lv,
                          r2(lv * months_covered), True))
    if "basic_charge_by_meter_mm" in t and meter_mm is not None:
        bc = t["basic_charge_by_meter_mm"][str(meter_mm)]
        lines.append(Line("water", "WATER_BASIC", f"Basic charge ({meter_mm} mm meter)", months_covered, "month", bc,
                          r2(bc * months_covered), True))
    return lines


def sanitation_band(erf_m2: float) -> int:
    bands = catalogue()["municipalities"]["JHB"]["sanitation"]["OTHER_CLASSES"]["erf_bands_m2"]
    for i, upper in enumerate(bands):
        if upper is None or erf_m2 <= upper:
            return i
    return len(bands) - 1


def sanitation(muni: str, water_kl: float, erf_m2: float, months_covered: int = 1) -> list[Line]:
    if muni == "JHB":
        t = catalogue()["municipalities"]["JHB"]["sanitation"]["OTHER_CLASSES"]
        i = sanitation_band(erf_m2)
        charge = t["charge_r_month"][i]
        return [Line("sanitation", "SAN_ERF", f"Sanitation (erf {erf_m2:.0f} m2, band {i + 1})", months_covered, "month",
                     charge, r2(charge * months_covered), True)]
    t = catalogue()["municipalities"][muni]["sanitation"]["COMMERCIAL"]
    kl = water_kl * t["share_of_water"]
    return [Line("sanitation", "SAN_CONSUMPTION", f"Sanitation ({t['share_of_water']:.0%} of water)", round(kl, 3), "kl",
                 t["rate_r_kl"], r2(kl * t["rate_r_kl"]), True)]


def property_rates(muni: str, valuation: float) -> list[Line]:
    t = catalogue()["municipalities"][muni]["property_rates"]["BUSINESS"]
    monthly = valuation * t["rate_in_rand"] / 12
    return [Line("rates", "RATES", f"Property rates (valuation R{valuation:.0f} x {t['rate_in_rand']} / 12)", valuation, "R",
                 t["rate_in_rand"] / 12, r2(monthly), False)]


def vat(lines: list[Line]) -> float:
    return r2(sum(ln.amount for ln in lines if ln.vatable) * vat_rate())


def total(lines: list[Line]) -> float:
    return r2(sum(ln.amount for ln in lines) + vat(lines))
