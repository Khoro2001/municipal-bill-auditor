-- Business views: what the dashboard and Power BI read

CREATE OR REPLACE VIEW mart.bill_overview AS
SELECT b.bill_id, b.property_id, p.name AS property_name, p.suburb, p.use, b.municipality,
       date_trunc('month', b.period_from)::date AS month, b.total, a.expected_total, a.overcharge, a.status,
       b.elec_reading, b.read_method, b.needs_review,
       (SELECT string_agg(DISTINCT f.error_type, ', ' ORDER BY f.error_type) FROM core.finding f WHERE f.bill_id = b.bill_id) AS error_types
FROM core.bill b
LEFT JOIN core.property p USING (property_id)
LEFT JOIN core.bill_audit a USING (bill_id);

CREATE OR REPLACE VIEW mart.overcharge_by_month AS
SELECT month, municipality,
       count(*) AS bills,
       count(*) FILTER (WHERE status = 'overcharged') AS bills_wrong,
       round(sum(total), 2) AS billed,
       round(sum(overcharge), 2) AS overcharge,
       round(100.0 * sum(overcharge) / nullif(sum(total), 0), 2) AS overcharge_pct
FROM mart.bill_overview
GROUP BY month, municipality;

CREATE OR REPLACE VIEW mart.overcharge_by_type AS
SELECT f.error_type, min(f.title) AS title, b.municipality,
       count(DISTINCT f.bill_id) AS bills, count(DISTINCT b.property_id) AS properties,
       round(sum(f.impact), 2) AS impact
FROM core.finding f JOIN core.bill b USING (bill_id)
GROUP BY f.error_type, b.municipality;

CREATE OR REPLACE VIEW mart.property_scorecard AS
SELECT p.property_id, p.name, p.municipality, p.suburb, p.use,
       count(b.bill_id) AS bills,
       count(b.bill_id) FILTER (WHERE a.status = 'overcharged') AS bills_wrong,
       round(coalesce(sum(b.total), 0), 2) AS billed,
       round(coalesce(sum(a.overcharge), 0), 2) AS overcharge,
       coalesce((SELECT round(sum(value), 2) FROM core.advisory v WHERE v.property_id = p.property_id), 0) AS advisory_savings,
       (SELECT count(*) FROM core.dispute d WHERE d.property_id = p.property_id
          AND d.status IN ('drafted', 'lodged', 'acknowledged', 'escalated')) AS disputes_open,
       coalesce((SELECT round(sum(d.credited), 2) FROM core.dispute d WHERE d.property_id = p.property_id), 0) AS credited
FROM core.property p
LEFT JOIN core.bill b USING (property_id)
LEFT JOIN core.bill_audit a USING (bill_id)
GROUP BY p.property_id;

CREATE OR REPLACE VIEW mart.dispute_pipeline AS
SELECT d.*, p.name AS property_name,
       CASE WHEN d.resolved_on IS NULL AND d.lodged_on IS NOT NULL THEN current_date - d.lodged_on END AS days_open
FROM core.dispute d JOIN core.property p USING (property_id);

CREATE OR REPLACE VIEW mart.findings AS
SELECT f.bill_id, b.property_id, p.name AS property_name, b.municipality,
       date_trunc('month', b.period_from)::date AS month, f.error_type, f.title, f.detail, f.impact
FROM core.finding f JOIN core.bill b USING (bill_id) JOIN core.property p USING (property_id);

CREATE OR REPLACE VIEW mart.advisories AS
SELECT v.*, p.name AS property_name, p.municipality FROM core.advisory v JOIN core.property p USING (property_id);

CREATE OR REPLACE VIEW mart.review_queue AS
SELECT bill_id, municipality, read_method, read_confidence, account_no, total
FROM core.bill WHERE needs_review;
