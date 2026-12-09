"""Render ``results.json`` of the integration suite as ``eval/reports/integration.md`` (+ ``.json``)."""

from __future__ import annotations

import json
from collections import defaultdict
from pathlib import Path

ICON = {"pass": "PASS", "fail": "**FAIL**", "warn": "warn", "skip": "skip"}
PART_TITLES = {
    "D": "Inputs",
    "A2": "A. Union of the three sources + hub",
    "A3": "A. Collisions",
    "A4": "A. Provenance",
    "B5": "B. Reference integrity",
    "B6": "B. Product-code spelling",
    "C7": "C. Cross-dataset questions",
    "C8": "C. Cross-dataset questions",
    "C9": "C. Hub consistency",
}


def _scalar_items(counts: dict, limit: int = 5) -> str:
    out = []
    for k, v in counts.items():
        if isinstance(v, int | float | str | bool):
            out.append(f"{k}={v}")
        elif (
            isinstance(v, dict) and v and all(isinstance(x, int | float) for x in v.values()) and len(v) <= 4
        ):
            out.append(f"{k}=" + ",".join(f"{a}:{b}" for a, b in v.items()))
        elif isinstance(v, list | dict) and not v:
            out.append(f"{k}=none")
        if len(out) >= limit:
            break
    return "; ".join(out).replace("|", "/")


def _esc(s) -> str:
    return str(s).replace("|", "\\|").replace("\n", " ")


def render(result: dict) -> str:
    checks = result["checks"]
    L = ["# Cross-dataset integration report", ""]
    L.append(
        f"Run {result['started']} -> {result['finished']} on `{result['endpoint']}`. "
        f"Summary: {result['summary']}. Re-run: `scripts/integration_check.sh`."
    )
    L += [
        "",
        "## Inputs (latest validated runs)",
        "",
        "| source | run | bytes | manifest triples |",
        "|---|---|---:|---:|",
    ]
    for k, v in result["inputs"].items():
        L.append(f"| {k} | {v['run_id']} | {v['bytes']:,} | {v['manifest_triples'] or ''} |")
    L += ["", "## Summary table", "", "| check | status | key numbers | s |", "|---|---|---|---:|"]
    for c in checks:
        if c["id"].startswith("C8."):
            continue
        L.append(
            f"| `{c['id']}` {_esc(c['title'])} | {ICON[c['status']]} | {_esc(_scalar_items(c['counts']))} | "
            f"{c['seconds'] if c['seconds'] is not None else ''} |"
        )
    q = [c for c in checks if c["id"].startswith("C8.")]
    if q:
        L += [
            "",
            "## Cross-dataset questions (C7/C8)",
            "",
            "Each question runs on the combined store (federated ones reach FRINK / clinical-trials-kg / the legacy "
            "store with SERVICE) and is compared with an answer computed independently from the raw files.",
            "",
            "| id | question | sources | federated | rows | graph s | oracle s | status |",
            "|---|---|---|---|---:|---:|---:|---|",
        ]
        for c in q:
            k = c["counts"]
            L.append(
                f"| {c['id'][3:]} | {_esc(c['title'])} | {', '.join(k.get('sources', []))} | "
                f"{', '.join(k.get('federated', [])) or '-'} | {k.get('rows', '')} | {k.get('graph_seconds', '')} | "
                f"{k.get('oracle_seconds', '')} | {ICON[c['status']]} |"
            )
        bad = [c for c in q if c["status"] == "fail"]
        for c in bad:
            ev = c["evidence"] if isinstance(c["evidence"], dict) else {}
            L += [
                "",
                f"### {c['id']} differs",
                "",
                "```json",
                json.dumps(
                    {
                        k: ev.get(k)
                        for k in (
                            "error",
                            "columns",
                            "n_missing",
                            "missing_in_graph",
                            "n_extra",
                            "extra_in_graph",
                        )
                        if k in ev
                    },
                    indent=1,
                    default=str,
                )[:4000],
                "```",
            ]
    L += ["", "## What each check tells us / does not tell us", ""]
    seen = set()
    for c in checks:
        key = (c["tells_us"], c["does_not_tell_us"])
        if not c["tells_us"] or key in seen:
            continue
        seen.add(key)
        L.append(
            f"- `{c['id']}` - passing tells us: {c['tells_us']} It does not tell us: {c['does_not_tell_us']}"
        )
    defects = defaultdict(list)
    for c in checks:
        for d in c.get("defects", []):
            defects[d.get("source", "?")].append((c["id"], d))
    L += ["", "## Defects by owning source", ""]
    if not defects:
        L.append("None.")
    for src, items in sorted(defects.items()):
        L += [f"### {src}", ""]
        for cid, d in items:
            ev = d.get("evidence")
            ev_s = json.dumps(ev, default=str)[:600] if ev else ""
            L.append(
                f"- ({cid}{', ' + d['severity'] if d.get('severity') else ''}) {d['summary']}"
                + (f"  \n  evidence: `{_esc(ev_s)}`" if ev_s else "")
            )
        L.append("")
    notes = [(c["id"], n) for c in checks for n in c.get("notes", [])]
    if notes:
        L += ["## Notes", ""] + [f"- `{i}`: {_esc(n)}" for i, n in notes]
    L += ["", "## Dangling external references", ""]
    if result.get("dangling"):
        L += ["| source | type | iri | count |", "|---|---|---|---:|"]
        L += [
            f"| {d.get('source')} | {d.get('type')} | {d.get('iri')} | {d.get('count', '')} |"
            for d in result["dangling"]
        ]
    else:
        L.append("None (every external IRI resolved in its target graph).")
    L += [
        "",
        "## Timings and remote calls",
        "",
        "```json",
        json.dumps({"timings_seconds": result["timings_seconds"], "remote": result["remote"]}, indent=1),
        "```",
        "",
    ]
    return "\n".join(L)


def write_report(result: dict, out_dir: Path) -> tuple[Path, Path]:
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    md = out_dir / "integration.md"
    js = out_dir / "integration.json"
    md.write_text(render(result), encoding="utf-8")
    slim = {
        **result,
        "checks": [
            {k: v for k, v in c.items() if k != "evidence" or len(json.dumps(v, default=str)) < 20000}
            for c in result["checks"]
        ],
    }
    js.write_text(json.dumps(slim, indent=1, default=str), encoding="utf-8")
    return md, js
