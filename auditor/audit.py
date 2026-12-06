"""The audit: what each bill should have been, what was wrong with it, and what that cost.

For every bill read from a PDF the auditor:
1. finds the property in the owner's register by account number;
2. rebuilds the bill from the published tariffs, the register (tariff, erf size, valuation, meter
   numbers, sale date) and the owner's own meter readings;
3. runs a set of specific checks, each of which explains a kind of error in plain language;
4. values the overcharge: billed total minus what a correct bill would have been, including VAT.

It also raises advisories that are not municipal errors but still cost money: a water leak on the
owner's side, a cheaper tariff the account qualifies for, and estimated readings that will lead to a
catch-up bill.
"""
from __future__ import annotations

from collections import defaultdict
from dataclasses import asdict, dataclass, field

from . import tariffs as T
from .extract import Extracted
from .portfolio import MONTHS, Property

TOL = 0.05  # rand


@dataclass
class Finding:
    error_type: str
    title: str
    detail: str
    impact: float          # rand, including VAT, for this finding alone


@dataclass
class BillAudit:
    bill_id: str
    property_id: str | None
    municipality: str | None
    month: str | None
    billed_total: float | None
    expected_total: float | None
    overcharge: float
    findings: list[Finding] = field(default_factory=list)
    status: str = "ok"     # ok | overcharged | needs_review | unknown_account

    def to_dict(self) -> dict:
        d = asdict(self)
        d["error_types"] = sorted({f.error_type for f in self.findings})
        return d


def _elec_lines(lines):
    return [ln for ln in lines if ln["service"] == "electricity"]


def _energy_rates(lines):
    return [ln["rate"] for ln in lines if ln["code"].startswith("ELEC_ENERGY")]


def _cost(lines, vatable_only_vat=True) -> float:
    """Amount including VAT of a group of extracted or tariff lines."""
    total = 0.0
    for ln in lines:
        amt = ln["amount"] if isinstance(ln, dict) else ln.amount
        vatable = ln["vatable"] if isinstance(ln, dict) else ln.vatable
        total += amt * (1 + T.vat_rate() * vatable)
    return total


