"""Generate the Power BI Project (PBIP) for the municipal bill audit.

Report-as-code: this script writes the semantic model (TMDL) and the report (PBIR JSON) so the
whole Power BI report lives in Git as readable text. The model reads the warehouse marts that the
monthly audit exports to data/.
"""
from __future__ import annotations

import json
import shutil
import uuid
from pathlib import Path

NAME = "MunicipalBillAudit"
ROOT = Path(__file__).resolve().parent
REPORT = ROOT / f"{NAME}.Report"
MODEL = ROOT / f"{NAME}.SemanticModel"
RAW = "https://raw.githubusercontent.com/Khoro2001/municipal-bill-auditor/main/data/"
S = "https://developer.microsoft.com/json-schemas/fabric"
NS = uuid.UUID("3a9c1e57-2b4d-4f60-9e18-6c7d8e9f0a1b")


def gid(*parts: str) -> str:
    """Stable GUID so regenerating the project produces no noise in Git diffs."""
    return str(uuid.uuid5(NS, "/".join(parts)))


def write(path: Path, content) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    if not isinstance(content, str):
        content = json.dumps(content, indent=2, ensure_ascii=False)
    path.write_text(content + "\n", encoding="utf-8", newline="\n")


# ---------------------------------------------------------------------------
# Semantic model (TMDL)
# ---------------------------------------------------------------------------
TABLES = {
    "bill_overview": [("bill_id", "string"), ("property_id", "string"), ("property_name", "string"), ("suburb", "string"),
                      ("use", "string"), ("municipality", "string"), ("month", "dateTime"), ("total", "double"),
                      ("expected_total", "double"), ("overcharge", "double"), ("status", "string"), ("elec_reading", "string"),
                      ("read_method", "string"), ("needs_review", "boolean"), ("error_types", "string")],
    "findings": [("bill_id", "string"), ("property_id", "string"), ("property_name", "string"), ("municipality", "string"),
                 ("month", "dateTime"), ("error_type", "string"), ("title", "string"), ("detail", "string"), ("impact", "double")],
    "dispute_pipeline": [("dispute_id", "string"), ("property_id", "string"), ("municipality", "string"), ("account_no", "string"),
                         ("bills", "int64"), ("amount", "double"), ("status", "string"), ("drafted_on", "dateTime"),
                         ("lodged_on", "dateTime"), ("resolved_on", "dateTime"), ("credited", "double"), ("letter_file", "string"),
                         ("property_name", "string"), ("days_open", "int64")],
    "property_scorecard": [("property_id", "string"), ("name", "string"), ("municipality", "string"), ("suburb", "string"),
                           ("use", "string"), ("bills", "int64"), ("bills_wrong", "int64"), ("billed", "double"),
                           ("overcharge", "double"), ("advisory_savings", "double"), ("disputes_open", "int64"), ("credited", "double")],
    "advisories": [("property_id", "string"), ("kind", "string"), ("month", "dateTime"), ("detail", "string"), ("value", "double"),
                   ("property_name", "string"), ("municipality", "string")],
}
PATHS = {t: f"{t}.csv" for t in TABLES}
M_TYPES = {"string": "type text", "int64": "Int64.Type", "double": "type number", "dateTime": "type date", "boolean": "type logical"}
FORMATS = {"total": "R #,0", "expected_total": "R #,0", "overcharge": "R #,0", "impact": "R #,0", "amount": "R #,0",
           "credited": "R #,0", "billed": "R #,0", "advisory_savings": "R #,0", "value": "R #,0", "month": "mmm yyyy"}
SORT_BY = {}
BO, FI, DP, PS, AD = "bill_overview", "findings", "dispute_pipeline", "property_scorecard", "advisories"
MEASURES = {
    BO: [
        ("Bills", "COUNTROWS ( bill_overview )", "#,0"),
        ("Billed", "SUM ( bill_overview[total] )", "R #,0"),
        ("Overcharge", "SUM ( bill_overview[overcharge] )", "R #,0"),
        ("Owed", "[Billed] - [Overcharge]", "R #,0"),
        ("Overcharge %", "DIVIDE ( [Overcharge], [Billed] )", "0.0%"),
        ("Wrong Bills", 'CALCULATE ( COUNTROWS ( bill_overview ), bill_overview[status] = "overcharged" )', "#,0"),
        ("Wrong Bill %", "DIVIDE ( [Wrong Bills], [Bills] )", "0%"),
        ("Bills To Review", "CALCULATE ( COUNTROWS ( bill_overview ), bill_overview[needs_review] = TRUE () )", "#,0"),
        ("Estimated Readings", 'CALCULATE ( COUNTROWS ( bill_overview ), bill_overview[elec_reading] = "E" )', "#,0"),
    ],
    FI: [("Finding Impact", "SUM ( findings[impact] )", "R #,0"), ("Findings", "COUNTROWS ( findings )", "#,0")],
    DP: [("Disputed", "SUM ( dispute_pipeline[amount] )", "R #,0"),
         ("Credited", "SUM ( dispute_pipeline[credited] )", "R #,0"),
         ("Recovery %", "DIVIDE ( [Credited], [Disputed] )", "0%"),
         ("Open Disputes", 'CALCULATE ( COUNTROWS ( dispute_pipeline ), dispute_pipeline[status] IN { "drafted", "lodged", "acknowledged", "escalated" } )', "#,0")],
    AD: [("Other Savings", "SUM ( advisories[value] )", "R #,0")],
}
RELATIONSHIPS = []


