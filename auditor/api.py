"""Audit one bill on demand: upload the PDF, get the findings back in seconds.

This is how the accounts team uses it day to day: a bill arrives by email, it is dropped in, and
before anyone pays it they see whether it is right, and if not, by how much and why.
"""
from __future__ import annotations

import tempfile
from collections import defaultdict
from dataclasses import asdict
from pathlib import Path

import psycopg
from fastapi import FastAPI, File, HTTPException, UploadFile

from . import audit as A
from . import extract as X
from . import portfolio as PF
from .pipeline import DSN

app = FastAPI(title="Municipal Bill Auditor")
REGISTER = {p.account_no: p for p in PF.build()}


def _history(account_no: str, before: str) -> list[dict]:
    """Earlier electricity readings for the account, so catch-up bills can be recognised."""
    try:
        with psycopg.connect(DSN, connect_timeout=2) as conn:
            rows = conn.execute(
                "SELECT to_char(period_from, 'YYYY-MM'), elec_reading, elec_kwh FROM core.bill "
                "WHERE account_no = %s AND period_from < %s ORDER BY period_from", (account_no, before)).fetchall()
        return [{"month": m, "reading_type": r, "kwh": float(k or 0)} for m, r, k in rows]
    except psycopg.OperationalError:
        return []


@app.post("/audit")
async def audit_upload(file: UploadFile = File(...)):
    data = await file.read()
    if not data.startswith(b"%PDF"):
        raise HTTPException(415, "please upload the bill as a PDF")
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / (Path(file.filename or "bill.pdf").stem + ".pdf")
        path.write_bytes(data)
        ex = X.extract(path)
    history = defaultdict(list)
    acct = ex.header.get("account_no")
    if acct and ex.header.get("period_from"):
        history[acct] = _history(acct, ex.header["period_from"])
    result = A.audit_bill(ex, REGISTER, history)
    return {
        "read": {"method": ex.method, "confidence": round(ex.confidence, 3), "needs_review": ex.needs_review,
                 "issues": ex.issues, "account_no": acct, "period": [ex.header.get("period_from"), ex.header.get("period_to")],
                 "total": ex.total},
        "audit": {"status": result.status, "property_id": result.property_id, "billed_total": result.billed_total,
                  "expected_total": result.expected_total, "overcharge": result.overcharge,
                  "findings": [asdict(f) for f in result.findings]},
    }


@app.get("/health")
def health():
    return {"ok": True, "properties": len(REGISTER)}