def audit_bill(ex: Extracted, register: dict[str, Property], history: dict[str, list[dict]]) -> BillAudit:
    """``history`` holds the electricity readings of the bills already audited for each account."""
    bid = ex.source.removesuffix(".pdf")
    if ex.needs_review:
        return BillAudit(bid, None, ex.municipality, None, ex.total, None, 0.0, status="needs_review")
    acct = ex.header["account_no"]
    p = register.get(acct)
    if p is None:
        return BillAudit(bid, None, ex.municipality, None, ex.total, None, 0.0, status="unknown_account")
    month = ex.header["period_from"][:7]
    mo = int(month[5:])
    m = MONTHS.index(month)
    out = BillAudit(bid, p.property_id, p.municipality, month, ex.total, None, 0.0)
    f = out.findings
    lines = ex.lines
    elec = ex.readings.get("electricity", {})
    vat_rate = T.vat_rate()

    # 1. billed after the sale ---------------------------------------------------------------
    if p.sold_on and ex.header["period_from"] > p.sold_on:
        f.append(Finding("post_sale_billing", "Billed after the property was sold",
                         f"The property transferred on {p.sold_on}; this account covers {ex.header['period_from']} to "
                         f"{ex.header['period_to']}. The account should have been closed and a final reading taken.", ex.total))
        out.expected_total, out.overcharge, out.status = 0.0, ex.total, "overcharged"
        return out

    # 2. electricity consumption ---------------------------------------------------------------
    actual_kwh = p.kwh[m]
    billed_kwh = elec.get("usage", actual_kwh)
    fair_kwh, months_covered = actual_kwh, 1
    prior = history[acct]
    if elec.get("meter") and elec["meter"] != p.elec_meter:
        f.append(Finding("meter_mismatch", "Billed on another meter",
                         f"The bill uses meter {elec['meter']} ({billed_kwh:,.0f} kWh); the meter at this property is "
                         f"{p.elec_meter}, which recorded {actual_kwh:,.0f} kWh.", 0.0))
    elif elec.get("reading_type") == "E":
        if billed_kwh > actual_kwh * 1.15:
            f.append(Finding("estimated_overbilling", "Estimated reading far above real use",
                             f"Estimated {billed_kwh:,.0f} kWh against {actual_kwh:,.0f} kWh on the property's own meter "
                             f"({billed_kwh / actual_kwh - 1:+.0%}).", 0.0))
        else:
            fair_kwh = billed_kwh          # a low estimate is settled by a later actual reading
    else:
        estimated_before = 0
        for h in reversed(prior):
            if h["reading_type"] != "E":
                break
            estimated_before += 1
        if estimated_before:
            months_covered = estimated_before + 1
            fair_kwh = billed_kwh          # the backlog is real use; the question is how it is charged
            catch_up_fair = T.electricity(p.municipality, p.elec_tariff, billed_kwh, mo, months_covered)
            billed_energy = sum(ln["amount"] for ln in lines if ln["code"].startswith("ELEC_ENERGY"))
            fair_energy = sum(ln.amount for ln in catch_up_fair if ln.code.startswith("ELEC_ENERGY"))
            if billed_energy > fair_energy + TOL and p.municipality == "JHB":
                f.append(Finding("catch_up_block_error", "Catch-up charged in one month's tariff blocks",
                                 f"After {estimated_before} estimated month(s), {billed_kwh:,.0f} kWh were billed as if used in "
                                 f"one month, pushing them into the top blocks. Spread over {months_covered} months the energy "
                                 f"costs R{fair_energy:,.2f}, not R{billed_energy:,.2f}.",
                                 T.r2((billed_energy - fair_energy) * (1 + vat_rate))))
    history[acct].append({"month": month, "reading_type": elec.get("reading_type", "A"), "kwh": billed_kwh})

    # 3. rates applied to what was billed -------------------------------------------------------
    rates_used = _energy_rates(lines)
    tcat = T.catalogue()["municipalities"][p.municipality]["electricity"]
    right = tcat[p.elec_tariff]
    season = "winter" if mo in right["seasons"]["winter_months"] else "summer"
    other = "summer" if season == "winter" else "winter"
    expected_rates = right["energy_r_kwh"][season][: len(rates_used)]
    surcharge = 1 + right["tariff_surcharge_pct"] / 100
    energy_lines = [ln for ln in lines if ln["code"].startswith("ELEC_ENERGY")]
    rate_impact = T.r2(sum(ln["amount"] - (ln["quantity"] or 0) * r for ln, r in zip(energy_lines, expected_rates))
                       * surcharge * (1 + vat_rate))
    if rates_used and any(abs(a - b) > 1e-4 for a, b in zip(rates_used, expected_rates)):
        if rates_used == right["energy_r_kwh"][other][: len(rates_used)]:
            f.append(Finding("wrong_season", f"{other.title()} rates charged in a {season} month",
                             f"Energy was charged at {other} rates ({', '.join(f'R{r}' for r in rates_used)}/kWh) for "
                             f"{month}; {season} rates apply ({', '.join(f'R{r}' for r in expected_rates)}/kWh).", rate_impact))
        else:
            match = next((name for name, t in tcat.items() if name != p.elec_tariff and
                          t["energy_r_kwh"]["summer"][: len(rates_used)] == rates_used), None)
            f.append(Finding("wrong_tariff", "Charged on the wrong electricity tariff",
                             f"Energy was charged at R{rates_used[0]}/kWh{f' ({match})' if match else ''}; the account is "
                             f"registered on {p.elec_tariff} at R{expected_rates[0]}/kWh.", rate_impact))

    # 4. sanitation, rates, VAT, duplicates, arithmetic -----------------------------------------
    for ln in lines:
        if ln["code"] == "SAN_ERF":
            exp = T.sanitation("JHB", 0, p.erf_m2)[0].amount
            if abs(ln["amount"] - exp) > TOL:
                f.append(Finding("sanitation_band", "Sanitation charged for the wrong erf size",
                                 f"Charged R{ln['amount']:,.2f}; an erf of {p.erf_m2:,} m2 is in band "
                                 f"{T.sanitation_band(p.erf_m2) + 1} at R{exp:,.2f} a month.",
                                 T.r2((ln["amount"] - exp) * (1 + vat_rate))))
        if ln["code"] == "RATES":
            exp = T.property_rates(p.municipality, p.valuation)[0].amount
            if abs(ln["amount"] - exp) > TOL:
                rir = T.catalogue()["municipalities"][p.municipality]["property_rates"]["BUSINESS"]["rate_in_rand"]
                implied = round(ln["amount"] * 12 / rir, -4)
                f.append(Finding("valuation_error", "Property rates on the wrong valuation",
                                 f"Rates of R{ln['amount']:,.2f} a month imply a valuation of about R{implied:,.0f}; the "
                                 f"valuation roll value is R{p.valuation:,}.", T.r2(ln["amount"] - exp)))
    rates_amount = sum(ln["amount"] for ln in lines if ln["code"] == "RATES")
    vat_expected = T.r2(sum(ln["amount"] for ln in lines if ln["code"] != "RATES") * vat_rate)
    if ex.vat is not None and rates_amount and abs(ex.vat - vat_expected - rates_amount * vat_rate) < 0.05:
        f.append(Finding("vat_on_rates", "VAT charged on property rates",
                         f"VAT of R{ex.vat:,.2f} includes 15% of the R{rates_amount:,.2f} rates; municipal property rates "
                         f"carry no VAT.", T.r2(rates_amount * vat_rate)))
    seen = defaultdict(int)
    for ln in lines:
        seen[(ln["code"], ln["amount"])] += 1
    for (code, amt), n in seen.items():
        if n > 1 and code in ("ELEC_SERVICE", "ELEC_CAPACITY", "WATER_DEMAND_LEVY", "WATER_BASIC", "SAN_ERF", "RATES"):
            name = {"ELEC_SERVICE": "Electricity service charge", "ELEC_CAPACITY": "Electricity capacity charge",
                    "WATER_DEMAND_LEVY": "Water demand management levy", "WATER_BASIC": "Water basic charge",
                    "SAN_ERF": "Sanitation charge", "RATES": "Property rates"}[code]
            f.append(Finding("duplicate_charge", "The same charge billed twice",
                             f"{name} of R{amt:,.2f} appears {n} times on one bill.",
                             T.r2(amt * (n - 1) * (1 + vat_rate))))
    if ex.subtotal is not None and ex.vat is not None and ex.total is not None:
        gap = T.r2(ex.total - ex.subtotal - ex.vat)
        if abs(gap) > TOL:
            f.append(Finding("arithmetic", "Total does not add up",
                             f"Subtotal R{ex.subtotal:,.2f} + VAT R{ex.vat:,.2f} = R{ex.subtotal + ex.vat:,.2f}, but the "
                             f"bill asks for R{ex.total:,.2f}.", gap))

    # 5. what a correct bill would have been -----------------------------------------------------
    water_kl = p.kl[m]
    fair = (T.electricity(p.municipality, p.elec_tariff, fair_kwh, mo, months_covered)
            + T.water(p.municipality, water_kl, p.water_meter_mm)
            + T.sanitation(p.municipality, water_kl, p.erf_m2)
            + T.property_rates(p.municipality, p.valuation))
    out.expected_total = T.total(fair)
    out.overcharge = max(T.r2(ex.total - out.expected_total), 0.0)
    # value consumption and rate findings as what is left after the line-specific ones
    pending = [x for x in f if x.impact == 0.0]
    if pending:
        rest = T.r2(out.overcharge - sum(x.impact for x in f if x.impact))
        for x in pending:
            x.impact = T.r2(rest / len(pending))
    if out.overcharge > 1.0 and f:
        out.status = "overcharged"
    elif out.overcharge > 1.0:
        f.append(Finding("unexplained", "Bill is higher than expected",
                         "The bill exceeds a recalculation from the tariffs and the owner's readings, without a specific cause found.",
                         out.overcharge))
        out.status = "overcharged"
    return out


