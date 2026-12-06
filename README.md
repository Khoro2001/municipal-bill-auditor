# Municipal Bill Auditor

**Checks every municipal bill a business receives against the officially published tariffs and its own meter readings, finds the overcharges, values each one in rand and drafts the dispute, before anyone pays.**

South African businesses lose real money to wrong municipal bills. In November 2026 a court ordered the City of Johannesburg to repay millions to a property owner. The owner had calculated that it was overcharged R1.4 million for electricity and R12.6 million for water and sanitation. The same month, NERSA acknowledged errors in approved municipal electricity tariffs; businesses in Nelson Mandela Bay had been charged 76% more than the cost of supply. Long runs of estimated readings, catch-up bills, wrong tariffs and accounts that keep billing after a sale are reported again and again.

Accounting software pays these bills; it does not check them. This project does what bill-audit consultancies do by hand, automatically and on every bill, for a property company with properties in Johannesburg and Cape Town.

🔗 **Live dashboard:** https://khoro2001.github.io/municipal-bill-auditor/

![Dashboard](docs/images/dashboard_overview.png)

Real outputs from the latest run: [a Johannesburg bill](docs/samples/bill_johannesburg_digital.pdf), [a scanned Cape Town bill](docs/samples/bill_cape_town_scanned.pdf) and [a dispute letter](docs/samples/dispute_letter.pdf).

---

## Who uses it, and how

**The users:** the accounts-payable team at a property management company. They receive one municipal account per property every month, for offices, shops, restaurants, warehouses and medical suites across two cities. The same need exists at retail and restaurant chains, factories, office parks, schools and private hospitals.

**Every month:**
1. The bills arrive as PDFs; some have been printed and scanned along the way.
2. Every bill is read, rebuilt from the published tariffs and checked before payment.
3. The team pays what is actually owed and sends the dispute letters the system has drafted.
4. Each dispute is tracked until the credit appears.

**For a single bill,** the audit API takes an uploaded PDF and answers in seconds: is it right, and if not, by how much and why.

---

## Results of the latest run

Five months of bills (July to November 2026) for 34 properties: **170 bills, R9.10 million billed**. A fifth of the bills arrived as scans.

| Measure | Result |
|---|---|
| **Overcharge found** | **R1.18 million**, 12.9% of everything billed, on 79 bills at 25 of the 34 properties |
| Wrong bills caught | 79 of the 81 that had errors planted in them; the other 2 were scans sent to a person for review, not audited on uncertain numbers |
| Correct bills flagged by mistake | **0** |
| Rand accuracy | R1,177,244 found against R1,179,097 planted. On every bill that was audited, the amount matches to the cent |
| Digital bills read exactly | 130 of 130 |
| Scanned bills read exactly with OCR | 40 of 40. Four were still held for review because one of their self-checks did not pass |
| Misread numbers that were trusted anyway | **0** |
| Other savings found | R45,081: three Cape Town accounts on the wrong small-business tariff, and a water leak on the owner's side of the meter |
| Run time | under a minute for all 170 bills, in GitHub Actions |

Every bill's errors are planted deliberately, so every run can measure the auditor itself. That is how the "found", "missed" and "flagged by mistake" figures above are known exactly.

### Where the money went wrong

| Error | Bills | Overcharge |
|---|---|---|
| Estimated readings far above real use | 20 | R411,589 |
| Charged on a more expensive electricity tariff (Cape Town) | 15 | R306,863 |
| Billed after the property was sold | 5 | R283,630 |
| Billed on another property's meter | 5 | R151,240 |
| Property rates on the wrong valuation | 15 | R53,005 |
| Winter rates charged in summer months | 7 | R9,174 |
| The same charge billed twice | 5 | R8,260 |
| Totals that don't add up | 5 | R5,050 |
| Sanitation for the wrong erf size | 5 | R4,449 |
| Catch-up charged in one month's tariff blocks | 2 | R3,609 |
| VAT charged on property rates | 5 | R3,050 |

---

## How it works

