"""Turn bills into PDFs laid out the way each city's statement looks, and make some of them scans.

The two cities use different layouts, wording and section order, so the extractor has to cope
with both. About one bill in five is turned into a scan (rasterised, slightly rotated, grey and
noisy) the way accounts teams receive them after a printer and a scanner.
"""
from __future__ import annotations

import io
import random
import subprocess
import tempfile
from pathlib import Path

from PIL import Image, ImageFilter
from reportlab.lib.pagesizes import A4
from reportlab.lib.units import mm
from reportlab.pdfgen import canvas

from .bills import Bill

W, H = A4


def money(x: float) -> str:
    return f"{x:,.2f}".replace(",", " ")


def _jhb(c: canvas.Canvas, b: Bill):
    c.setFont("Helvetica-Bold", 15)
    c.drawString(20 * mm, H - 22 * mm, "CITY OF JOHANNESBURG")
    c.setFont("Helvetica", 9)
    c.drawString(20 * mm, H - 28 * mm, "Revenue Department  |  City Power  |  Johannesburg Water")
    c.setFont("Helvetica-Bold", 12)
    c.drawString(20 * mm, H - 40 * mm, "STATEMENT OF ACCOUNT")
    c.setFont("Helvetica", 10)
    y = H - 50 * mm
    for label, value in (("Account number", b.account_no), ("Property", b.address),
                         ("Statement date", b.bill_date), ("Due date", b.due_date),
                         ("Billing period", f"{b.period_from} to {b.period_to}")):
        c.drawString(20 * mm, y, f"{label}:")
        c.drawString(60 * mm, y, value)
        y -= 6 * mm
    y -= 4 * mm
    y = _section(c, y, "ELECTRICITY - CITY POWER", b, "electricity", b.electricity, "kWh")
    y = _section(c, y, "WATER - JOHANNESBURG WATER", b, "water", b.water, "kl")
    y = _section(c, y, "SANITATION - JOHANNESBURG WATER", b, "sanitation", None, None)
    y = _section(c, y, "PROPERTY RATES", b, "rates", None, None)
    _totals(c, y, b, "TOTAL DUE")


def _cpt(c: canvas.Canvas, b: Bill):
    c.setFont("Helvetica-Bold", 15)
    c.drawRightString(W - 20 * mm, H - 22 * mm, "CITY OF CAPE TOWN")
    c.setFont("Helvetica", 9)
    c.drawRightString(W - 20 * mm, H - 28 * mm, "ISIXEKO SASEKAPA  |  STAD KAAPSTAD")
    c.setFont("Helvetica-Bold", 12)
    c.drawString(20 * mm, H - 40 * mm, "MUNICIPAL ACCOUNT")
    c.setFont("Helvetica", 10)
    y = H - 50 * mm
    for label, value in (("Account no", b.account_no), ("Date of account", b.bill_date),
                         ("Premises", b.address), ("Payment due", b.due_date),
                         ("Charges for period", f"{b.period_from} to {b.period_to}")):
        c.drawString(20 * mm, y, f"{label}:")
        c.drawString(62 * mm, y, value)
        y -= 6 * mm
    y -= 4 * mm
    y = _section(c, y, "PROPERTY RATES", b, "rates", None, None)
    y = _section(c, y, "ELECTRICITY", b, "electricity", b.electricity, "kWh")
    y = _section(c, y, "WATER", b, "water", b.water, "kl")
    y = _section(c, y, "SANITATION", b, "sanitation", None, None)
    _totals(c, y, b, "AMOUNT DUE")


