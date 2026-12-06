"""The auditor must find every kind of planted error, value it, and raise nothing on clean bills."""
from collections import defaultdict

import pytest

from auditor import audit as A
from auditor import bills as BL
from auditor import extract, portfolio, render


@pytest.fixture(scope="module")
def audited(tmp_path_factory):
    props = portfolio.build()
    bills = BL.generate(props)
    out = tmp_path_factory.mktemp("bills")
    register = {p.account_no: p for p in props}
    history = defaultdict(list)
    results = {}
    for b in sorted(bills, key=lambda b: (b.account_no, b.month)):
        path = out / f"{b.bill_id}.pdf"
        path.write_bytes(render.pdf_bytes(b))          # digital PDFs: OCR is covered elsewhere
        results[b.bill_id] = A.audit_bill(extract.extract(path), register, history)
    return props, bills, results


def test_every_planted_error_type_is_found(audited):
    _, bills, results = audited
    for b in bills:
        planted = {t["error_type"] for t in b.truth}
        found = {f.error_type for f in results[b.bill_id].findings}
        assert planted <= found, (b.bill_id, planted - found)


def test_no_false_alarms_on_clean_bills(audited):
    _, bills, results = audited
    clean = [b for b in bills if not b.truth]
    assert clean
    for b in clean:
        r = results[b.bill_id]
        assert r.status == "ok" and not r.findings and r.overcharge == 0, b.bill_id


def test_overcharge_matches_the_planted_amount(audited):
    _, bills, results = audited
    for b in bills:
        if b.truth:
            assert results[b.bill_id].overcharge == pytest.approx(b.truth[0]["bill_excess"], abs=0.05), b.bill_id


def test_findings_explain_themselves(audited):
    _, _, results = audited
    for r in results.values():
        for f in r.findings:
            assert f.title and len(f.detail) > 30 and f.impact > 0


def test_advisories_find_the_leak_and_cheaper_tariffs(audited):
    props, _, results = audited
    adv = A.advisories(props, list(results.values()))
    kinds = {(a["property_id"], a["kind"]) for a in adv}
    assert ("JHB-08", "possible_leak") in kinds
    assert any(k == "cheaper_tariff" for _, k in kinds)
    assert all(a["value"] > 0 for a in adv)


def test_unreadable_bill_goes_to_review_not_audit():
    ex = extract.parse("CITY OF CAPE TOWN\nMUNICIPAL ACCOUNT\nsmudged beyond reading", source="x.pdf")
    r = A.audit_bill(ex, {}, defaultdict(list))
    assert r.status == "needs_review" and r.overcharge == 0