```
 bill PDFs ──► read ──────────────► check the bill ──────► audit ──────────────────────► dispute ───► track
 (digital or  text layer, or OCR     against itself:        rebuild from:                 one letter   drafted → lodged →
  scanned)    (Tesseract) for scans  qty × rate = amount,   • published 2026/27 tariffs   per wrong    acknowledged →
                                     readings add up,       • property register           bill, with   credited / escalated
                                     lines = subtotal       • owner's meter readings      evidence
                                           │                       │
                                   fails → review queue     findings + rand impact ──► PostgreSQL warehouse ──► dashboard · Power BI
```

### 1. The tariffs, from the source
[`seeds/tariffs_2026_27.json`](seeds/tariffs_2026_27.json) holds every 2026/27 rate used, each with a link to the official document it came from:
- **Johannesburg:**
  - City Power's business tariff (≤100 kVA): five inclining blocks with summer and winter rates, service and capacity charges, the 6c/kWh network surcharge and the 2% surcharge;
  - Johannesburg Water's commercial water rate and demand management levy;
  - sanitation by erf size;
  - the business rate in the rand.
- **Cape Town:**
  - Small Power User 1 and 2 electricity tariffs;
  - commercial water with basic charges by meter size;
  - sanitation on 95% of water use;
  - the business rate in the rand.

The tariff engine recalculates every line of a bill from these rates. When a catch-up bill covers several months, it spreads the block sizes over those months; this is exactly where municipalities overcharge.

### 2. Reading the bills
The two cities lay out their accounts differently, and some bills arrive as scans: rasterised, skewed, blurred and speckled.
- **Digital PDFs** are read from their text layer.
- **Scans** are cleaned (speckle removal and thresholding) and read with Tesseract OCR.
- **Common OCR slips are repaired:** letters read as digits, commas and split numbers. The bill's own arithmetic is also used to repair a misread quantity.

Before any number is used, every bill must agree with itself:
- quantity × rate = amount on every line;
- current reading − previous reading = consumption;
- the lines add up to the subtotal.

A bill that fails any check goes to a person instead of being audited.

### 3. The audit
Each bill is matched to the property by account number and rebuilt from three sources: the tariffs, the property register (tariff, erf size, valuation, meter numbers, sale date) and the owner's own meter readings. Specific checks then explain each error in plain language:

| Check | What it catches |
|---|---|
| Sale date vs billing period | Accounts that keep billing the former owner |
| Meter number vs register | Another property's consumption |
| Estimated reading vs the owner's meter | Estimates far above real use |
| Estimated months followed by an actual reading | Catch-up bills charged in a single month's blocks |
| Energy rates vs season and tariff | Winter rates in summer; the wrong tariff (the tariff it matches is named) |
| Sanitation vs erf size | The wrong size band |
| Rates vs valuation roll | The wrong valuation (the implied valuation is stated) |
| VAT base | VAT on property rates |
| Repeated lines | Charges billed twice |
| Subtotal + VAT vs total | Totals that don't add up |

**The overcharge** is the billed total minus a correct bill, including VAT, and each finding gets its own rand impact.

**Advisories** flag savings that are not municipal errors:
- a possible leak, from a spike in the owner's own water readings;
- a cheaper tariff the account qualifies for.

### 4. Disputes
For every wrong bill, a letter to the city's revenue department lists the bill, the correct amount, the disputed amount and the evidence behind each finding. It asks for the account to be corrected and credited, and notes that the undisputed portion is being paid. It also asks that no credit control action be taken on the disputed amounts, citing section 102(2) of the Municipal Systems Act.

The tracker follows each dispute from drafted to credited or escalated. **Municipal responses in the tracker are simulated**, because real response times vary by city and case.

### 5. Warehouse and reporting
PostgreSQL holds the tariff rates with their sources, the property register, the owner's readings, every bill and line as read, the audit and its findings, advisories and disputes. Keys, checks and constraints keep it consistent: a dispute can't credit more than it claims, and a reading can't be negative.

Business views (`mart.*`) cover:
- overcharge by month and by error type;
- a property scorecard;
- the dispute pipeline;
- every finding;
- the review queue.

They feed the dashboard and a Power BI report ([`powerbi/`](powerbi/), PBIP format) with three pages:
- **Overview:** billed, overcharged, wrong bills, credited, other savings, owed vs overcharged by month, overcharge by error type, property scorecard;
- **Findings:** every finding with its explanation, sliced by error type and property;
- **Disputes:** disputed vs credited, status, the tracker, and savings that are not billing errors.

