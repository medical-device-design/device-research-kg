"""Independent audit of the hc_incidents graph against a fresh download of the Health Canada extract.

Health Canada has no per-record API, so the extract is downloaded again into a NEW, empty folder under the
work dir, unpacked (only the *.dsv tables, by base name) and read with pandas here (no repo code).

1. Whether Health Canada published a newer extract than the one built (sha256, Last-Modified, ETag,
   folder date vs the graph's dataset description and the source cursor).
2. 300 seeded incidents: every kept field compared with the graph (dates, type + flags, severity, region,
   mandatory days, every device row, every company role, every code assignment by type).
3. Whole-table aggregates: incidents per receipt year, per severity, per incident type, device rows per
   risk class; totals of devices, companies, roles and code assignments; dates the graph holds that are
   not plausible calendar dates.
The extract stays on the VM; nothing is uploaded anywhere.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import zipfile
from collections import Counter, defaultdict
from pathlib import Path

import compare as C
from auditlib import (
    DEFAULT_SEED,
    DRKG_ROOT,
    Http,
    Sparql,
    Tallies,
    loaded_runs,
    log,
    seeded_sample,
    utc_now,
    values_clause,
    write_json,
)
from graphutil import describe, local, many, one

HCI = "https://bmedesign.org/hc-device-incidents-kg/ns/"
ID = "https://bmedesign.org/hc-device-incidents-kg/id/"
PREFIXES = f"PREFIX hci: <{HCI}>\nPREFIX core: <https://bmedesign.org/core/ns/>\n"
EXTRACT_URL = "https://hpr-rps.hres.ca/files/extract.zip"
TABLES = (
    "INCIDENT",
    "INCIDENT_DEVICE",
    "INCIDENT_COMPANY",
    "INCIDENT_PATIENT_DEVICE_CODE",
    "PATIENT_DEVICE_CODE_TABLE",
    "PREF_NAME_CODE_TABLE",
)
SAMPLE_N = 300


# ------------------------------------------------------------------------------------------- download / read
def fresh_download(work: Path) -> dict:
    """Download into a new empty folder; extract only the .dsv tables (by base name, no paths)."""
    stamp = utc_now().replace(":", "").replace("-", "")
    d = work / f"hc-raw-{stamp}"
    d.mkdir(parents=True, exist_ok=False)
    http = Http(min_interval=1.0, timeout=600)
    r = http.get(EXTRACT_URL, stream=True)
    r.raise_for_status()
    zpath = d / "extract.zip"
    h = hashlib.sha256()
    with open(zpath, "wb") as fh:
        for chunk in r.iter_content(1 << 20):
            fh.write(chunk)
            h.update(chunk)
    info = {
        "dir": str(d),
        "url": EXTRACT_URL,
        "sha256": h.hexdigest(),
        "bytes": zpath.stat().st_size,
        "last_modified": r.headers.get("Last-Modified"),
        "etag": r.headers.get("ETag"),
        "downloaded_at": utc_now(),
    }
    tables = d / "tables"
    tables.mkdir()
    folder_dates = set()
    with zipfile.ZipFile(zpath) as z:
        for m in z.infolist():
            base = Path(m.filename).name
            fd = re.search(r"(\d{4}-\d{2}-\d{2}) extract", m.filename)
            if fd:
                folder_dates.add(fd.group(1))
            if base.endswith(".dsv") and base[:-4] in TABLES and not m.is_dir():
                with z.open(m) as src, open(tables / base, "wb") as dst:
                    dst.write(src.read())
    info["extract_folder_dates"] = sorted(folder_dates)
    info["tables_dir"] = str(tables)
    return info


def read_tables(tables: Path) -> dict:
    import pandas as pd

    out = {}
    for t in TABLES:
        out[t] = pd.read_csv(
            tables / f"{t}.dsv",
            sep="|",
            dtype=str,
            keep_default_na=False,
            encoding="utf-8-sig",
            quotechar='"',
        )
    return out


def line_counts(tables: Path) -> dict:
    """Data lines per file with plain byte counting (a second, pandas-free reading)."""
    out = {}
    for t in TABLES:
        with open(tables / f"{t}.dsv", "rb") as fh:
            out[t] = sum(1 for _ in fh) - 1
    return out


# ------------------------------------------------------------------------------------------- expectations
def plausible_date(v: str, latest: str) -> str | None:
    d = C.iso_date_or_none(v)
    if d is None or d < "1900-01-01" or d > latest:
        return None
    return d


def expected_incident(row: dict, latest: str) -> dict:
    t = C.HC_TYPES.get(C.norm_ws(row["INCIDENT_TYPE_E"]).lower())
    return {
        "receipt_date": C.iso_date_or_none(row["RECEIPT_DT"]),
        "awareness_date": plausible_date(row["INC_AWARE_DT"], latest),
        "awareness_raw": row["INC_AWARE_DT"],
        "incident_date": plausible_date(row["INCIDENT_DT"], latest),
        "incident_raw": row["INCIDENT_DT"],
        "type": t[0] if t else "?" + row["INCIDENT_TYPE_E"],
        "flags": dict(
            zip(
                ("mandatory", "voluntary", "recallLinked", "batchForeign", "summaryReport"),
                t[1:],
                strict=True,
            )
        )
        if t
        else {},
        "severity": C.HC_SEVERITY.get(C.norm_ws(row["HAZARD_SEVERITY_CODE_E"]).upper()),
        "region": C.norm_ws(row["SOURCE_OF_RECALL_E"]) or None,
        "mandatory_days": C.hc_int_or_none(row["MANDATORY_RPT"]),
    }


# ------------------------------------------------------------------------------------------- per-record compare
def compare_sample(sp: Sparql, T: dict, ids: list[str], latest: str) -> Tallies:
    inc = T["INCIDENT"].set_index("INCIDENT_ID")
    dev = T["INCIDENT_DEVICE"]
    com = T["INCIDENT_COMPANY"]
    pdc = T["INCIDENT_PATIENT_DEVICE_CODE"]
    ctab = dict(
        zip(
            T["PATIENT_DEVICE_CODE_TABLE"]["PATIENT_DEV_CD"],
            T["PATIENT_DEVICE_CODE_TABLE"]["CODE_TYPE_E"],
            strict=True,
        )
    )
    # company label = most frequent name per company id over the whole table (D10), computed here
    name_counts = com.groupby(["COMPANY_ID", "COMPANY_NAME"]).size().reset_index(name="n")
    best_name = {}
    for cid, grp in name_counts.groupby("COMPANY_ID"):
        top = grp["n"].max()
        best_name[cid] = set(grp.loc[grp["n"] == top, "COMPANY_NAME"].map(C.norm_ws))
    sel = set(ids)
    dev_s, com_s, pdc_s = (
        dev[dev.INCIDENT_ID.isin(sel)],
        com[com.INCIDENT_ID.isin(sel)],
        pdc[pdc.INCIDENT_ID.isin(sel)],
    )

    inc_iris = [f"{ID}incident/{i}" for i in ids]
    g_inc = describe(sp, inc_iris)
    # nodes pointing at the incidents (devices, roles)
    q = PREFIXES + "SELECT ?s ?i WHERE { " + values_clause("i", inc_iris, iri=True) + " ?s hci:incident ?i }"
    sub = defaultdict(list)
    for r in sp.select(q):
        sub[r["i"]].append(r["s"])
    g_sub = describe(sp, [s for v in sub.values() for s in v])
    companies = {o for n in g_sub.values() for o in n.get("company", [])}
    g_comp = describe(sp, sorted(companies))

    t = Tallies()
    for iid in ids:
        iri = f"{ID}incident/{iid}"
        g = g_inc.get(iri) or {}
        t.add("present_in_graph", bool(g.get("type")), incident=iid)
        if not g.get("type"):
            continue
        e = expected_incident(inc.loc[iid].to_dict(), latest)

        def chk(field, exp, got, iid=iid, **extra):
            if exp in (None, "") and got in (None, ""):
                t.add(field, None)
            else:
                t.add(field, exp == got, incident=iid, raw=exp, graph=got, **extra)

        chk("receipt_date", e["receipt_date"], one(g, "receiptDate"))
        chk("receipt_year", (e["receipt_date"] or "")[:4] or None, (one(g, "receiptYear") or "")[:4] or None)
        chk("awareness_date", e["awareness_date"], one(g, "awarenessDate"), raw_value=e["awareness_raw"])
        chk("incident_date", e["incident_date"], one(g, "incidentDate"), raw_value=e["incident_raw"])
        chk("incident_type", e["type"], local(one(g, "incidentType")))
        for f, v in e["flags"].items():
            gv = one(g, f)
            chk(f"flag_{f}", v, None if gv is None else gv == "true")
        chk("hazard_severity", e["severity"], local(one(g, "hazardSeverity")))
        chk("region_of_occurrence", e["region"], one(g, "regionOfOccurrence"))
        gd = one(g, "mandatoryReportDays")
        chk("mandatory_report_days", e["mandatory_days"], int(gd) if gd else None)
        # code assignments by type
        raw_codes = defaultdict(set)
        for c in pdc_s.loc[pdc_s.INCIDENT_ID == iid, "PATIENT_DEV_CD"]:
            raw_codes[C.HC_CODE_TYPES.get(ctab.get(c, ""), "unspecifiedCode")].add(c)
        for prop in sorted(set(C.HC_CODE_TYPES.values())):
            gcodes = {x.rsplit("/", 1)[-1] for x in many(g, prop)}
            chk(f"codes_{prop}", sorted(raw_codes.get(prop, set())), sorted(gcodes))
        # devices
        rows = dev_s[dev_s.INCIDENT_ID == iid]
        g_devs = {}
        g_roles = {}
        for s in sub.get(iri, []):
            n = g_sub.get(s, {})
            ty = local(one(n, "type"))
            if ty == "IncidentDevice":
                g_devs[(one(n, "device") or "").rsplit("/", 1)[-1]] = n
            elif ty == "IncidentCompanyRole":
                g_roles[(one(n, "company") or "").rsplit("/", 1)[-1]] = n
        chk("device_ids", sorted(set(rows.DEVICE_ID)), sorted(g_devs))
        for _, r in rows.drop_duplicates("DEVICE_ID").iterrows():
            n = g_devs.get(r.DEVICE_ID)
            if n is None:
                continue
            tag = f"{iid}|{r.DEVICE_ID}"
            rc = C.hc_int_or_none(r.RISK_CLASSIFICATION)
            for fld, exp, got in (
                ("device_trade_name", C.norm_ws(r.TRADE_NAME) or None, one(n, "tradeName")),
                (
                    "device_pref_name_code",
                    C.norm_ws(r.PREF_NAME_CODE).upper() or None,
                    (one(n, "prefNameCode") or "").rsplit("/", 1)[-1].upper() or None,
                ),
                (
                    "device_risk_class_recorded",
                    rc,
                    int(one(n, "riskClassRecorded")) if one(n, "riskClassRecorded") else None,
                ),
                (
                    "device_risk_class",
                    rc if rc in (1, 2, 3, 4) else None,
                    int(one(n, "riskClass")) if one(n, "riskClass") else None,
                ),
                ("device_usage_specialty", C.norm_ws(r.USAGE_CODE_TERM_E) or None, one(n, "usageSpecialty")),
            ):
                if exp in (None, "") and got in (None, ""):
                    t.add(fld, None)
                else:
                    t.add(fld, exp == got, incident_device=tag, raw=exp, graph=got)
        # companies
        crow = com_s[com_s.INCIDENT_ID == iid]
        chk("company_ids", sorted(set(crow.COMPANY_ID)), sorted(g_roles))
        raw_manu = set()
        for _, r in crow.iterrows():
            roles = C.hc_roles(r.ROLE_E)
            if "RoleManufacturer" in roles:
                raw_manu.add(r.COMPANY_ID)
            n = g_roles.get(r.COMPANY_ID)
            if n is None:
                continue
            tag = f"{iid}|{r.COMPANY_ID}"
            g_role = sorted(local(x) for x in many(n, "role"))
            same_pair = crow[crow.COMPANY_ID == r.COMPANY_ID]
            if len(same_pair) > 1:  # several rows for one pair are merged into one node (D10)
                roles = sorted({x for v in same_pair.ROLE_E for x in C.hc_roles(v)})
            t.add("company_roles", roles == g_role, incident_company=tag, raw=roles, graph=g_role)
            sub_raw = (same_pair.SUBMITTER_FLAG_E.str.strip().str.lower() == "yes").any()
            gs = one(n, "submitter")
            t.add(
                "company_submitter",
                (gs == "true") == bool(sub_raw),
                incident_company=tag,
                raw=bool(sub_raw),
                graph=gs,
            )
            comp = g_comp.get(f"{ID}company/{r.COMPANY_ID}") or {}
            label = C.norm_ws(one(comp, "label"))
            exp_names = best_name.get(r.COMPANY_ID, set())
            ok = label in exp_names or (label == "(name not given)" and exp_names <= {""})
            t.add(
                "company_label_is_most_frequent_name",
                ok,
                company=r.COMPANY_ID,
                raw=sorted(exp_names),
                graph=label,
            )
        g_manu = sorted(x.rsplit("/", 1)[-1] for x in many(g, "manufacturer"))
        chk("manufacturer_shortcut", sorted(raw_manu), g_manu)
    return t


# ------------------------------------------------------------------------------------------- aggregates
def aggregates(sp: Sparql, T: dict, latest: str) -> dict:
    inc, dev, com, pdc = (
        T["INCIDENT"],
        T["INCIDENT_DEVICE"],
        T["INCIDENT_COMPANY"],
        T["INCIDENT_PATIENT_DEVICE_CODE"],
    )
    ctab = dict(
        zip(
            T["PATIENT_DEVICE_CODE_TABLE"]["PATIENT_DEV_CD"],
            T["PATIENT_DEVICE_CODE_TABLE"]["CODE_TYPE_E"],
            strict=True,
        )
    )
    t = Tallies()
    res = {}

    def cmp_table(name, raw: dict, graph: dict):
        keys = sorted(set(raw) | set(graph), key=str)
        diffs = {
            str(k): {"raw": raw.get(k, 0), "graph": graph.get(k, 0)}
            for k in keys
            if raw.get(k, 0) != graph.get(k, 0)
        }
        res[name] = {
            "raw": {str(k): raw[k] for k in sorted(raw, key=str)},
            "graph": {str(k): graph[k] for k in sorted(graph, key=str)},
            "differences": diffs,
        }
        for k in keys:
            t.add(
                name, raw.get(k, 0) == graph.get(k, 0), key=str(k), raw=raw.get(k, 0), graph=graph.get(k, 0)
            )

    raw_year = Counter(inc.RECEIPT_DT.str[:4])
    g_year = {
        r["y"][:4]: int(r["n"])
        for r in sp.select(
            PREFIXES
            + "SELECT ?y (COUNT(?i) AS ?n) WHERE { ?i a hci:Incident ; hci:receiptYear ?y } GROUP BY ?y"
        )
    }
    cmp_table("incidents_per_receipt_year", dict(raw_year), g_year)

    raw_sev = Counter(
        C.HC_SEVERITY.get(C.norm_ws(v).upper(), "(blank)" if not C.norm_ws(v) else "?" + v)
        for v in inc.HAZARD_SEVERITY_CODE_E
    )
    g_sev = {
        local(r["s"]): int(r["n"])
        for r in sp.select(
            PREFIXES
            + "SELECT ?s (COUNT(?i) AS ?n) WHERE { ?i a hci:Incident ; hci:hazardSeverity ?s } GROUP BY ?s"
        )
    }
    g_sev["(blank)"] = int(
        sp.select(
            PREFIXES
            + "SELECT (COUNT(?i) AS ?n) WHERE { ?i a hci:Incident FILTER NOT EXISTS { ?i hci:hazardSeverity ?s } }"
        )[0]["n"]
    )
    cmp_table("incidents_per_severity", dict(raw_sev), g_sev)

    raw_type = Counter((C.HC_TYPES.get(C.norm_ws(v).lower()) or ("?" + v,))[0] for v in inc.INCIDENT_TYPE_E)
    g_type = {
        local(r["t"]): int(r["n"])
        for r in sp.select(
            PREFIXES
            + "SELECT ?t (COUNT(?i) AS ?n) WHERE { ?i a hci:Incident ; hci:incidentType ?t } GROUP BY ?t"
        )
    }
    cmp_table("incidents_per_type", dict(raw_type), g_type)

    pairs = dev.drop_duplicates(["INCIDENT_ID", "DEVICE_ID"])
    raw_rc = Counter(pairs.RISK_CLASSIFICATION.str.strip())
    g_rc = {
        r["c"]: int(r["n"])
        for r in sp.select(
            PREFIXES
            + "SELECT ?c (COUNT(?d) AS ?n) WHERE { ?d a hci:IncidentDevice ; hci:riskClassRecorded ?c } GROUP BY ?c"
        )
    }
    cmp_table("incident_devices_per_risk_class", dict(raw_rc), g_rc)
    # incidents per (receipt year x severity) — catches compensating errors the marginals would hide
    ys = Counter(
        zip(
            inc.RECEIPT_DT.str[:4],
            (C.HC_SEVERITY.get(C.norm_ws(v).upper(), "(blank)") for v in inc.HAZARD_SEVERITY_CODE_E),
            strict=True,
        )
    )
    g_ys = {
        (r["y"][:4], local(r["s"])): int(r["n"])
        for r in sp.select(
            PREFIXES
            + "SELECT ?y ?s (COUNT(?i) AS ?n) WHERE { ?i a hci:Incident ; hci:receiptYear ?y ; hci:hazardSeverity ?s } GROUP BY ?y ?s"
        )
    }
    cmp_table("incidents_per_year_and_severity", {k: v for k, v in ys.items() if k[1] != "(blank)"}, g_ys)

    def gcount(q):
        return int(sp.select(PREFIXES + q)[0]["n"])

    raw_codes = Counter()
    for c in pdc.drop_duplicates().PATIENT_DEV_CD:
        raw_codes[C.HC_CODE_TYPES.get(ctab.get(c, ""), "unspecifiedCode")] += 1
    totals_raw = {
        "incidents": inc.INCIDENT_ID.nunique(),
        "incident_device_pairs": len(pairs),
        "devices": dev.DEVICE_ID.nunique(),
        "incident_company_pairs": len(com.drop_duplicates(["INCIDENT_ID", "COMPANY_ID"])),
        "companies": com.COMPANY_ID.nunique(),
        **{f"code_assignments_{k}": v for k, v in raw_codes.items()},
    }
    totals_graph = {
        "incidents": gcount("SELECT (COUNT(?i) AS ?n) WHERE { ?i a hci:Incident }"),
        "incident_device_pairs": gcount("SELECT (COUNT(?i) AS ?n) WHERE { ?i a hci:IncidentDevice }"),
        "devices": gcount("SELECT (COUNT(?i) AS ?n) WHERE { ?i a hci:Device }"),
        "incident_company_pairs": gcount("SELECT (COUNT(?i) AS ?n) WHERE { ?i a hci:IncidentCompanyRole }"),
        "companies": gcount("SELECT (COUNT(?i) AS ?n) WHERE { ?i a hci:Company }"),
    }
    for prop in sorted(set(C.HC_CODE_TYPES.values())):
        totals_graph[f"code_assignments_{prop}"] = gcount(
            f"SELECT (COUNT(*) AS ?n) WHERE {{ ?i a hci:Incident ; hci:{prop} ?c }}"
        )
    cmp_table("totals", totals_raw, totals_graph)

    # dates in the graph that are not plausible (before 1900 or after the extract's last receipt date)
    bad = sp.select(
        PREFIXES
        + f"""SELECT ?p (COUNT(*) AS ?n) (MIN(?d) AS ?min) (MAX(?d) AS ?max) WHERE {{
        VALUES ?p {{ hci:receiptDate hci:awarenessDate hci:incidentDate }}
        ?i ?p ?d FILTER(STR(?d) < "1900-01-01" || STR(?d) > "{latest}") }} GROUP BY ?p"""
    )
    implausible = {local(r["p"]): {"count": int(r["n"]), "min": r["min"], "max": r["max"]} for r in bad}
    ids = sp.select(
        PREFIXES
        + f"""SELECT ?rid ?p ?d WHERE {{
        VALUES ?p {{ hci:receiptDate hci:awarenessDate hci:incidentDate }}
        ?i ?p ?d ; core:sourceRecordId ?rid FILTER(STR(?d) < "1900-01-01" || STR(?d) > "{latest}") }} ORDER BY ?rid LIMIT 100"""
    )
    res["implausible_dates_in_graph"] = {
        "by_property": implausible,
        "records": [{"incident": r["rid"], "property": local(r["p"]), "value": r["d"]} for r in ids],
        "latest_receipt_date_in_extract": latest,
    }
    t.add("no_implausible_dates_in_graph", not implausible, detail=implausible)
    # raw-side quirks
    dups = dev[dev.duplicated(["INCIDENT_ID", "DEVICE_ID"], keep=False)]
    differing = 0
    for _, grp in dups.groupby(["INCIDENT_ID", "DEVICE_ID"]):
        if len(grp.drop_duplicates()) > 1:
            differing += 1
    res["duplicate_incident_device_rows"] = {
        "rows": len(dups),
        "pairs": int(dups.groupby(["INCIDENT_ID", "DEVICE_ID"]).ngroups),
        "pairs_whose_rows_differ": differing,
    }
    res["fields"] = t.summary()
    return res


def run(args) -> dict:
    work = Path(args.work_dir)
    sp = Sparql(f"{args.endpoint_base}/hc_incidents/sparql")
    out = {"source": "hc_incidents", "started": utc_now(), "seed": args.seed}
    run_id = loaded_runs().get("hc_incidents") or (DRKG_ROOT / "hc_incidents" / "latest").resolve().name
    out["graph_run_id"] = run_id
    log("hc: downloading the extract into a new folder ...")
    dl = fresh_download(work)
    out["download"] = dl
    cursor_p = DRKG_ROOT / "hc_incidents" / "cursor.json"
    cursor = json.loads(cursor_p.read_text()) if cursor_p.exists() else {}
    void = sp.select(
        PREFIXES
        + "SELECT ?d ?sha ?fd WHERE { ?d hci:sourceSha256 ?sha OPTIONAL { ?d hci:extractFolderDate ?fd } } LIMIT 5"
    )
    out["built_extract"] = {"cursor": cursor, "graph_void": void}
    same = dl["sha256"] == cursor.get("sha256")
    out["newer_extract_published"] = not same
    T = read_tables(Path(dl["tables_dir"]))
    lc = line_counts(Path(dl["tables_dir"]))
    out["rows"] = {k: len(v) for k, v in T.items()}
    out["line_counts_minus_header"] = lc
    out["pandas_equals_line_count"] = {k: len(T[k]) == lc[k] for k in TABLES}
    latest = T["INCIDENT"].RECEIPT_DT.max()
    if not same:
        out["newer_extract_note"] = (
            "Health Canada published a different extract after the build: differences below are expected "
            "and are reported as 'changed upstream', not defects."
        )
        g_n = int(sp.select(PREFIXES + "SELECT (COUNT(?i) AS ?n) WHERE { ?i a hci:Incident }")[0]["n"])
        out["new_incident_count"] = len(T["INCIDENT"]) - g_n
    ids = seeded_sample(list(T["INCIDENT"].INCIDENT_ID), SAMPLE_N, args.seed, salt="hc")
    out["sample_size"] = len(ids)
    log("hc: comparing sampled incidents ...")
    out["fields"] = compare_sample(sp, T, ids, latest).summary()
    log("hc: whole-table aggregates ...")
    out["aggregates"] = aggregates(sp, T, latest)
    out["finished"] = utc_now()
    return out


def main(argv=None) -> dict:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--work-dir", required=True)
    ap.add_argument("--endpoint-base", default="http://localhost:3040")
    ap.add_argument("--seed", type=int, default=DEFAULT_SEED)
    ap.add_argument("--refresh", action="store_true")
    args = ap.parse_args(argv)
    res = run(args)
    write_json(Path(args.work_dir) / "results" / "hc_incidents.json", res)
    return res


if __name__ == "__main__":
    main()