def q(name: str) -> str:
    return f"'{name}'" if any(c in name for c in " %()-") else name


def table_tmdl(table: str, cols: list[tuple[str, str]]) -> str:
    t = "\t"
    out = [f"table {table}", f"{t}lineageTag: {gid(table)}", ""]
    for mname, expr, fmt in MEASURES.get(table, []):
        out.append(f"{t}measure {q(mname)} = {expr}")
        if fmt:
            out.append(f"{t*2}formatString: {fmt}")
        out.append(f"{t*2}lineageTag: {gid(table, 'm', mname)}")
        out.append("")
    for col, dtype in cols:
        out.append(f"{t}column {col}")
        out.append(f"{t*2}dataType: {dtype}")
        if col in FORMATS:
            out.append(f"{t*2}formatString: {FORMATS[col]}")
        out.append(f"{t*2}lineageTag: {gid(table, col)}")
        out.append(f"{t*2}summarizeBy: none")
        out.append(f"{t*2}sourceColumn: {col}")
        if (table, col) in SORT_BY:
            out.append(f"{t*2}sortByColumn: {SORT_BY[(table, col)]}")
        out.append("")
        out.append(f"{t*2}annotation SummarizationSetBy = User")
        out.append("")
    names = ", ".join(f'"{c}"' for c, _ in cols)
    types = ", ".join(f'{{"{c}", {M_TYPES[d]}}}' for c, d in cols)
    m = [
        "let",
        f'    Source = Csv.Document(Web.Contents("{RAW}{PATHS[table]}"), [Delimiter = ",", Encoding = 65001, QuoteStyle = QuoteStyle.Csv]),',
        "    Promoted = Table.PromoteHeaders(Source, [PromoteAllScalars = true]),",
        f"    Selected = Table.SelectColumns(Promoted, {{{names}}}, MissingField.UseNull),",
        "    Blanks = Table.ReplaceValue(Selected, \"\", null, Replacer.ReplaceValue, Table.ColumnNames(Selected)),",
        f'    Typed = Table.TransformColumnTypes(Blanks, {{{types}}}, "en-US")',
        "in",
        "    Typed",
    ]
    out.append(f"{t}partition {table} = m")
    out.append(f"{t*2}mode: import")
    out.append(f"{t*2}source =")
    out.extend(f"{t*4}{line}" for line in m)
    out.append("")
    return "\n".join(out)


def build_model() -> None:
    write(MODEL / "definition.pbism", {
        "$schema": f"{S}/item/semanticModel/definitionProperties/1.0.0/schema.json",
        "version": "4.0", "settings": {}})
    write(MODEL / ".platform", {
        "$schema": f"{S}/gitIntegration/platformProperties/2.0.0/schema.json",
        "metadata": {"type": "SemanticModel", "displayName": NAME},
        "config": {"version": "2.0", "logicalId": gid("model")}})
    d = MODEL / "definition"
    write(d / "database.tmdl", "database\n\tcompatibilityLevel: 1567\n")
    refs = "\n".join(f"ref table {t}" for t in TABLES)
    write(d / "model.tmdl",
          "model Model\n\tculture: en-US\n\tdefaultPowerBIDataSourceVersion: powerBI_V3\n"
          "\tsourceQueryCulture: en-US\n\tdataAccessOptions\n\t\tlegacyRedirects\n\t\treturnErrorValuesAsNull\n\n"
          "annotation PBI_QueryOrder = " + json.dumps(list(TABLES)) + "\n\n"
          f"{refs}\n")
    for table, cols in TABLES.items():
        write(d / "tables" / f"{table}.tmdl", table_tmdl(table, cols))
    rels = [f"relationship {gid('rel', f, fc)}\n\tfromColumn: {f}.{fc}\n\ttoColumn: {t}.{tc}\n"
            for f, fc, t, tc in RELATIONSHIPS]
    if rels:
        write(d / "relationships.tmdl", "\n".join(rels))


