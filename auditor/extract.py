"""Read a municipal bill PDF into structured data, and say how much to trust the result.

Digital PDFs are read from their text layer. Scans have no text layer, so the page is rendered at
300 dpi and read with Tesseract OCR. Either way, the text is parsed with layout rules for each
city, then checked against itself: quantity x rate must equal each amount, the meter readings must
agree with the consumption, and the lines must add up to the subtotal. A bill that fails those
checks goes to a person to review instead of being audited on bad numbers.
"""
from __future__ import annotations

import os
import re
import subprocess
import tempfile
from dataclasses import dataclass, field
from pathlib import Path

import pdfplumber
from PIL import Image, ImageFilter

NUM = r"\d+(?: \d{3})*(?:\.\d+)?"
AMOUNT = r"-?\d+(?: \d{3})*\.\d{2}"

SECTIONS = [
    (re.compile(r"^ELECTRICITY"), "electricity"),
    (re.compile(r"^WATER"), "water"),
    (re.compile(r"^SANITATION"), "sanitation"),
    (re.compile(r"^PROPERTY RATES"), "rates"),
]
CODES = [  # description -> line code
    (re.compile(r"energy block (\d)", re.I), "ELEC_ENERGY_B{}"),
    (re.compile(r"^energy\b", re.I), "ELEC_ENERGY_B1"),
    (re.compile(r"network surcharge", re.I), "ELEC_NETWORK_SURCHARGE"),
    (re.compile(r"service charge", re.I), "ELEC_SERVICE"),
    (re.compile(r"capacity charge", re.I), "ELEC_CAPACITY"),
    (re.compile(r"surcharge \d", re.I), "ELEC_TARIFF_SURCHARGE"),
    (re.compile(r"water consumption", re.I), "WATER_CONSUMPTION"),
    (re.compile(r"demand management", re.I), "WATER_DEMAND_LEVY"),
    (re.compile(r"basic charge", re.I), "WATER_BASIC"),
    (re.compile(r"sanitation \(erf", re.I), "SAN_ERF"),
    (re.compile(r"sanitation \(", re.I), "SAN_CONSUMPTION"),
    (re.compile(r"property rates", re.I), "RATES"),
]
HEADER = {
    "account_no": r"Account (?:number|no)\s*:?\s*(\d{6,})",
    "bill_date": r"(?:Statement date|Date of account)\s*:?\s*(\d{4}-\d{2}-\d{2})",
    "due_date": r"(?:Due date|Payment due)\s*:?\s*(\d{4}-\d{2}-\d{2})",
    "period_from": r"(?:Billing period|Charges for period)\s*:?\s*(\d{4}-\d{2}-\d{2})",
    "period_to": r"(?:Billing period|Charges for period)\s*:?\s*\d{4}-\d{2}-\d{2} to (\d{4}-\d{2}-\d{2})",
}
READING = re.compile(rf"Meter (\S+)\W+Previous ({NUM})\W+Current ({NUM})\W+Consumption ({NUM}) ?(kWh|kl)\W*Reading ?type ?([AE])")


def num(s: str) -> float:
    return float(s.replace(" ", ""))


@dataclass
class Extracted:
    source: str
    method: str                       # text | ocr
    municipality: str | None = None
    header: dict = field(default_factory=dict)
    readings: dict = field(default_factory=dict)
    lines: list[dict] = field(default_factory=list)
    subtotal: float | None = None
    vat: float | None = None
    total: float | None = None
    checks: dict = field(default_factory=dict)
    issues: list[str] = field(default_factory=list)

    @property
    def confidence(self) -> float:
        return sum(self.checks.values()) / len(self.checks) if self.checks else 0.0

    @property
    def needs_review(self) -> bool:
        return self.confidence < 1.0 or not self.header.get("account_no") or not self.lines


def pdf_text(path: Path) -> tuple[str, str]:
    with pdfplumber.open(path) as pdf:
        text = "\n".join(page.extract_text() or "" for page in pdf.pages)
    if len(text.strip()) > 80:
        return text, "text"
    return ocr(path), "ocr"


def ocr(path: Path) -> str:
    """Render each page, clean it up (remove speckle, sharpen contrast), then OCR it."""
    with tempfile.TemporaryDirectory() as tmp:
        subprocess.run(["pdftoppm", "-r", "300", "-gray", "-png", str(path), f"{tmp}/p"], check=True)
        texts = []
        for png in sorted(Path(tmp).glob("p*.png")):
            img = Image.open(png).convert("L").filter(ImageFilter.MedianFilter(3))
            img = img.point(lambda v: 255 if v > 165 else 0)
            clean = Path(tmp) / f"clean-{png.name}"
            img.save(clean)
            r = subprocess.run(["tesseract", str(clean), "-", "--psm", "6", "-c", "preserve_interword_spaces=1"],
                               capture_output=True, text=True, check=True, timeout=120,
                               env={**os.environ, "OMP_THREAD_LIMIT": "1"})   # one thread per page; we parallelise by bill
            texts.append(r.stdout)
    return "\n".join(texts)


