"""A fictional property portfolio and its own meter readings.

Mokoena Property Group (fictional) manages offices, shops, restaurants and warehouses in
Johannesburg and Cape Town. Like many property managers it reads its own meters (smart meters
on the bigger sites, a caretaker's monthly reading on the rest), keeps a register of every
property, and receives one municipal account per property each month.

Everything here is generated deterministically, so every run produces the same portfolio.
"""
from __future__ import annotations

import random
from dataclasses import asdict, dataclass, field

MONTHS = ["2026-07", "2026-08", "2026-09", "2026-10", "2026-11"]  # billing months of FY2026/27 so far

PROFILES = {  # typical monthly use: (kWh low, kWh high, kl low, kl high)
    "office": (2500, 9000, 25, 90),
    "retail": (1800, 6500, 15, 60),
    "restaurant": (3500, 11000, 60, 220),
    "warehouse": (1200, 5000, 10, 40),
    "medical suites": (2200, 7000, 30, 110),
}
SUBURBS = {
    "JHB": ["Rosebank", "Sandton", "Braamfontein", "Midrand", "Randburg", "Fourways", "Marshalltown", "Bryanston",
            "Parktown", "Melville", "Germiston Road", "Booysens"],
    "CPT": ["Claremont", "Bellville", "Woodstock", "Century City", "Observatory", "Durbanville", "Paarden Eiland",
            "Green Point", "Tokai", "Epping"],
}


@dataclass
class Property:
    property_id: str
    name: str
    municipality: str
    suburb: str
    use: str
    erf_m2: int
    valuation: int
    account_no: str
    elec_meter: str
    water_meter: str
    elec_tariff: str
    water_meter_mm: int | None
    smart_meter: bool
    sold_on: str | None = None          # transfer date if the property was sold
    kwh: list[float] = field(default_factory=list)   # actual monthly use, from the owner's own readings
    kl: list[float] = field(default_factory=list)

    def public(self) -> dict:
        d = asdict(self)
        d.pop("kwh"), d.pop("kl")
        return d


def build(seed: int = 2026, n_jhb: int = 20, n_cpt: int = 14) -> list[Property]:
    rng = random.Random(seed)
    props: list[Property] = []
    for muni, n in (("JHB", n_jhb), ("CPT", n_cpt)):
        for i in range(n):
            use = rng.choice(list(PROFILES))
            k_lo, k_hi, w_lo, w_hi = PROFILES[use]
            base_kwh = rng.uniform(k_lo, k_hi)
            base_kl = rng.uniform(w_lo, w_hi)
            erf = int(rng.choice([rng.uniform(180, 300), rng.uniform(320, 990), rng.uniform(1050, 1990), rng.uniform(2100, 6000)]))
            valuation = int(round(min(rng.uniform(2_500, 9_000) * erf, rng.uniform(25e6, 45e6)), -4))
            suburb = rng.choice(SUBURBS[muni])
            if muni == "JHB":
                tariff, mm = "BUSINESS_LE100KVA", None
                acct = f"{rng.randint(5000, 5999)}{rng.randint(10**7, 10**8 - 1)}"
            else:
                tariff = "SPU1" if base_kwh > 3000 or rng.random() < 0.5 else "SPU2"
                mm = rng.choice([20, 25, 40, 50])
                acct = f"{rng.randint(10**9, 10**10 - 1)}"
            p = Property(
                property_id=f"{muni}-{i + 1:02d}", name=f"{suburb} {use.title()} {rng.choice(['A', 'B', 'C', 'Park', 'Centre', 'House', 'Court'])}",
                municipality=muni, suburb=suburb, use=use, erf_m2=erf, valuation=valuation, account_no=acct,
                elec_meter=f"{'CP' if muni == 'JHB' else 'CT'}{rng.randint(10**7, 10**8 - 1)}",
                water_meter=f"W{rng.randint(10**6, 10**7 - 1)}", elec_tariff=tariff, water_meter_mm=mm,
                smart_meter=rng.random() < 0.6)
            for m, month in enumerate(MONTHS):
                mo = int(month[5:])
                season = 1.12 if mo in (6, 7, 8) else 1.0     # heating in winter
                p.kwh.append(round(base_kwh * season * rng.uniform(0.9, 1.1)))
                p.kl.append(round(base_kl * rng.uniform(0.85, 1.15), 1))
            props.append(p)
    # two properties were sold during the year; the municipality keeps billing the old owner
    for p, date in ((props[3], "2026-08-31"), (props[n_jhb + 2], "2026-09-30")):
        p.sold_on = date
    # one site has a water leak in October on the owner's side of the meter (a real cost, not a billing error)
    leak = props[7]
    leak.kl[3] = round(leak.kl[3] * 4.2, 1)
    return props
