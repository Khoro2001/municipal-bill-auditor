"""Municipal bills as the two cities would issue them, with real-world billing errors planted.

Each bill is built from the published tariffs. A share of them then carry the errors that
property managers, courts and the press keep reporting: months of estimated readings, catch-up
bills pushed into the top tariff blocks, the wrong season or tariff, the wrong property value or
erf size, VAT on rates, duplicated charges, someone else's meter, totals that don't add up, and
accounts that keep billing after a property was sold.

Every planted error is recorded as ground truth, so the auditor's detection can be measured.
"""
from __future__ import annotations

import random
from dataclasses import asdict, dataclass, field
from datetime import date, timedelta

from . import tariffs as T
from .portfolio import MONTHS, Property

ERROR_TYPES = {
    "estimated_overbilling": "Estimated readings far above real use",
    "catch_up_block_error": "Catch-up bill charged in a single month's tariff blocks",
    "wrong_season": "Winter rates charged in a summer month",
    "wrong_tariff": "Billed on a more expensive tariff than the account is registered for",
    "sanitation_band": "Sanitation charged for a larger erf than the property has",
    "valuation_error": "Property rates on the wrong municipal valuation",
    "vat_on_rates": "VAT charged on property rates",
    "duplicate_charge": "The same charge billed twice",
    "meter_mismatch": "Billed on another meter's consumption",
    "arithmetic": "Total does not add up to the charges",
    "post_sale_billing": "Billed after the property was sold",
}


@dataclass
class Reading:
    meter: str
    previous: float
    current: float
    usage: float
    reading_type: str      # A = actual, E = estimated
    months_covered: int = 1


@dataclass
class Bill:
    bill_id: str
    property_id: str
    municipality: str
    account_no: str
    month: str
    period_from: str
    period_to: str
    bill_date: str
    due_date: str
    address: str
    electricity: Reading
    water: Reading
    lines: list[dict]
    vat: float
    total: float
    truth: list[dict] = field(default_factory=list)

    def to_dict(self) -> dict:
        return asdict(self)


def _period(month: str) -> tuple[date, date]:
    y, m = int(month[:4]), int(month[5:])
    start = date(y, m, 1)
    end = (date(y + (m == 12), m % 12 + 1, 1) - timedelta(days=1))
    return start, end


def _lines_to_dicts(lines: list[T.Line]) -> list[dict]:
    return [asdict(ln) for ln in lines]


def correct_lines(p: Property, month: str, kwh: float, kl: float, months_covered: int = 1,
                  water_months: int = 1) -> list[T.Line]:
    mo = int(month[5:])
    return (T.electricity(p.municipality, p.elec_tariff, kwh, mo, months_covered)
            + T.water(p.municipality, kl, p.water_meter_mm, water_months)
            + T.sanitation(p.municipality, kl, p.erf_m2, water_months)
            + T.property_rates(p.municipality, p.valuation))


def plan_errors(props: list[Property], seed: int = 7) -> dict[str, list[str]]:
    """Which recurring problems each account suffers from (chosen once per property)."""
    rng = random.Random(seed)
    plan: dict[str, list[str]] = {}
    for p in props:
        issues = []
        if p.sold_on:
            issues.append("post_sale_billing")
        r = rng.random()
        if r < 0.12:
            issues.append("estimated_overbilling")
        elif r < 0.24 and p.municipality == "JHB":
            issues.append("catch_up_block_error")
        if p.municipality == "JHB" and rng.random() < 0.08:
            issues.append("wrong_season")
        if p.municipality == "JHB" and rng.random() < 0.15 and T.sanitation_band(p.erf_m2) < 2:
            issues.append("sanitation_band")
        if p.municipality == "CPT" and p.elec_tariff == "SPU1" and rng.random() < 0.2:
            issues.append("wrong_tariff")
        if rng.random() < 0.05:
            issues.append("valuation_error")
        if rng.random() < 0.04:
            issues.append("vat_on_rates")
        plan[p.property_id] = issues
    return plan


