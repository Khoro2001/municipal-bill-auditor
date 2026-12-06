import pytest

from auditor import bills as BL
from auditor import extract, portfolio, render
from auditor import tariffs as T


@pytest.fixture(scope="module")
def generated():
    props = portfolio.build()
    return props, BL.generate(props)


def test_generation_is_deterministic(generated):
    props, bills = generated
    again = BL.generate(portfolio.build())
    assert [b.total for b in bills] == [b.total for b in again]
    assert len(bills) == len(props) * len(portfolio.MONTHS)


def test_every_error_type_is_planted(generated):
    _, bills = generated
    planted = {t["error_type"] for b in bills for t in b.truth}
    assert planted == set(BL.ERROR_TYPES)


def test_clean_bills_match_the_tariffs_exactly(generated):
    props, bills = generated
    by_id = {p.property_id: p for p in props}
    clean = [b for b in bills if not b.truth and b.electricity.reading_type == "A" and b.electricity.months_covered == 1]
    assert clean
    for b in clean[:40]:
        p = by_id[b.property_id]
        m = portfolio.MONTHS.index(b.month)
        assert b.total == T.total(BL.correct_lines(p, b.month, p.kwh[m], p.kl[m]))


def test_planted_errors_always_cost_the_business(generated):
    _, bills = generated
    for b in bills:
        if b.truth:
            assert b.truth[0]["bill_excess"] > 0, b.bill_id


def test_post_sale_bills_are_entirely_not_owed(generated):
    _, bills = generated
    sold = [b for b in bills if any(t["error_type"] == "post_sale_billing" for t in b.truth)]
    assert sold and all(b.truth[0]["bill_excess"] == b.total for b in sold)


@pytest.mark.parametrize("scan", [False, True])
def test_pdf_round_trip(generated, tmp_path, scan):
    _, bills = generated
    sample = [bills[0], bills[-1], next(b for b in bills if b.truth)]
    for i, b in enumerate(sample):
        pdf = render.pdf_bytes(b)
        if scan:
            pdf = render.scan(pdf, seed=i)
        path = tmp_path / f"{b.bill_id}.pdf"
        path.write_bytes(pdf)
        ex = extract.extract(path)
        assert ex.method == ("ocr" if scan else "text")
        assert ex.header["account_no"] == b.account_no and ex.municipality == b.municipality
        assert ex.total == pytest.approx(b.total, abs=0.01)
        assert sorted(ln["amount"] for ln in ex.lines) == pytest.approx(sorted(ln["amount"] for ln in b.lines), abs=0.01)
        assert ex.readings["electricity"]["usage"] == pytest.approx(b.electricity.usage, abs=0.11)


def test_bad_arithmetic_is_flagged_for_review():
    text = """CITY OF CAPE TOWN
MUNICIPAL ACCOUNT
Account no: 1234567890
Date of account: 2026-08-10
Payment due: 2026-08-25
Charges for period: 2026-07-01 to 2026-07-31
WATER
Meter W1 Previous 10.0 Current 20.0 Consumption 10.0 kl Reading type A
Water consumption 10 kl 39.5600 999.99
Subtotal (excl. VAT) 999.99
VAT @ 15% 150.00
AMOUNT DUE R 1 149.99"""
    ex = extract.parse(text)
    assert ex.needs_review and not ex.checks["line_arithmetic"]
