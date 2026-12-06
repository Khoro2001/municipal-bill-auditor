"""End to end on a real PostgreSQL: the monthly run, the warehouse, the business views and the API."""
import csv
import json
import os
from datetime import date

import psycopg
import pytest

ADMIN = os.getenv("TEST_PG_ADMIN")
pytestmark = pytest.mark.skipif(not ADMIN, reason="needs TEST_PG_ADMIN")


@pytest.fixture(scope="module")
def run(monkeypatch_module=None):
    from pathlib import Path
    with psycopg.connect(ADMIN + " dbname=postgres", autocommit=True) as c:
        c.execute("DROP DATABASE IF EXISTS bills_test WITH (FORCE)")
        c.execute("CREATE DATABASE bills_test")
    dsn = ADMIN + " dbname=bills_test"
    root = Path(__file__).resolve().parent.parent
    with psycopg.connect(dsn, autocommit=True) as c:
        for f in sorted((root / "sql").glob("*.sql")):
            c.execute(f.read_text())
    from auditor import pipeline
    pipeline.DSN = dsn
    metrics = pipeline.run(today=date(2026, 12, 6), workers=2)
    return dsn, metrics, root


def test_run_finds_the_overcharges_without_false_alarms(run):
    _, m, _ = run
    assert m["bills"] == 170 and m["bills_flagged"] == m["bills_flagged_correctly"]
    assert m["planted_bills_found"] >= m["bills_with_planted_errors"] - m["needs_review"]
    assert m["found_overcharge"] <= m["planted_overcharge"] + 1
    for c in m["reading"].values():
        assert c["wrong_but_trusted"] == 0          # never audit on numbers that were misread


def test_warehouse_is_consistent(run):
    dsn, m, _ = run
    with psycopg.connect(dsn) as c:
        assert c.execute("SELECT count(*) FROM core.bill").fetchone()[0] == 170
        lines_vs_subtotal = c.execute("""SELECT count(*) FROM core.bill b WHERE NOT b.needs_review AND abs(b.subtotal -
            (SELECT sum(amount) FROM core.bill_line l WHERE l.bill_id = b.bill_id)) > 0.05""").fetchone()[0]
        assert lines_vs_subtotal == 0
        over = c.execute("SELECT sum(overcharge) FROM core.bill_audit").fetchone()[0]
        assert float(over) == pytest.approx(m["found_overcharge"], abs=0.05)
        assert c.execute("SELECT sum(amount) FROM core.dispute").fetchone()[0] == over
        assert c.execute("SELECT count(*) FROM core.dispute WHERE resolved_on > date '2026-12-06'").fetchone()[0] == 0
        assert c.execute("SELECT count(*) FROM core.dispute WHERE drafted_on > date '2026-12-06'").fetchone()[0] == 0
        assert c.execute("SELECT count(DISTINCT source) FROM ref.tariff_rate").fetchone()[0] >= 4


def test_exports_and_samples(run):
    _, _, root = run
    rows = list(csv.DictReader(open(root / "data" / "overcharge_by_type.csv")))
    assert {r["error_type"] for r in rows} >= {"estimated_overbilling", "post_sale_billing", "wrong_tariff"}
    for f in ("bill_johannesburg_digital.pdf", "bill_cape_town_scanned.pdf", "dispute_letter.pdf"):
        assert (root / "docs" / "samples" / f).read_bytes().startswith(b"%PDF")
    assert json.loads((root / "data" / "metrics.json").read_text())["bills"] == 170


def test_api_audits_an_uploaded_bill(run):
    dsn, _, root = run
    from fastapi.testclient import TestClient
    from auditor import api, pipeline
    pipeline.DSN = dsn
    api.DSN = dsn
    client = TestClient(api.app)
    # the property sold in August: its September bill is entirely not owed
    pdf = (root / "data" / "bills" / "JHB-04-2026-09.pdf").read_bytes()
    r = client.post("/audit", files={"file": ("JHB-04-2026-09.pdf", pdf, "application/pdf")}).json()
    assert r["audit"]["status"] == "overcharged" and r["audit"]["overcharge"] == r["read"]["total"]
    assert r["audit"]["findings"][0]["error_type"] == "post_sale_billing"
    assert client.post("/audit", files={"file": ("x.txt", b"hello", "text/plain")}).status_code == 415