# ---------------------------------------------------------------------------
# Report (PBIR)
# ---------------------------------------------------------------------------
def lit(v) -> dict:
    if isinstance(v, bool):
        s = "true" if v else "false"
    elif isinstance(v, (int, float)):
        s = f"{v}D"
    else:
        s = "'" + str(v).replace("'", "''") + "'"
    return {"expr": {"Literal": {"Value": s}}}


def col(table: str, column: str) -> dict:
    return {"field": {"Column": {"Expression": {"SourceRef": {"Entity": table}}, "Property": column}},
            "queryRef": f"{table}.{column}", "nativeQueryRef": column}


def measure(table: str, name: str) -> dict:
    return {"field": {"Measure": {"Expression": {"SourceRef": {"Entity": table}}, "Property": name}},
            "queryRef": f"{table}.{name}", "nativeQueryRef": name}


def title(text: str) -> dict:
    return {"title": [{"properties": {"show": lit(True), "text": lit(text)}}]}


def visual(name, vtype, x, y, w, h, roles: dict, heading=None, objects=None, z=0):
    v = {"visualType": vtype,
         "query": {"queryState": {role: {"projections": projs} for role, projs in roles.items()}},
         "drillFilterOtherVisuals": True}
    if objects:
        v["objects"] = objects
    if heading:
        v["visualContainerObjects"] = title(heading)
    return name, {
        "$schema": f"{S}/item/report/definition/visualContainer/1.0.0/schema.json",
        "name": name,
        "position": {"x": x, "y": y, "z": z, "width": w, "height": h, "tabOrder": z},
        "visual": v,
    }


def slicer(name, x, y, w, h, table, column, heading):
    return visual(name, "slicer", x, y, w, h, {"Values": [col(table, column)]}, heading,
                  objects={"data": [{"properties": {"mode": lit("Dropdown")}}]})


def card(name, x, y, w, h, table, m, heading):
    return visual(name, "card", x, y, w, h, {"Values": [measure(table, m)]}, heading)


def colour_rule(table, colour_measure, prop="fill", obj="dataPoint", metadata=None):
    sel = {"data": [{"dataViewWildcard": {"matchingOption": 1}}]}
    if metadata:
        sel["metadata"] = metadata
    return {obj: [{"properties": {prop: {"solid": {"color": {"expr": {"Measure": {
        "Expression": {"SourceRef": {"Entity": table}}, "Property": colour_measure}}}}}}, "selector": sel}]}


PAGES = {
    "overview": ("Overview", [
        slicer("slicerMuni", 20, 16, 200, 64, BO, "municipality", "Municipality"),
        card("cardBilled", 236, 16, 160, 64, BO, "Billed", "Billed"),
        card("cardOver", 412, 16, 160, 64, BO, "Overcharge", "Overcharged"),
        card("cardOverPct", 588, 16, 140, 64, BO, "Overcharge %", "Share of billing"),
        card("cardWrong", 744, 16, 140, 64, BO, "Wrong Bills", "Wrong bills"),
        card("cardCredited", 900, 16, 170, 64, DP, "Credited", "Credited"),
        card("cardOther", 1086, 16, 174, 64, AD, "Other Savings", "Other savings"),
        visual("colMonth", "clusteredColumnChart", 20, 96, 610, 300,
               {"Category": [col(BO, "month")], "Y": [measure(BO, "Owed"), measure(BO, "Overcharge")]}, "Owed and overcharged, by month"),
        visual("barType", "clusteredBarChart", 650, 96, 610, 300,
               {"Category": [col(FI, "title")], "Y": [measure(FI, "Finding Impact")]}, "Overcharge by type of error"),
        visual("tableProps", "tableEx", 20, 412, 1240, 288, {"Values": [
            col(PS, "name"), col(PS, "municipality"), col(PS, "use"), col(PS, "bills_wrong"), col(PS, "billed"),
            col(PS, "overcharge"), col(PS, "advisory_savings"), col(PS, "disputes_open"), col(PS, "credited")]}, "Property scorecard"),
    ]),
    "findings": ("Findings", [
        slicer("slicerType", 20, 16, 300, 64, FI, "title", "Error type"),
        slicer("slicerProp", 336, 16, 300, 64, FI, "property_name", "Property"),
        card("cardFindings", 652, 16, 200, 64, FI, "Findings", "Findings"),
        card("cardImpact", 868, 16, 220, 64, FI, "Finding Impact", "Value"),
        visual("tableFindings", "tableEx", 20, 96, 1240, 604, {"Values": [
            col(FI, "month"), col(FI, "property_name"), col(FI, "municipality"), col(FI, "title"), col(FI, "impact"),
            col(FI, "detail")]}, "Every finding, with the explanation used in the dispute letter"),
    ]),
    "disputes": ("Disputes", [
        card("cardDisputed", 20, 16, 220, 64, DP, "Disputed", "Disputed"),
        card("cardCred", 256, 16, 220, 64, DP, "Credited", "Credited"),
        card("cardRecovery", 492, 16, 200, 64, DP, "Recovery %", "Recovered"),
        card("cardOpen", 708, 16, 200, 64, DP, "Open Disputes", "Open disputes"),
        visual("colStatus", "clusteredColumnChart", 20, 96, 610, 300,
               {"Category": [col(DP, "status")], "Y": [measure(DP, "Disputed")]}, "Disputed amount by status (simulated responses)"),
        visual("tableAdv", "tableEx", 650, 96, 610, 300, {"Values": [
            col(AD, "property_name"), col(AD, "kind"), col(AD, "detail"), col(AD, "value")]}, "Savings that are not billing errors"),
        visual("tableDisputes", "tableEx", 20, 412, 1240, 288, {"Values": [
            col(DP, "dispute_id"), col(DP, "property_name"), col(DP, "amount"), col(DP, "status"), col(DP, "lodged_on"),
            col(DP, "resolved_on"), col(DP, "credited"), col(DP, "days_open")]}, "Dispute tracker"),
    ]),
}