def advisories(props: list[Property], audits: list[BillAudit]) -> list[dict]:
    """Money the business can save that is not a municipal error."""
    out = []
    for p in props:
        # leaks show up on the owner's own water readings
        for i, kl in enumerate(p.kl):
            others = sorted(p.kl[:i] + p.kl[i + 1:])
            median = others[len(others) // 2]
            if kl > 2.5 * median:
                extra = kl - median
                cat = T.catalogue()["municipalities"][p.municipality]
                per_kl = cat["water"]["COMMERCIAL"]["rate_r_kl"]
                if "COMMERCIAL" in cat["sanitation"]:      # Cape Town also charges sanitation per kl
                    per_kl += cat["sanitation"]["COMMERCIAL"]["rate_r_kl"] * cat["sanitation"]["COMMERCIAL"]["share_of_water"]
                cost = extra * per_kl
                out.append({"property_id": p.property_id, "kind": "possible_leak", "month": MONTHS[i],
                            "detail": f"Water use of {kl:,.1f} kl is {kl / median:.1f}x the usual {median:,.1f} kl. Check for a leak on the property's side of the meter.",
                            "value": T.r2(cost * (1 + T.vat_rate()))})
        # Cape Town small power users: is SPU1 cheaper than SPU2 at this level of use?
        if p.municipality == "CPT" and p.elec_tariff == "SPU2":
            cur = sum(T.total(T.electricity("CPT", "SPU2", k, 9)) for k in p.kwh)
            alt = sum(T.total(T.electricity("CPT", "SPU1", k, 9)) for k in p.kwh)
            if alt < cur - 1:
                out.append({"property_id": p.property_id, "kind": "cheaper_tariff", "month": MONTHS[-1],
                            "detail": f"At {sum(p.kwh) / len(p.kwh):,.0f} kWh a month, Small Power User 1 would have cost R{alt:,.2f} "
                                      f"instead of R{cur:,.2f} over {len(p.kwh)} months.",
                            "value": T.r2(cur - alt)})
    return out