def _section(c, y, title, b, service, reading, unit):
    c.setFont("Helvetica-Bold", 10)
    c.drawString(20 * mm, y, title)
    y -= 5.5 * mm
    c.setFont("Helvetica", 9)
    if reading is not None:
        c.drawString(22 * mm, y, f"Meter {reading.meter}   Previous {reading.previous:,.1f}   Current {reading.current:,.1f}   "
                                 f"Consumption {reading.usage:,.1f} {unit}   Reading type {reading.reading_type}"
                                 .replace(",", " "))
        y -= 5 * mm
    for ln in b.lines:
        if ln["service"] != service:
            continue
        if ln["code"] == "RATES":
            qty, rate = "", ""
        else:
            q = ln["quantity"]
            qty = "" if q is None else (f"{q:,.0f}" if float(q).is_integer() else f"{q:,.3f}").replace(",", " ")
            rate = "" if ln["rate"] is None else f"{ln['rate']:.4f}"
        c.drawString(22 * mm, y, ln["description"])
        c.drawRightString(125 * mm, y, f"{qty} {ln['unit'] or ''}".strip() if qty else "")
        c.drawRightString(152 * mm, y, rate)
        c.drawRightString(W - 20 * mm, y, money(ln["amount"]) + ("" if ln["vatable"] else " *"))
        y -= 5 * mm
    return y - 3 * mm


def _totals(c, y, b, label):
    sub = sum(ln["amount"] for ln in b.lines)
    c.line(20 * mm, y + 2 * mm, W - 20 * mm, y + 2 * mm)
    c.setFont("Helvetica", 10)
    c.drawString(120 * mm, y - 3 * mm, "Subtotal (excl. VAT)")
    c.drawRightString(W - 20 * mm, y - 3 * mm, money(sub))
    c.drawString(120 * mm, y - 9 * mm, "VAT @ 15%")
    c.drawRightString(W - 20 * mm, y - 9 * mm, money(b.vat))
    c.setFont("Helvetica-Bold", 11)
    c.drawString(120 * mm, y - 16 * mm, label)
    c.drawRightString(W - 20 * mm, y - 16 * mm, "R " + money(b.total))
    c.setFont("Helvetica", 8)
    c.drawString(20 * mm, 20 * mm, "* not subject to VAT. Queries and disputes: lodge in writing before the due date.")


def pdf_bytes(b: Bill) -> bytes:
    buf = io.BytesIO()
    c = canvas.Canvas(buf, pagesize=A4)
    c.setTitle(f"Municipal account {b.account_no} {b.month}")
    (_jhb if b.municipality == "JHB" else _cpt)(c, b)
    c.showPage()
    c.save()
    return buf.getvalue()


def scan(pdf: bytes, seed: int) -> bytes:
    """Print-and-scan look: rasterise at 200 dpi, grey, a slight skew, blur and speckle."""
    rng = random.Random(seed)
    with tempfile.TemporaryDirectory() as tmp:
        src = Path(tmp) / "in.pdf"
        src.write_bytes(pdf)
        subprocess.run(["pdftoppm", "-r", "200", "-gray", "-png", str(src), str(Path(tmp) / "p")], check=True)
        img = Image.open(next(Path(tmp).glob("p*.png"))).convert("L")
    img = img.rotate(rng.uniform(-1.2, 1.2), expand=False, fillcolor=255, resample=Image.BICUBIC)
    img = img.filter(ImageFilter.GaussianBlur(0.5))
    px = img.load()
    w, h = img.size
    for _ in range(w * h // 3000):
        x, y = rng.randrange(w), rng.randrange(h)
        px[x, y] = rng.choice((60, 120, 170))
    out = io.BytesIO()
    img.save(out, format="PDF", resolution=200)
    return out.getvalue()


def write_all(bills: list[Bill], out_dir: Path, scan_share: float = 0.2, seed: int = 11) -> dict[str, bool]:
    """Write every bill as a PDF; returns bill_id -> whether it was delivered as a scan."""
    rng = random.Random(seed)
    out_dir.mkdir(parents=True, exist_ok=True)
    scanned = {}
    for i, b in enumerate(bills):
        pdf = pdf_bytes(b)
        is_scan = rng.random() < scan_share
        if is_scan:
            pdf = scan(pdf, seed + i)
        (out_dir / f"{b.bill_id}.pdf").write_bytes(pdf)
        scanned[b.bill_id] = is_scan
    return scanned