def build_report() -> None:
    write(REPORT / "definition.pbir", {
        "$schema": f"{S}/item/report/definitionProperties/2.0.0/schema.json",
        "version": "4.0", "datasetReference": {"byPath": {"path": f"../{NAME}.SemanticModel"}}})
    write(REPORT / ".platform", {
        "$schema": f"{S}/gitIntegration/platformProperties/2.0.0/schema.json",
        "metadata": {"type": "Report", "displayName": NAME},
        "config": {"version": "2.0", "logicalId": gid("report")}})
    d = REPORT / "definition"
    write(d / "version.json", {"$schema": f"{S}/item/report/definition/versionMetadata/1.0.0/schema.json",
                               "version": "2.0.0"})
    theme = json.loads((ROOT / "theme.json").read_text())
    write(REPORT / "StaticResources" / "RegisteredResources" / "MunicipalBillAudit.json", theme)
    write(REPORT / "StaticResources" / "SharedResources" / "BaseThemes" / "CY24SU10.json",
          {"name": "CY24SU10", "dataColors": theme["dataColors"], "foreground": "#252423",
           "background": "#FFFFFF", "tableAccent": theme["tableAccent"]})
    write(d / "report.json", {
        "$schema": f"{S}/item/report/definition/report/1.0.0/schema.json",
        "themeCollection": {
            "baseTheme": {"name": "CY24SU10", "reportVersionAtImport": "5.61", "type": "SharedResources"},
            "customTheme": {"name": "MunicipalBillAudit.json", "reportVersionAtImport": "5.61",
                            "type": "RegisteredResources"}},
        "layoutOptimization": "None",
        "resourcePackages": [
            {"name": "SharedResources", "type": "SharedResources",
             "items": [{"name": "CY24SU10", "path": "BaseThemes/CY24SU10.json", "type": "BaseTheme"}]},
            {"name": "RegisteredResources", "type": "RegisteredResources",
             "items": [{"name": "MunicipalBillAudit.json", "path": "MunicipalBillAudit.json", "type": "CustomTheme"}]}],
        "settings": {"useStylableVisualContainerHeader": True, "exportDataMode": "AllowSummarized",
                     "defaultDrillFilterOtherVisuals": True, "allowChangeFilterTypes": True,
                     "useEnhancedTooltips": True, "useDefaultAggregateDisplayName": True},
    })
    write(d / "pages" / "pages.json", {"$schema": f"{S}/item/report/definition/pagesMetadata/1.0.0/schema.json",
                                       "pageOrder": list(PAGES), "activePageName": "overview"})
    for page, (display, visuals) in PAGES.items():
        write(d / "pages" / page / "page.json", {
            "$schema": f"{S}/item/report/definition/page/1.0.0/schema.json",
            "name": page, "displayName": display, "displayOption": "FitToPage", "height": 720, "width": 1280})
        for i, (vname, body) in enumerate(visuals):
            body["position"]["z"] = i * 1000
            body["position"]["tabOrder"] = i * 1000
            write(d / "pages" / page / "visuals" / vname / "visual.json", body)


def main() -> None:
    for folder in (REPORT, MODEL):
        if folder.exists():
            shutil.rmtree(folder)
    build_model()
    build_report()
    write(ROOT / f"{NAME}.pbip", {
        "$schema": f"{S}/pbip/pbipProperties/1.0.0/schema.json",
        "version": "1.0",
        "artifacts": [{"report": {"path": f"{NAME}.Report"}}],
        "settings": {"enableAutoRecovery": True}})
    write(ROOT / ".gitignore", "**/.pbi/localSettings.json\n**/.pbi/cache.abf\n")
    print("Power BI project written to", ROOT / f"{NAME}.pbip")


if __name__ == "__main__":
    main()
