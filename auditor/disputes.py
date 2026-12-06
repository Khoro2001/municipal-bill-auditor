"""Dispute letters, one per municipal account, and the dispute tracker.

Each letter lists every overcharged bill on the account with the reason, the amount billed, what
a correct bill would have been, and the evidence. It asks for the account to be corrected and the
overcharge credited, and notes that the undisputed portion is being paid.

The tracker follows each dispute from drafted to credited. Municipal responses are simulated:
real response times and outcomes vary by city and by case.
"""
from __future__ import annotations

import io
import random
from collections import defaultdict
from datetime import date, timedelta
from pathlib import Path

from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import getSampleStyleSheet
from reportlab.lib.units import mm
from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

from .audit import BillAudit
from .portfolio import Property

CITY = {
    "JHB": "City of Johannesburg Metropolitan Municipality, Revenue Department (billing disputes)",
    "CPT": "City of Cape Town, Revenue Department (account queries and disputes)",
}
OWNER = "Mokoena Property Group (Pty) Ltd (fictional)"


def build(props: list[Property], audits: list[BillAudit], bill_dates: dict[str, str], today: date,
          out_dir: Path | None = None, seed: int = 5) -> list[dict]:
    rng = random.Random(seed)
    by_prop = defaultdict(list)
    for a in audits:
        if a.status == "overcharged":
            by_prop[a.property_id].append(a)
    register = {p.property_id: p for p in props}
    disputes = []
    for pid in sorted(by_prop):
        p, items = register[pid], sorted(by_prop[pid], key=lambda a: a.month)
        amount = round(sum(a.overcharge for a in items), 2)
        # the dispute opens when the first wrong bill is audited; later wrong bills are added to it
        drafted = min(date.fromisoformat(min(bill_dates[a.bill_id] for a in items)) + timedelta(days=1), today)
        lodged = drafted + timedelta(days=2) if drafted + timedelta(days=2) <= today else None
        status, resolved, credited = ("drafted", None, 0.0) if lodged is None else ("lodged", None, 0.0)
        if lodged:
            age = (today - lodged).days
            if age >= 14:
                status = "acknowledged"
            if age >= 45:
                r = rng.random()
                resolved = lodged + timedelta(days=rng.randint(40, min(age, 75)))
                if r < 0.65:
                    status, credited = "credited", amount
                elif r < 0.85:
                    status, credited = "partly_credited", round(amount * rng.uniform(0.4, 0.8), 2)
                else:
                    status, resolved = "escalated", None
        did = f"D-{p.municipality}-{p.account_no[-6:]}"
        letter = f"{did}.pdf"
        if out_dir is not None:
            out_dir.mkdir(parents=True, exist_ok=True)
            (out_dir / letter).write_bytes(letter_pdf(p, items, drafted))
        disputes.append({"dispute_id": did, "property_id": pid, "municipality": p.municipality, "account_no": p.account_no,
                         "bills": len(items), "amount": amount, "status": status, "drafted_on": drafted.isoformat(),
                         "lodged_on": lodged.isoformat() if lodged else None,
                         "resolved_on": resolved.isoformat() if resolved else None, "credited": credited,
                         "letter_file": letter})
    return disputes


def letter_pdf(p: Property, items: list[BillAudit], on: date) -> bytes:
    buf = io.BytesIO()
    doc = SimpleDocTemplate(buf, pagesize=A4, leftMargin=20 * mm, rightMargin=20 * mm, topMargin=18 * mm,
                            bottomMargin=18 * mm, title=f"Dispute of account {p.account_no}")
    st = getSampleStyleSheet()
    body = st["BodyText"]
    small = st["BodyText"].clone("small", fontSize=8.5, leading=10.5)
    total = sum(a.overcharge for a in items)
    story = [
        Paragraph(OWNER, st["Heading3"]),
        Paragraph(f"{on:%d %B %Y}", body),
        Spacer(1, 4 * mm),
        Paragraph(f"To: {CITY[p.municipality]}", body),
        Spacer(1, 3 * mm),
        Paragraph(f"<b>Formal dispute: municipal account {p.account_no}, {p.name}, {p.suburb}</b>", body),
        Spacer(1, 3 * mm),
        Paragraph(
            f"We dispute the amounts set out below on this account, totalling <b>R{total:,.2f}</b> across {len(items)} "
            f"monthly bill(s). Each amount is the difference between what was billed and a recalculation from the City's "
            f"published 2026/27 tariffs, our property records and our own meter readings.", body),
        Spacer(1, 3 * mm),
    ]
    rows = [["Month", "Billed", "Correct", "Disputed", "Reason"]]
    for a in items:
        reasons = "; ".join(f.title for f in a.findings)
        rows.append([a.month, f"R{a.billed_total:,.2f}", f"R{a.expected_total:,.2f}", f"R{a.overcharge:,.2f}",
                     Paragraph(reasons, small)])
    rows.append(["Total", "", "", f"R{total:,.2f}", ""])
    t = Table(rows, colWidths=[20 * mm, 27 * mm, 27 * mm, 26 * mm, 70 * mm], repeatRows=1)
    t.setStyle(TableStyle([("FONT", (0, 0), (-1, 0), "Helvetica-Bold", 9), ("FONT", (0, 1), (-1, -1), "Helvetica", 9),
                           ("FONT", (0, -1), (-1, -1), "Helvetica-Bold", 9), ("LINEBELOW", (0, 0), (-1, 0), 0.6, "black"),
                           ("LINEABOVE", (0, -1), (-1, -1), 0.6, "black"), ("VALIGN", (0, 0), (-1, -1), "TOP"),
                           ("ALIGN", (1, 0), (3, -1), "RIGHT")]))
    story += [t, Spacer(1, 4 * mm), Paragraph("<b>Details</b>", body)]
    for a in items:
        for f in a.findings:
            story.append(Paragraph(f"<b>{a.month} - {f.title}.</b> {f.detail}", small))
    story += [
        Spacer(1, 4 * mm),
        Paragraph(
            "We ask the City to correct the account, credit the disputed amounts, and confirm the dispute in writing with a "
            "reference number. The undisputed portion of each account is being paid. As the specific amounts above are in "
            "dispute, we ask that no credit control or debt collection action be taken on them while the dispute is open "
            "(Local Government: Municipal Systems Act 32 of 2000, section 102(2)).", body),
        Spacer(1, 3 * mm),
        Paragraph("Attached: our meter readings for each month, the property register entry, and the tariff schedule "
                  "references used for the recalculation.", body),
        Spacer(1, 6 * mm),
        Paragraph("Accounts Payable<br/>" + OWNER, body),
    ]
    doc.build(story)
    return buf.getvalue()