def _clean(line: str) -> str:
    """Undo common OCR slips in numbers: letter O for zero, commas for decimal points, stray marks."""
    line = line.replace("—", "-").replace("|", " ").replace("’", "'").replace("_", " ")
    line = re.sub(r"(?<=\d) ?k[!iI1l](?=\W|$)", " kl", line)   # OCR reads "kl" as k! / ki / kI
    line = re.sub(r"(?<=\d)(kWh)", r" \1", line)
    line = re.sub(r"(?<=\d)[oO](?=\d)", "0", line)
    line = re.sub(r"(?<=\d),(?=\d{3}\b)", " ", line)        # 1,991.85 -> 1 991.85
    line = re.sub(r"(?<=\d),(?=\d{2}\b)", ".", line)        # 853,72 -> 853.72
    line = re.sub(r"\s[_~=\-—]+(?=\s)", " ", line)          # scanner smudges between columns
    line = re.sub(r"(?<=\d) ?\. ?(?=\d)", ".", line)
    return re.sub(r"\s+", " ", line).strip()


def parse(text: str, source: str = "", method: str = "text") -> Extracted:
    ex = Extracted(source=source, method=method)
    up = text.upper()
    ex.municipality = "JHB" if "JOHANNESBURG" in up else "CPT" if "CAPE TOWN" in up else None
    lines = [_clean(ln) for ln in text.splitlines() if ln.strip()]
    flat = "\n".join(lines)
    for k, pat in HEADER.items():
        m = re.search(pat, flat, re.I)
        if m:
            ex.header[k] = m.group(1)

    section = None
    for ln in lines:
        head = ln.upper()
        for pat, name in SECTIONS:
            if pat.search(head) and not re.search(AMOUNT + r"( \*)?$", ln):
                section = name
                break
        else:
            m = READING.search(_rejoin(ln)) if "Meter" in ln else None
            if m and section in ("electricity", "water"):
                ex.readings[section] = {"meter": m.group(1), "previous": num(m.group(2)), "current": num(m.group(3)),
                                        "usage": num(m.group(4)), "reading_type": m.group(6)}
                continue
            for key, label in (("subtotal", r"Subtotal"), ("vat", r"VAT @"), ("total", r"(?:TOTAL DUE|AMOUNT DUE)")):
                m = re.search(label + r".*?(" + AMOUNT + r")\s*$", ln, re.I)
                if m:
                    setattr(ex, key, num(m.group(1)))
                    break
            else:
                if section is None:
                    continue
                item = _line(ln, section)
                if item:
                    ex.lines.append(item)
    _validate(ex)
    return ex


def _rejoin(ln: str) -> str:
    """OCR sometimes splits a digit off a number ("760 81 1.0"); thousands groups always have three digits."""
    def fix(m: re.Match) -> str:
        parts = m.group(0).split(" ")
        groups = [p.split(".")[0] for p in parts[1:]]
        return m.group(0) if all(len(g) == 3 for g in groups) else "".join(parts)
    return re.sub(r"\d+(?: \d+)+(?:\.\d+)?", fix, ln)


def _line(ln: str, section: str) -> dict | None:
    m = re.match(rf"^(?P<desc>.*?[A-Za-z)%].*?)\s+(?:(?P<qty>{NUM}) (?P<unit>kWh|kl|month)\s+)?(?P<rate>\d+\.\d{{2,6}}\s+)?(?P<amt>{AMOUNT})(?P<novat> ?\*)?$", ln)
    if not m:
        return None
    desc = m.group("desc").strip()
    code = None
    for pat, c in CODES:
        mm = pat.search(desc)
        if mm:
            code = c.format(mm.group(1)) if "{}" in c else c
            break
    if code is None:
        return None
    return {"service": section, "code": code, "description": desc,
            "quantity": num(m.group("qty")) if m.group("qty") else None, "unit": m.group("unit"),
            "rate": float(m.group("rate")) if m.group("rate") else None,
            "amount": num(m.group("amt")), "vatable": not m.group("novat")}


def _validate(ex: Extracted):
    ex.checks["header"] = all(k in ex.header for k in HEADER)
    ex.checks["readings"] = all(
        k in ex.readings and abs(ex.readings[k]["current"] - ex.readings[k]["previous"] - ex.readings[k]["usage"]) < 0.11
        for k in ("electricity", "water"))
    bad = []
    for ln in ex.lines:
        q, r, a = ln["quantity"], ln["rate"], ln["amount"]
        if q is not None and r is not None and abs(q * r - a) > 0.02 + 1e-4 * a and abs(q * 1000 * r - a) <= 0.02 + 1e-4 * a:
            ln["quantity"] = q * 1000                      # "1 000" read as "1.000"
            ex.issues.append(f"repaired quantity on {ln['description']} using the bill's own arithmetic")
        if ln["quantity"] is not None and ln["rate"] is not None and abs(ln["quantity"] * ln["rate"] - ln["amount"]) > 0.02 + 1e-4 * ln["amount"]:
            bad.append(ln["description"])
    ex.checks["line_arithmetic"] = not bad
    if bad:
        ex.issues.append(f"quantity x rate does not match the amount on: {', '.join(bad)}")
    ex.checks["subtotal"] = ex.subtotal is not None and abs(sum(ln["amount"] for ln in ex.lines) - ex.subtotal) < 0.05
    if not ex.checks["subtotal"]:
        ex.issues.append("the lines read do not add up to the printed subtotal")
    ex.checks["totals_read"] = ex.vat is not None and ex.total is not None


def extract(path: Path) -> Extracted:
    text, method = pdf_text(path)
    return parse(text, source=path.name, method=method)
