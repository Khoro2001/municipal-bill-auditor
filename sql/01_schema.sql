-- Municipal bill audit warehouse
CREATE SCHEMA IF NOT EXISTS ref;
CREATE SCHEMA IF NOT EXISTS core;
CREATE SCHEMA IF NOT EXISTS mart;

-- Published tariffs, one row per rate, with the official source
CREATE TABLE IF NOT EXISTS ref.tariff_rate (
    municipality  text NOT NULL CHECK (municipality IN ('JHB', 'CPT')),
    service       text NOT NULL,
    tariff        text NOT NULL,
    component     text NOT NULL,
    value         numeric(14,6) NOT NULL,
    unit          text NOT NULL,
    valid_from    date NOT NULL,
    valid_to      date NOT NULL,
    source        text NOT NULL,
    PRIMARY KEY (municipality, service, tariff, component, valid_from),
    CHECK (valid_to > valid_from)
);

-- The owner's property register
CREATE TABLE IF NOT EXISTS core.property (
    property_id     text PRIMARY KEY,
    name            text NOT NULL,
    municipality    text NOT NULL CHECK (municipality IN ('JHB', 'CPT')),
    suburb          text NOT NULL,
    use             text NOT NULL,
    erf_m2          integer NOT NULL CHECK (erf_m2 > 0),
    valuation       bigint NOT NULL CHECK (valuation > 0),
    account_no      text NOT NULL UNIQUE,
    elec_meter      text NOT NULL,
    water_meter     text NOT NULL,
    elec_tariff     text NOT NULL,
    water_meter_mm  integer,
    smart_meter     boolean NOT NULL,
    sold_on         date
);

-- The owner's own meter readings (smart meter or caretaker), monthly use
CREATE TABLE IF NOT EXISTS core.owner_reading (
    property_id  text NOT NULL REFERENCES core.property,
    month        date NOT NULL CHECK (extract(day FROM month) = 1),
    kwh          numeric(12,1) NOT NULL CHECK (kwh >= 0),
    kl           numeric(10,1) NOT NULL CHECK (kl >= 0),
    PRIMARY KEY (property_id, month)
);

-- Bills as read from the PDFs
CREATE TABLE IF NOT EXISTS core.bill (
    bill_id          text PRIMARY KEY,
    property_id      text REFERENCES core.property,
    municipality     text,
    account_no       text,
    period_from      date,
    period_to        date,
    bill_date        date,
    due_date         date,
    elec_meter       text,
    elec_kwh         numeric(12,1),
    elec_reading     char(1) CHECK (elec_reading IN ('A', 'E')),
    water_kl         numeric(10,1),
    subtotal         numeric(14,2),
    vat              numeric(14,2),
    total            numeric(14,2),
    read_method      text NOT NULL CHECK (read_method IN ('text', 'ocr')),
    read_confidence  numeric(4,3) NOT NULL,
    needs_review     boolean NOT NULL,
    loaded_at        timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS bill_property_period ON core.bill (property_id, period_from);

CREATE TABLE IF NOT EXISTS core.bill_line (
    bill_id      text NOT NULL REFERENCES core.bill ON DELETE CASCADE,
    line_no      smallint NOT NULL,
    service      text NOT NULL,
    code         text NOT NULL,
    description  text NOT NULL,
    quantity     numeric(16,3),
    unit         text,
    rate         numeric(14,6),
    amount       numeric(14,2) NOT NULL,
    vatable      boolean NOT NULL,
    PRIMARY KEY (bill_id, line_no)
);

-- The audit result per bill, and each finding
CREATE TABLE IF NOT EXISTS core.bill_audit (
    bill_id         text PRIMARY KEY REFERENCES core.bill ON DELETE CASCADE,
    status          text NOT NULL CHECK (status IN ('ok', 'overcharged', 'needs_review', 'unknown_account')),
    expected_total  numeric(14,2),
    overcharge      numeric(14,2) NOT NULL CHECK (overcharge >= 0),
    audited_at      timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS core.finding (
    bill_id     text NOT NULL REFERENCES core.bill_audit ON DELETE CASCADE,
    finding_no  smallint NOT NULL,
    error_type  text NOT NULL,
    title       text NOT NULL,
    detail      text NOT NULL,
    impact      numeric(14,2) NOT NULL,
    PRIMARY KEY (bill_id, finding_no)
);

-- Savings that are not municipal errors (leaks, cheaper tariffs)
CREATE TABLE IF NOT EXISTS core.advisory (
    property_id  text NOT NULL REFERENCES core.property,
    kind         text NOT NULL,
    month        date NOT NULL,
    detail       text NOT NULL,
    value        numeric(14,2) NOT NULL,
    PRIMARY KEY (property_id, kind, month)
);

-- One dispute per account, covering every overcharged bill on it
CREATE TABLE IF NOT EXISTS core.dispute (
    dispute_id     text PRIMARY KEY,
    property_id    text NOT NULL REFERENCES core.property,
    municipality   text NOT NULL,
    account_no     text NOT NULL,
    bills          integer NOT NULL CHECK (bills > 0),
    amount         numeric(14,2) NOT NULL CHECK (amount > 0),
    status         text NOT NULL CHECK (status IN ('drafted', 'lodged', 'acknowledged', 'credited', 'partly_credited', 'escalated')),
    drafted_on     date NOT NULL,
    lodged_on      date,
    resolved_on    date,
    credited       numeric(14,2) NOT NULL DEFAULT 0 CHECK (credited >= 0),
    letter_file    text NOT NULL,
    CHECK (credited <= amount)
);
