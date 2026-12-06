"""The monthly run: bills in, audited, disputed, loaded into the warehouse and published.

1. The month's bill PDFs arrive (here: generated with planted errors, a fifth of them as scans).
2. Every PDF is read (text layer or OCR) and checked against itself.
3. Every bill is audited against the tariffs, the property register and the owner's readings.
4. Overcharged accounts get a dispute letter; the dispute tracker is updated.
5. Everything is loaded into PostgreSQL, and the business views are exported for the dashboard and
   Power BI.
6. Because the planted errors are known, the run measures its own accuracy: how many errors it
   found, how many it raised falsely, and how close its rand figures are.
"""
from __future__ import annotations

import csv
import json
import os
import shutil
import time
from collections import Counter, defaultdict
import multiprocessing
from concurrent.futures import ProcessPoolExecutor
from datetime import date
from pathlib import Path

import psycopg

from . import audit as A
from . import bills as BL
from . import disputes as D
from . import extract as X
from . import portfolio as PF
from . import render as R
from . import tariffs as T

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "data"
DSN = os.getenv("BILLS_DSN", "host=localhost user=postgres password=postgres dbname=bills")


def _extract(path: str) -> X.Extracted:
    return X.extract(Path(path))


def run(today: date | None = None, workers: int = 4) -> dict:
    t0 = time.time()
    today = today or date.today()
    props = PF.build()
    bills = BL.generate(props)
    truth = {b.bill_id: b for b in bills}

    pdf_dir = DATA / "bills"
    shutil.rmtree(pdf_dir, ignore_errors=True)
    scanned = R.write_all(bills, pdf_dir)
    t_render = time.time()

    paths = [str(pdf_dir / f"{b.bill_id}.pdf") for b in bills]
    # spawn, not fork: forking a process that already has threads can deadlock
    with ProcessPoolExecutor(workers, mp_context=multiprocessing.get_context("spawn")) as pool:
        extracted = list(pool.map(_extract, paths))
    t_extract = time.time()

    register = {p.account_no: p for p in props}
    history = defaultdict(list)
    order = sorted(range(len(bills)), key=lambda i: (bills[i].account_no, bills[i].month))
    audits: dict[str, A.BillAudit] = {}
    for i in order:
        a = A.audit_bill(extracted[i], register, history)
        audits[a.bill_id] = a
    advisories = A.advisories(props, list(audits.values()))
    bill_dates = {b.bill_id: b.bill_date for b in bills}
    disputes = D.build(props, list(audits.values()), bill_dates, today, DATA / "letters")

    metrics = measure(bills, extracted, audits, scanned, truth)
    metrics["runtime_s"] = {"render": round(t_render - t0, 1), "read": round(t_extract - t_render, 1),
                            "total": round(time.time() - t0, 1)}
    metrics["run_date"] = today.isoformat()

    load(props, extracted, audits, advisories, disputes)
    export()
    samples(disputes, scanned)
    (DATA / "metrics.json").write_text(json.dumps(metrics, indent=2))
    return metrics


def measure(bills, extracted, audits, scanned, truth) -> dict:
    per_type = defaultdict(Counter)
    for b in bills:
        a = audits[b.bill_id]
        planted = {t["error_type"] for t in b.truth}
        found = {f.error_type for f in a.findings}
        for e in planted | found:
            per_type[e]["found" if e in planted and e in found else "missed" if e in planted else "false_alarm"] += 1
    read = {"text": Counter(), "ocr": Counter()}
    for b, ex in zip(bills, extracted):
        exact = (ex.header.get("account_no") == b.account_no and ex.total is not None and abs(ex.total - b.total) < 0.01
                 and sorted(round(ln["amount"], 2) for ln in ex.lines) == sorted(round(ln["amount"], 2) for ln in b.lines))
        c = read[ex.method]
        c["bills"] += 1
        c["exact"] += exact
        c["needs_review"] += ex.needs_review
        c["wrong_but_trusted"] += (not exact) and (not ex.needs_review)
    planted_bills = [b for b in bills if b.truth]
    planted_value = sum(b.truth[0]["bill_excess"] for b in planted_bills)
    found_value = sum(a.overcharge for a in audits.values())
    flagged = [a for a in audits.values() if a.status == "overcharged"]
    correct_flags = sum(1 for a in flagged if truth[a.bill_id].truth)
    return {
        "bills": len(bills),
        "properties": len({b.property_id for b in bills}),
        "billed": round(sum(b.total for b in bills), 2),
        "bills_with_planted_errors": len(planted_bills),
        "planted_overcharge": round(planted_value, 2),
        "found_overcharge": round(found_value, 2),
        "bills_flagged": len(flagged),
        "bills_flagged_correctly": correct_flags,
        "planted_bills_found": sum(1 for b in planted_bills if audits[b.bill_id].status == "overcharged"),
        "needs_review": sum(1 for a in audits.values() if a.status == "needs_review"),
        "by_error_type": {k: dict(v) for k, v in sorted(per_type.items())},
        "reading": {k: dict(v) for k, v in read.items()},
        "scanned_bills": sum(scanned.values()),
    }


