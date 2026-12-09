"""Build eval/reports/independent_audit.{md,json} from the per-source results and the curated findings.

Numbers and mismatch evidence come only from ``<work-dir>/results/*.json`` (written by the audit runs).
The judgement — how each mismatch is classified, which defects matter most, and the validator
weaknesses — lives in ``eval/audit/findings.json`` so it is reviewable in git next to the code.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from auditlib import utc_now, wilson, write_json

HERE = Path(__file__).resolve().parent
MAX_SHOWN = 8
LABEL = {
    "open_payments": "Open Payments (live CMS Open Payments API)",
    "open_payments_gudid": "Open Payments → GUDID links (FRINK + live AccessGUDID)",
    "open_payments_reverse": "Open Payments completeness (live device rows → graph)",
    "device_cyber_cves": "device_cyber CVEs (live NVD API 2.0 + live CISA KEV)",
    "device_cyber_advisories": "device_cyber advisories (cisagov/CSAF, pinned commit and HEAD)",
    "hc_incidents": "hc_incidents incidents (fresh Health Canada extract)",
    "hc_incidents_aggregates": "hc_incidents whole-table aggregates",
    "hub_exports": "Hub exports category_year.csv vs SPARQL (all rows)",
    "claims": "Published numbers (README / EDA / DECISIONS) vs graph now",
}


HC_RECORD_KEYS = {
    "records",
    "incident",
    "incident_id",
    "incident_device",
    "incident_company",
    "examples",
    "trade_name",
    "trade_names",
}


def hc_public(obj):
    """Health Canada data stays on the VM: the published report keeps counts and ranges only, so drop
    record-level keys (incident ids, per-record values) from anything hc_incidents contributes."""
    if isinstance(obj, dict):
        return {k: hc_public(v) for k, v in obj.items() if k not in HC_RECORD_KEYS}
    if isinstance(obj, list):
        return [hc_public(x) for x in obj]
    return obj


def _load(work: Path, name: str):
    p = work / "results" / f"{name}.json"
    return json.loads(p.read_text()) if p.exists() else None


def _classify(source_key: str, field: str, mism: list[dict], rules: dict) -> list[dict]:
    rule = rules.get(f"{source_key}:{field}") or rules.get(f"{source_key}:*") or {}
    out = []
    for m in mism:
        c = dict(m)
        if "classification" not in c or not c["classification"] or c["classification"] == "unknown":
            c["classification"] = rule.get("classification", "unclassified")
        if rule.get("note") and "note" not in c:
            c["note"] = rule["note"]
        out.append(c)
    return out


def collect(work: Path, rules: dict) -> dict:
    groups: dict[str, dict] = {}
    meta: dict[str, dict] = {}

    def add(key, fields, sample_note, extra_meta=None):
        if fields is None:
            return
        g = {}
        for f, s in fields.items():
            s = dict(s)
            s["mismatches"] = _classify(key, f, s.get("mismatches", []), rules)
            g[f] = s
        groups[key] = g
        meta[key] = {"sample": sample_note, **(extra_meta or {})}

    op = _load(work, "open_payments")
    if op:
        add(
            "open_payments",
            op["fields"],
            f"{op['sample_size']} payments, seeded {op['seed']}, "
            f"stratified 5 program years × 4 amount bands × 15",
            {
                k: op.get(k)
                for k in (
                    "graph_payments",
                    "count_reconciliation",
                    "sample_strata",
                    "cms_datasets",
                    "live_duplicate_record_ids",
                    "graph_run_id",
                    "http_stats",
                )
            },
        )
        add(
            "open_payments_reverse",
            op.get("reverse_sample"),
            "100 live device rows at seeded offsets (20 per year)",
        )
        gd = op.get("gudid") or {}
        if gd:
            f = dict(gd.get("fields", {}))
            f.update({f"unresolved:{k}": v for k, v in gd.get("unresolved_fields", {}).items()})
            add(
                "open_payments_gudid",
                f,
                f"{gd.get('sample_size')} of {gd.get('linked_distinct_udi_identifiers')} "
                f"linked UDI identifiers + {gd.get('unresolved_sample_size')} of "
                f"{gd.get('unresolved_usable_distinct_dis')} unresolved usable DIs",
            )
        meta.setdefault("open_payments", {})["predicate_inventory"] = op.get("predicate_inventory", {}).get(
            "flagged_personal_looking"
        )
    priv = _load(work, "open_payments_privacy")
    if priv:
        meta.setdefault("open_payments", {})["privacy_scan"] = {
            k: priv.get(k)
            for k in (
                "device_rows_scanned",
                "distinct_values",
                "lines",
                "literal_lines",
                "hits",
                "raw_read_seconds",
                "scan_seconds",
                "total_seconds",
                "skipped",
            )
        }
    cy = _load(work, "device_cyber")
    if cy:
        c = cy.get("cves", {})
        add(
            "device_cyber_cves",
            c.get("fields"),
            f"all {c.get('audited')} of {c.get('graph_cves')} CVEs",
            {k: c.get(k) for k in ("kev_catalog_version", "kev_live_count", "nvd_http")},
        )
        groups.setdefault("device_cyber_cves", {})
        vi = c.get("vector_agreement_informational")
        if vi:
            meta["device_cyber_cves"]["vector_agreement_informational"] = {
                k: {kk: vv for kk, vv in v.items() if kk != "mismatches"} | {"examples": v["mismatches"][:5]}
                for k, v in vi.items()
            }
        a = cy.get("advisories", {})
        add(
            "device_cyber_advisories",
            a.get("fields"),
            f"all {a.get('graph_advisories')} advisories × 2 commits",
            {
                k: a.get(k)
                for k in (
                    "pinned_commit",
                    "head_commit",
                    "head_equals_pinned",
                    "icsma_files_at_head",
                    "icsma_at_head_not_in_graph",
                    "graph_paths_not_at_head",
                )
            },
        )
    hc = _load(work, "hc_incidents")
    if hc:
        hc = hc_public(hc)
        for s in hc.get("fields", {}).values():  # sampled incidents: per-record values stay on the VM
            s["mismatches"] = [
                {k: v for k, v in m.items() if k not in ("raw", "graph")} for m in s["mismatches"]
            ]
    if hc:
        add(
            "hc_incidents",
            hc["fields"],
            f"{hc['sample_size']} incidents, seeded {hc['seed']}",
            {
                k: hc.get(k)
                for k in (
                    "newer_extract_published",
                    "rows",
                    "pandas_equals_line_count",
                    "new_incident_count",
                    "graph_run_id",
                )
            }
            | {
                "download": {
                    k: hc["download"].get(k)
                    for k in ("sha256", "last_modified", "etag", "extract_folder_dates", "downloaded_at")
                }
            },
        )
        ag = hc["aggregates"]
        add(
            "hc_incidents_aggregates",
            ag["fields"],
            "all 327,430 incidents (whole tables)",
            {
                "implausible_dates_in_graph": ag.get("implausible_dates_in_graph"),
                "duplicate_incident_device_rows": ag.get("duplicate_incident_device_rows"),
            },
        )
    cl = _load(work, "claims")
    if cl:
        add(
            "claims",
            cl["fields"],
            f"{len(cl['claims'])} published numbers + {len(cl['benchmark_gold'])} benchmark gold queries",
        )
        ex = cl.get("hub_exports")
        if ex:
            add(
                "hub_exports",
                ex["fields"],
                "every row of the three category_year.csv files",
                {k: v for k, v in ex.items() if k != "fields"},
            )
    prev = []
    for p in sorted((work / "results_prev").glob("*.json")) if (work / "results_prev").exists() else []:
        d = json.loads(p.read_text())
        parts = {"": d.get("fields", {})}
        for sub in ("cves", "advisories", "aggregates"):
            if isinstance(d.get(sub), dict):
                parts[sub] = d[sub].get("fields", {})
        bad = {
            f"{k}:{f}" if k else f: f"{s['matched']}/{s['compared']}"
            for k, fs in parts.items()
            for f, s in fs.items()
            if s["matched"] != s["compared"]
        }
        prev.append({"file": p.name, "graph_run_id": d.get("graph_run_id"), "fields_not_at_100": bad})
    return {"groups": groups, "meta": meta, "previous_builds": prev}


def _rate(s: dict) -> str:
    if not s["compared"]:
        return "n/a"
    lo, hi = wilson(s["matched"], s["compared"])
    return f"{s['matched']}/{s['compared']} = {100 * s['matched'] / s['compared']:.1f}% [{100 * lo:.1f}–{100 * hi:.1f}]"


def source_summary(data: dict) -> dict:
    """Per check group: fields at 100%, pooled field comparisons, mismatch classes."""
    out = {}
    for key, fields in data["groups"].items():
        compared = sum(s["compared"] for s in fields.values())
        matched = sum(s["matched"] for s in fields.values())
        classes: dict[str, int] = {}
        for s in fields.values():
            for m in s["mismatches"]:
                c = m.get("classification", "unclassified")
                classes[c] = classes.get(c, 0) + 1
        out[key] = {
            "sample": data["meta"].get(key, {}).get("sample", ""),
            "fields": len(fields),
            "fields_perfect": sum(
                1 for s in fields.values() if s["compared"] and s["matched"] == s["compared"]
            ),
            "compared": compared,
            "matched": matched,
            "classes": classes,
        }
    return out


def _diff_view(m: dict) -> dict:
    """Show two long list-valued sides as their differences, so the evidence stays readable."""
    lists = [k for k, v in m.items() if isinstance(v, list)]
    if len(lists) != 2:  # the audit already gave the differences: shorten the full lists
        return {k: (f"<{len(v)} items>" if isinstance(v, list) and len(v) > 20 else v) for k, v in m.items()}
    a, b = lists
    sa, sb = {json.dumps(x, sort_keys=True) for x in m[a]}, {json.dumps(x, sort_keys=True) for x in m[b]}
    out = {k: v for k, v in m.items() if k not in lists}
    out[f"only_in_{a}"] = [json.loads(x) for x in sorted(sa - sb)]
    out[f"only_in_{b}"] = [json.loads(x) for x in sorted(sb - sa)]
    out["common"] = len(sa & sb)
    return out


def _short(v, n=160) -> str:
    s = json.dumps(v, default=str, ensure_ascii=False)
    return s if len(s) <= n else s[: n - 1] + "…"


def render_md(data: dict, findings: dict) -> str:
    L = []
    L.append("# Independent audit of open_payments, device_cyber and hc_incidents")
    L.append("")
    L.append(
        f"Generated {data['generated']} by `python -I eval/audit/run_audit.py` (per-source runs, then `--report`) "
        "on the team VM "
        "(Fuseki :3040, read-only). The audit code imports nothing from `sources/` or `common/`. "
        "Match rates are k/n with a Wilson 95% interval in brackets."
    )
    L.append("")
    for para in findings.get("summary", []):
        L.append(para)
        L.append("")
    L.append("## Per-source summary")
    L.append("")
    L.append("| Check | Sample | Fields at 100% | Field comparisons matched [95% CI] | Mismatches by class |")
    L.append("|---|---|---|---|---|")
    for key, row in source_summary(data).items():
        cls = ", ".join(f"{k} {v}" for k, v in sorted(row["classes"].items())) or "–"
        L.append(
            f"| {LABEL.get(key, key)} | {row['sample']} | {row['fields_perfect']}/{row['fields']} | "
            f"{_rate(row)} | {cls} |"
        )
    L.append("")
    L.append("## Match rates per source and field")
    L.append("")
    for key, fields in data["groups"].items():
        L.append(f"### {LABEL.get(key, key)}")
        L.append("")
        L.append(f"Sample: {data['meta'].get(key, {}).get('sample', '')}")
        L.append("")
        L.append("| Field | matched / compared [95% CI] | n/a | mismatch classes |")
        L.append("|---|---|---|---|")
        for f, s in fields.items():
            classes = {}
            for m in s["mismatches"]:
                c = m.get("classification", "unclassified")
                classes[c] = classes.get(c, 0) + 1
            cls = ", ".join(f"{k} {v}" for k, v in sorted(classes.items())) or "–"
            L.append(f"| `{f}` | {_rate(s)} | {s.get('not_applicable', 0)} | {cls} |")
        L.append("")
        bad = [(f, s) for f, s in fields.items() if s["mismatches"]]
        if bad:
            L.append("<details><summary>Mismatch evidence</summary>")
            L.append("")
            for f, s in bad:
                L.append(
                    f"**`{f}`** ({len(s['mismatches'])}; first {min(MAX_SHOWN, len(s['mismatches']))} shown, "
                    "all in the JSON)"
                )
                L.append("")
                for m in s["mismatches"][:MAX_SHOWN]:
                    L.append(f"- {_short(_diff_view(m), 400)}")
                L.append("")
            L.append("</details>")
            L.append("")
    if data.get("previous_builds"):
        L.append("## Earlier builds audited in this session")
        L.append("")
        L.append(
            "The owners rebuilt and reloaded hc_incidents and device_cyber on :3040 while this audit ran. "
            "The tables above are for the builds loaded at the end; these are the fields that were below "
            "100% on the earlier builds (full results kept in the work directory, `results_prev/`)."
        )
        L.append("")
        for x in data["previous_builds"]:
            L.append(f"- `{x['file']}` (build {x['graph_run_id']}): `{_short(x['fields_not_at_100'], 600)}`")
        L.append("")
    L.append("## Context numbers")
    L.append("")
    for key, meta in data["meta"].items():
        extra = {k: v for k, v in meta.items() if k != "sample" and v not in (None, {}, [])}
        if extra:
            L.append(f"- **{key}**: `{_short(extra, 1500)}`")
    L.append("")
    L.append("## Defects, most serious first")
    L.append("")
    L.append("| # | Severity | Source | Defect | Classification | Evidence |")
    L.append("|---|---|---|---|---|---|")
    for i, d in enumerate(findings.get("defects", []), 1):
        L.append(
            f"| {i} | {d['severity']} | {d['source']} | {d['title']} | {d['classification']} | {d['evidence']} |"
        )
    L.append("")
    for d in findings.get("defects", []):
        if d.get("detail"):
            L.append(f"- **{d['title']}** — {d['detail']}")
    L.append("")
    L.append("## Validation weaknesses (adversarial review of each validate.py)")
    L.append("")
    L.append(findings.get("weakness_intro", ""))
    L.append("")
    L.append("| # | Severity | Source | Weakness | Where | Stronger check | Verified |")
    L.append("|---|---|---|---|---|---|---|")
    for i, w in enumerate(findings.get("validation_weaknesses", []), 1):
        L.append(
            f"| {i} | {w['severity']} | {w['source']} | {w['weakness']} | {w['where']} | {w['stronger_check']} | "
            f"{w.get('verified', '')} |"
        )
    L.append("")
    if findings.get("not_weaknesses"):
        L.append("Checked and **not** a weakness:")
        L.append("")
        for x in findings["not_weaknesses"]:
            L.append(f"- {x}")
        L.append("")
    L.append("## Method and limits")
    L.append("")
    for x in findings.get("method", []):
        L.append(f"- {x}")
    L.append("")
    return "\n".join(L)


def main(argv=None) -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--work-dir", required=True)
    ap.add_argument("--out-dir", required=True)
    ap.add_argument("--findings", default=str(HERE / "findings.json"))
    a = ap.parse_args(argv)
    fp = Path(a.findings)
    findings = json.loads(fp.read_text()) if fp.exists() else {}
    data = collect(Path(a.work_dir), findings.get("classification_rules", {}))
    data["generated"] = utc_now()
    out = Path(a.out_dir)
    summary_table = {
        k: {
            f: {kk: s[kk] for kk in ("compared", "matched", "match_rate", "wilson95", "not_applicable")}
            for f, s in v.items()
        }
        for k, v in data["groups"].items()
    }
    write_json(
        out / "independent_audit.json",
        {
            "generated": data["generated"],
            "summary": summary_table,
            "per_source": source_summary(data),
            "groups": data["groups"],
            "context": data["meta"],
            "previous_builds": data.get("previous_builds", []),
            "defects": findings.get("defects", []),
            "validation_weaknesses": findings.get("validation_weaknesses", []),
            "not_weaknesses": findings.get("not_weaknesses", []),
        },
    )
    (out / "independent_audit.md").write_text(render_md(data, findings))


if __name__ == "__main__":
    main()