def generate(props: list[Property], seed: int = 7) -> list[Bill]:
    rng = random.Random(seed + 1)
    plan = plan_errors(props, seed)
    bills: list[Bill] = []
    for p in props:
        issues = plan[p.property_id]
        elec_read = round(rng.uniform(20_000, 900_000))      # meter readings at the start of July
        water_read = round(rng.uniform(1_000, 60_000), 1)
        billed_elec = elec_read                               # last reading the municipality billed to
        last_actual_month = -1
        once = {k: rng.randrange(len(MONTHS)) for k in ("duplicate_charge", "meter_mismatch", "arithmetic")}
        one_offs = [k for k in once if rng.random() < 0.10]
        for m, month in enumerate(MONTHS):
            mo = int(month[5:])
            start, end = _period(month)
            actual_kwh, actual_kl = p.kwh[m], p.kl[m]
            true_elec = elec_read + sum(p.kwh[: m + 1])
            water_prev = water_read + sum(p.kl[:m])
            water_curr = water_prev + actual_kl

            # ---- electricity reading as the municipality records it --------------------------
            months_covered, etype = 1, "A"
            if "estimated_overbilling" in issues and m >= 1:
                kwh_billed = round(sum(p.kwh[:m]) / m * rng.uniform(1.45, 1.9))   # estimate well above real use
                etype = "E"
            elif "catch_up_block_error" in issues and m in (1, 2):
                kwh_billed = round(sum(p.kwh[:m]) / m * rng.uniform(0.45, 0.6))   # estimates too low...
                etype = "E"
            elif "catch_up_block_error" in issues and m == 3:
                kwh_billed = true_elec - billed_elec                               # ...then the catch-up arrives
                months_covered = m - last_actual_month
            else:
                kwh_billed = true_elec - billed_elec
            if etype == "A":
                last_actual_month = m
            prev_reading = billed_elec
            billed_elec = billed_elec + kwh_billed
            elec_meter = p.elec_meter
            if "meter_mismatch" in one_offs and once["meter_mismatch"] == m and etype == "A":
                elec_meter = p.elec_meter[:2] + str(int(p.elec_meter[2:]) + rng.randint(11, 999))
                foreign = round(actual_kwh * rng.uniform(1.8, 2.6))
                prev_reading, kwh_billed = round(rng.uniform(10_000, 500_000)), foreign
                billed_elec = true_elec                                            # own meter untouched
            elec = Reading(elec_meter, prev_reading, prev_reading + kwh_billed, kwh_billed, etype, months_covered)
            water = Reading(p.water_meter, round(water_prev, 1), round(water_curr, 1), actual_kl, "A")

            # ---- charges --------------------------------------------------------------------
            billed_tariff = p.elec_tariff
            if "wrong_tariff" in issues:
                billed_tariff = "SPU2"
            bill_month = mo
            if "wrong_season" in issues and mo not in (6, 7, 8):
                bill_month = 7
            # the error: a catch-up is charged as if it were one month of use
            mc_charged = 1 if "catch_up_block_error" in issues and m == 3 else months_covered
            lines = T.electricity(p.municipality, billed_tariff, kwh_billed, bill_month, mc_charged)
            lines += T.water(p.municipality, actual_kl, p.water_meter_mm)
            erf = p.erf_m2
            if "sanitation_band" in issues:
                erf = {0: 1500, 1: 2500}[T.sanitation_band(p.erf_m2)]
            lines += T.sanitation(p.municipality, actual_kl, erf)
            valuation = p.valuation
            if "valuation_error" in issues:
                valuation = int(round(p.valuation * 1.38, -4))
            lines += T.property_rates(p.municipality, valuation)
            if "duplicate_charge" in one_offs and once["duplicate_charge"] == m:
                dup = next(ln for ln in lines if ln.code == "ELEC_SERVICE")
                lines.append(dup)
            line_dicts = _lines_to_dicts(lines)
            if "vat_on_rates" in issues:
                for d in line_dicts:
                    if d["code"] == "RATES":
                        d["vatable"] = True
            vat = T.r2(sum(d["amount"] for d in line_dicts if d["vatable"]) * T.vat_rate())
            total = T.r2(sum(d["amount"] for d in line_dicts) + vat)
            if "arithmetic" in one_offs and once["arithmetic"] == m:
                total = T.r2(total + rng.choice([850.00, 1250.00, 2400.00]))

            # ---- ground truth: what the bill should have been ------------------------------
            present = []
            if p.sold_on and month > p.sold_on[:7]:
                present.append("post_sale_billing")
            if "estimated_overbilling" in issues and etype == "E":
                present.append("estimated_overbilling")
            if "catch_up_block_error" in issues and m == 3:
                present.append("catch_up_block_error")
            if "wrong_season" in issues and mo not in (6, 7, 8):
                present.append("wrong_season")
            present += [k for k in ("wrong_tariff", "sanitation_band", "valuation_error", "vat_on_rates") if k in issues]
            present += [k for k in one_offs if once[k] == m and (k != "meter_mismatch" or elec_meter != p.elec_meter)]
            if "post_sale_billing" in present:
                present = ["post_sale_billing"]      # the whole bill belongs to the new owner; nothing else matters
                excess = total                       # none of it is owed by the former owner
            else:
                if months_covered > 1:               # a fair catch-up spreads the backlog over its months
                    fair_elec = T.electricity(p.municipality, p.elec_tariff, kwh_billed, mo, months_covered)
                elif etype == "E" and "estimated_overbilling" not in present:
                    fair_elec = T.electricity(p.municipality, p.elec_tariff, kwh_billed, mo)  # low estimate, settled later
                else:
                    fair_elec = T.electricity(p.municipality, p.elec_tariff, actual_kwh, mo)
                fair = (fair_elec + T.water(p.municipality, actual_kl, p.water_meter_mm)
                        + T.sanitation(p.municipality, actual_kl, p.erf_m2) + T.property_rates(p.municipality, p.valuation))
                excess = T.r2(total - T.total(fair))
            truth = [{"error_type": e, "bill_excess": excess} for e in present]
            bills.append(Bill(
                bill_id=f"{p.property_id}-{month}", property_id=p.property_id, municipality=p.municipality,
                account_no=p.account_no, month=month, period_from=start.isoformat(), period_to=end.isoformat(),
                bill_date=(end + timedelta(days=5)).isoformat(), due_date=(end + timedelta(days=20)).isoformat(),
                address=f"{p.name}, {p.suburb}", electricity=elec, water=water, lines=line_dicts,
                vat=vat, total=total, truth=truth))
    return bills