def load(props, extracted, audits, advisories, disputes):
    with psycopg.connect(DSN) as conn, conn.cursor() as cur:
        cur.execute("TRUNCATE core.dispute, core.advisory, core.finding, core.bill_audit, core.bill_line, core.bill, "
                    "core.owner_reading, core.property, ref.tariff_rate")
        cur.executemany("INSERT INTO ref.tariff_rate VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s)", list(tariff_rows()))
        cur.executemany(
            """INSERT INTO core.property VALUES (%(property_id)s, %(name)s, %(municipality)s, %(suburb)s, %(use)s, %(erf_m2)s,
               %(valuation)s, %(account_no)s, %(elec_meter)s, %(water_meter)s, %(elec_tariff)s, %(water_meter_mm)s,
               %(smart_meter)s, %(sold_on)s)""", [p.public() for p in props])
        cur.executemany("INSERT INTO core.owner_reading VALUES (%s, %s, %s, %s)",
                        [(p.property_id, f"{m}-01", p.kwh[i], p.kl[i]) for p in props for i, m in enumerate(PF.MONTHS)])
        by_acct = {p.account_no: p.property_id for p in props}
        for ex in extracted:
            bid = ex.source.removesuffix(".pdf")
            h, el, wa = ex.header, ex.readings.get("electricity", {}), ex.readings.get("water", {})
            cur.execute(
                "INSERT INTO core.bill VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s, now())",
                (bid, by_acct.get(h.get("account_no")), ex.municipality, h.get("account_no"), h.get("period_from"),
                 h.get("period_to"), h.get("bill_date"), h.get("due_date"), el.get("meter"), el.get("usage"),
                 el.get("reading_type"), wa.get("usage"), ex.subtotal, ex.vat, ex.total, ex.method,
                 round(ex.confidence, 3), ex.needs_review))
            cur.executemany("INSERT INTO core.bill_line VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)",
                            [(bid, i + 1, ln["service"], ln["code"], ln["description"], ln["quantity"], ln["unit"],
                              ln["rate"], ln["amount"], ln["vatable"]) for i, ln in enumerate(ex.lines)])
            a = audits[bid]
            cur.execute("INSERT INTO core.bill_audit VALUES (%s,%s,%s,%s, now())", (bid, a.status, a.expected_total, a.overcharge))
            cur.executemany("INSERT INTO core.finding VALUES (%s,%s,%s,%s,%s,%s)",
                            [(bid, i + 1, f.error_type, f.title, f.detail, f.impact) for i, f in enumerate(a.findings)])
        cur.executemany("INSERT INTO core.advisory VALUES (%(property_id)s, %(kind)s, (%(month)s || '-01')::date, %(detail)s, %(value)s)",
                        advisories)
        cur.executemany(
            """INSERT INTO core.dispute VALUES (%(dispute_id)s, %(property_id)s, %(municipality)s, %(account_no)s, %(bills)s,
               %(amount)s, %(status)s, %(drafted_on)s, %(lodged_on)s, %(resolved_on)s, %(credited)s, %(letter_file)s)""",
            disputes)


def tariff_rows():
    cat = T.catalogue()
    for muni, mdef in cat["municipalities"].items():
        for service in ("electricity", "water", "sanitation", "property_rates"):
            for tariff, t in mdef[service].items():
                for comp, val in t.items():
                    if comp in ("description", "source", "vat_on", "seasons", "blocks_kwh"):
                        continue
                    if isinstance(val, dict):
                        for k, v in val.items():
                            vals = v if isinstance(v, list) else [v]
                            for i, x in enumerate(vals):
                                if x is None:
                                    continue
                                yield (muni, service, tariff, f"{comp}.{k}" + (f".{i + 1}" if len(vals) > 1 else ""), x,
                                       comp, cat["effective_from"], cat["effective_to"], t["source"])
                    elif isinstance(val, list):
                        for i, x in enumerate(val):
                            if x is None:      # open-ended top band
                                continue
                            yield (muni, service, tariff, f"{comp}.{i + 1}", x, comp, cat["effective_from"], cat["effective_to"], t["source"])
                    else:
                        yield (muni, service, tariff, comp, val, comp, cat["effective_from"], cat["effective_to"], t["source"])


EXPORTS = {
    "bill_overview": "SELECT * FROM mart.bill_overview ORDER BY municipality, property_id, month",
    "overcharge_by_month": "SELECT * FROM mart.overcharge_by_month ORDER BY month, municipality",
    "overcharge_by_type": "SELECT * FROM mart.overcharge_by_type ORDER BY impact DESC",
    "property_scorecard": "SELECT * FROM mart.property_scorecard ORDER BY overcharge DESC",
    "dispute_pipeline": "SELECT * FROM mart.dispute_pipeline ORDER BY amount DESC",
    "findings": "SELECT * FROM mart.findings ORDER BY month, property_id",
    "advisories": "SELECT * FROM mart.advisories ORDER BY value DESC",
    "review_queue": "SELECT * FROM mart.review_queue",
}


def export():
    with psycopg.connect(DSN) as conn:
        for name, sql in EXPORTS.items():
            cur = conn.execute(sql)
            with open(DATA / f"{name}.csv", "w", newline="") as fh:
                w = csv.writer(fh)
                w.writerow([d.name for d in cur.description])
                for row in cur:
                    w.writerow(["" if v is None else str(v).lower() if isinstance(v, bool) else v for v in row])


def samples(disputes, scanned):
    """Keep a few real outputs in the repository: a digital bill, a scan and the biggest dispute letter."""
    out = ROOT / "docs" / "samples"
    out.mkdir(parents=True, exist_ok=True)
    digital = next(b for b, s in scanned.items() if not s and b.startswith("JHB"))
    scan = next(b for b, s in scanned.items() if s and b.startswith("CPT"))
    shutil.copy(DATA / "bills" / f"{digital}.pdf", out / "bill_johannesburg_digital.pdf")
    shutil.copy(DATA / "bills" / f"{scan}.pdf", out / "bill_cape_town_scanned.pdf")
    top = max(disputes, key=lambda d: d["amount"])
    shutil.copy(DATA / "letters" / top["letter_file"], out / "dispute_letter.pdf")


if __name__ == "__main__":
    m = run()
    print(json.dumps({k: v for k, v in m.items() if k != "by_error_type"}, indent=2))