### 6. Automation
GitHub Actions runs the audit on the 6th of every month, after the bills arrive, and on every change. Each run:
1. runs the tests, including OCR on real scans and the whole pipeline on a real PostgreSQL database;
2. builds the warehouse and runs the audit;
3. stops at a **quality gate** if any correct bill is flagged, any misread number is trusted, or any planted error is missed without being sent for review;
4. publishes the results as Khoro2001.

The audit API is containerised, scanned with Trivy for fixable critical and high vulnerabilities, and smoke-tested by auditing a real scanned bill through it.

---

## Tech stack

| Area | Tools |
|---|---|
| Document reading | pdfplumber (text layer), Tesseract OCR with Pillow pre-processing, Poppler (`pdftoppm`) |
| Bill and letter generation | ReportLab (PDF), Pillow (print-and-scan simulation) |
| Audit engine | Python 3.12 (tariff engine, rules, rand impact) |
| Warehouse | PostgreSQL 16 (schemas, keys, check constraints, indexes, `mart` views), psycopg 3 |
| API | FastAPI, Uvicorn (`POST /audit` with a PDF) |
| Reporting | Power BI (PBIP: TMDL semantic model and PBIR report), GitHub Pages dashboard with Chart.js and PapaParse |
| Automation and DevOps | GitHub Actions (monthly schedule, PostgreSQL service, quality gate, artifacts), Docker, Trivy image scan, API smoke test |
| Testing | pytest: tariff maths, PDF and OCR round trips, every error type found, no false alarms, warehouse consistency, API |

---

## Folder structure

```
municipal-bill-auditor/
├── seeds/
│   └── tariffs_2026_27.json        # every 2026/27 rate used, with its official source
├── auditor/
│   ├── tariffs.py                  # tariff engine: what a correct bill line costs
│   ├── portfolio.py                # property register and the owner's meter readings (generated)
│   ├── bills.py                    # municipal bills with planted errors and their ground truth
│   ├── render.py                   # bill PDFs in each city's layout, and print-and-scan copies
│   ├── extract.py                  # text-layer and OCR reading, repair and self-checks
│   ├── audit.py                    # rebuild, checks, findings, rand impact, advisories
│   ├── disputes.py                 # dispute letters and the dispute tracker
│   ├── pipeline.py                 # the monthly run: read → audit → dispute → warehouse → exports → metrics
│   └── api.py                      # audit one uploaded bill
├── sql/
│   ├── 01_schema.sql               # ref, core and mart schemas, tables and constraints
│   └── 02_marts.sql                # business views
├── tests/                          # tariffs, reading (incl. OCR), audit, warehouse and API
├── data/                           # results of the latest run (CSV exports and metrics.json)
├── docs/
│   ├── index.html                  # live dashboard (GitHub Pages)
│   ├── images/                     # dashboard screenshot
│   └── samples/                    # a digital bill, a scanned bill and a dispute letter
├── powerbi/                        # Power BI project (PBIP) and its generator
├── Dockerfile                      # the audit API
└── .github/workflows/audit.yml     # monthly audit, quality gate, container scan and smoke test
```

---

## Honest limits

- **The tariffs are real and the bills are not.** Real municipal bills are private, so the portfolio (Mokoena Property Group is fictional), its readings and its bills are generated from the published tariffs. The errors are planted at known rates, which is what lets every run measure the auditor exactly. The error mix is far denser than a typical portfolio's.
- **Two cities, the main business tariffs.** Johannesburg's business tariff up to 100 kVA, and Cape Town's Small Power User 1 and 2. Large-power time-of-use tariffs, refuse (priced per bin contract) and other municipalities are not covered.
- **An assumption about VAT:** Johannesburg's published water and sanitation figures don't state their VAT basis. They are treated as excluding VAT, like the city's other schedules.
- **Simulated responses:** the dispute tracker's municipal responses are simulated.
- **A business with only municipal readings** can still use most of the checks (rates, VAT, duplicates, arithmetic, tariff and season). It loses the comparison with real use.
