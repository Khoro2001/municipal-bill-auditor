import pytest

from auditor import tariffs as T


def amounts(lines, code_prefix):
    return [ln.amount for ln in lines if ln.code.startswith(code_prefix)]


def test_johannesburg_business_blocks_and_surcharges():
    lines = T.electricity("JHB", "BUSINESS_LE100KVA", 800, month=10)  # summer
    assert amounts(lines, "ELEC_ENERGY") == [T.r2(500 * 3.8052), T.r2(300 * 4.1767)]
    energy = 500 * 3.8052 + 300 * 4.1767
    surcharge = next(ln for ln in lines if ln.code == "ELEC_TARIFF_SURCHARGE")
    assert surcharge.amount == pytest.approx(T.r2((energy + 890.45 + 853.72) * 0.02), abs=0.02)
    assert amounts(lines, "ELEC_NETWORK") == [T.r2(800 * 0.06)]


def test_winter_rates_apply_in_june_to_august_only():
    jul = T.electricity("JHB", "BUSINESS_LE100KVA", 400, month=7)
    oct_ = T.electricity("JHB", "BUSINESS_LE100KVA", 400, month=10)
    assert amounts(jul, "ELEC_ENERGY_B1")[0] > amounts(oct_, "ELEC_ENERGY_B1")[0]


def test_catch_up_is_spread_over_the_months_it_covers():
    one = T.electricity("JHB", "BUSINESS_LE100KVA", 9000, month=10, months_covered=1)
    three = T.electricity("JHB", "BUSINESS_LE100KVA", 9000, month=10, months_covered=3)
    assert T.total(three) < T.total(one)
    # fixed charges are not multiplied: the estimated months already paid them
    assert amounts(three, "ELEC_SERVICE") == amounts(one, "ELEC_SERVICE")


def test_cape_town_sanitation_is_95_percent_of_water():
    (ln,) = T.sanitation("CPT", 100, erf_m2=500)
    assert ln.quantity == pytest.approx(95) and ln.amount == T.r2(95 * 29.57)


def test_johannesburg_sanitation_by_erf_band():
    assert T.sanitation("JHB", 10, 250)[0].amount == 397.85
    assert T.sanitation("JHB", 10, 1500)[0].amount == 1171.62
    assert T.sanitation("JHB", 10, 9000)[0].amount == 1688.12


def test_property_rates_carry_no_vat():
    rates = T.property_rates("CPT", 12_000_000)
    assert rates[0].amount == T.r2(12_000_000 * 0.015106 / 12) and not rates[0].vatable
    assert T.vat(rates) == 0


def test_every_rate_has_an_official_source():
    for muni in T.catalogue()["municipalities"].values():
        for service in ("electricity", "water", "sanitation", "property_rates"):
            for t in muni[service].values():
                assert t["source"].startswith("http") or "http" in t["source"]
