"""Hub benchmark: 60 questions (15 research, 15 troubleshooting/fixes, 15 design/creation, 15 student).

    python eval/run_benchmark.py --make-gold          # run each gold route, store gold SPARQL + answer
    python eval/run_benchmark.py [--web http://127.0.0.1:8090] [--out eval/reports/benchmark.md]
    python eval/run_benchmark.py --llm                # only with ANTHROPIC_API_KEY (see below)

Measures
  (a) template-route accuracy: a deterministic keyword router (TF-IDF over template titles/descriptions,
      no LLM) picks a template from the question text; top-1 / top-3 vs the gold template. Then the gold
      route is re-run and compared with the stored gold answer (reproducibility).
  (b) search success@5 (+ MRR) for questions that name an entity: find_entity(entity_text) must return the
      expected (kind, key) in the top 5.
  (c) latency p50/p95 per door: Door 1 web (search page, category page over HTTP), Door 2 MCP tools
      (find_entity, category_summary, run_verified_query), Door 3 SPARQL (template on its endpoint); plus the
      category page vs the raw aggregate SPARQL it replaces, on Fuseki (:3031).
  LLM-in-the-loop accuracy needs an API key: --llm runs each question through Claude with the MCP tools
  and checks that the answer contains the gold key value. Not run yet (no key).
"""

from __future__ import annotations

import argparse
import json
import math
import os
import re
import sys
import time
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from common.sparql import SparqlClient  # noqa: E402
from hub import config  # noqa: E402
from hub.queries import catalog  # noqa: E402

QFILE = ROOT / "eval" / "questions.jsonl"
SOURCE_KINDS = {"cve", "cwe", "advisory", "study"}
SPOT_PAGES = "/code/FRN,/code/LZG,/code/DZE,/cve/CVE-2016-5084,/advisory/ICSMA-16-279-01,/cwe/CWE-798,/entity?iri=https%3A%2F%2Fbmedesign.org%2Fopen-payments-kg%2Fid%2Fstudy%2Fnct%2Fnct03735667,/search?q=insulin+pump"
STOP = set(
    "a an the of for in on to and or is are was were be by with what which who how many much does do did "
    "each per give me i my it its this that these there their from as at any most more usually recently".split()
)
SYNONYMS = {
    "fail": "problems",
    "failure": "problems",
    "failed": "problems",
    "recalled": "recall",
    "recalls": "recall",
    "predicate": "510(k) clearances",
    "predicates": "510(k) clearances",
    "brands": "devices brands marketed",
    "barcode": "udi device identifier",
    "patients": "patient outcomes",
    "papers": "papers research",
    "changed": "change supplements",
    "changes": "change supplements",
    "risk": "class",
    "dentistry": "specialty",
    "kinds": "specialty categories",
}


# ---------------------------------------------------------------------------- helpers
def load_questions(path: Path = QFILE) -> list[dict]:
    return [json.loads(line) for line in path.read_text().splitlines() if line.strip()]


def pct(vals: list[float], p: float) -> float | None:
    if not vals:
        return None
    s = sorted(vals)
    k = (len(s) - 1) * p
    lo, hi = math.floor(k), math.ceil(k)
    return round(s[lo] + (s[hi] - s[lo]) * (k - lo), 3)


def tokens(text: str) -> list[str]:
    words = [w for w in re.findall(r"[a-z0-9()]+", text.lower()) if w not in STOP and len(w) > 1]
    out = []
    for w in words:
        out += SYNONYMS.get(w, w).split()
    return [w[:-1] if w.endswith("s") and len(w) > 4 else w for w in out]


class Router:
    """TF-IDF cosine between the question and each template's title + description + id."""

    def __init__(self, templates: dict):
        self.ids = list(templates)
        docs = [
            tokens(f"{t.title} {t.title} {t.description} {t.id.replace('_', ' ')}")
            for t in templates.values()
        ]
        df = Counter(w for d in docs for w in set(d))
        n = len(docs)
        self.idf = {w: math.log((n + 1) / (c + 0.5)) for w, c in df.items()}
        self.vecs = [self._vec(d) for d in docs]

    def _vec(self, toks):
        tf = Counter(toks)
        v = {w: (1 + math.log(c)) * self.idf.get(w, 0.0) for w, c in tf.items()}
        norm = math.sqrt(sum(x * x for x in v.values())) or 1.0
        return {w: x / norm for w, x in v.items()}

    def rank(self, question: str) -> list[tuple[str, float]]:
        q = self._vec(tokens(question))
        scores = [
            (tid, sum(q.get(w, 0) * x for w, x in v.items()))
            for tid, v in zip(self.ids, self.vecs, strict=True)
        ]
        return sorted(scores, key=lambda s: -s[1])


def _short(v):
    v = config.redact(v)
    return v[:200] + "…" if isinstance(v, str) and len(v) > 200 else v


def answer_of(rows: list[dict]) -> dict:
    """Stored gold: row count, first column of the first row, first 5 rows (e-mails removed, text cut)."""
    return {
        "row_count": len(rows),
        "rows": [{k: _short(v) for k, v in r.items()} for r in rows[:5]],
        "key_value": _short(next(iter(rows[0].values()))) if rows else None,
    }


def run_template(tid: str, params: dict, timeout: float = 120) -> tuple[list[dict], float, str, str]:
    t = catalog.get(tid)
    q = t.fill(params)
    t0 = time.monotonic()
    rows = SparqlClient(config.endpoint_url(t.endpoint), timeout=timeout).select(q)
    return rows, time.monotonic() - t0, q, t.endpoint


# ---------------------------------------------------------------------------- gold
def make_gold(path: Path) -> int:
    qs = load_questions(path)
    now = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    for q in qs:
        try:
            rows, secs, sparql, ep = run_template(q["template"], q["params"])
            q.update(gold_sparql=sparql, gold_endpoint=ep, gold_answer=answer_of(rows), gold_at=now)
            q.pop("gold_error", None)
            print(f"{q['id']} {q['template']:28} {len(rows):5} rows {secs:.2f}s")
        except Exception as e:
            q.update(gold_error=f"{type(e).__name__}: {e}"[:200], gold_answer=None)
            print(f"{q['id']} {q['template']:28} ERROR {e}")
    path.write_text("\n".join(json.dumps(q, default=str) for q in qs) + "\n")
    return 0


# ---------------------------------------------------------------------------- benchmark
def http_time(url: str) -> tuple[float | None, int | None]:
    import requests

    try:
        t0 = time.monotonic()
        r = requests.get(url, timeout=30)
        return time.monotonic() - t0, r.status_code
    except Exception:
        return None, None


RAW_AGGREGATES = {
    # what a category page needs, computed live on Fuseki (:3031 legacy copy of the FDA sets)
    "recalls_by_year": """PREFIX ex: <https://bmedesign.org/medical-device-kg/ns/>
SELECT ?y (COUNT(DISTINCT ?r) AS ?n) WHERE { ?r a ex:RecallRecord ; ex:hasProductCode <%(iri)s> ;
  ex:recallInitiationDate ?d . BIND(YEAR(?d) AS ?y) } GROUP BY ?y""",
    "k510_by_year": """PREFIX ex: <https://bmedesign.org/medical-device-kg/ns/>
SELECT ?y (COUNT(DISTINCT ?k) AS ?n) WHERE { ?k a ex:K510Record ; ex:productCode "%(code)s" ;
  ex:decisionDate ?d . BIND(YEAR(?d) AS ?y) } GROUP BY ?y""",
    "mdr_by_year": """PREFIX ex: <https://bmedesign.org/medical-device-kg/ns/>
SELECT ?y ?n WHERE { ?t a ex:TPLCRecord ; ex:productCode "%(code)s" ; ex:hasMDRStatistic ?s .
  ?s ex:year ?y ; ex:reportCount ?n }""",
    "all_codes_recalls_by_year": """PREFIX ex: <https://bmedesign.org/medical-device-kg/ns/>
SELECT ?pc ?y (COUNT(DISTINCT ?r) AS ?n) WHERE { ?r a ex:RecallRecord ; ex:hasProductCode ?pc ;
  ex:recallInitiationDate ?d . BIND(YEAR(?d) AS ?y) } GROUP BY ?pc ?y""",
}


def benchmark(args) -> dict:
    qs = load_questions(args.questions)
    templates = catalog.load_all()
    router = Router(templates)
    from hub.mcp import server as mcp_server

    res = {"questions": len(qs), "by_category": Counter(q["category"] for q in qs)}
    lat = {
        k: []
        for k in (
            "web_search",
            "web_category",
            "web_source_entity",
            "mcp_find_entity",
            "mcp_category_summary",
            "mcp_run_verified_query",
            "sparql_template",
        )
    }
    per_q = []
    for q in qs:
        row = {"id": q["id"], "category": q["category"], "gold_template": q["template"]}
        ranked = router.rank(q["question"])
        top = [tid for tid, _ in ranked[:3]]
        row["route_top1"] = top[0]
        row["route_ok1"] = top[0] == q["template"]
        row["route_ok3"] = q["template"] in top
        # (b) search
        if q.get("expected_entity"):
            t0 = time.monotonic()
            hits = mcp_server.find_entity(q["entity_text"], limit=5)["hits"]
            lat["mcp_find_entity"].append(time.monotonic() - t0)
            exp = q["expected_entity"]
            rank = next(
                (
                    i + 1
                    for i, h in enumerate(hits)
                    if h["kind"] == exp["kind"] and h["key"].upper() == exp["key"].upper()
                ),
                None,
            )
            row["search_rank"] = rank
            if args.web and rank and exp["kind"] in SOURCE_KINDS:  # the entity page the hit opens
                s, st = http_time(f"{args.web}{hits[rank - 1]['url']}")
                if s is not None and st == 200:
                    lat["web_source_entity"].append(s)
        # (c) door 3 + reproducibility
        try:
            t0 = time.monotonic()
            out = mcp_server.run_verified_query(q["template"], q["params"])
            lat["mcp_run_verified_query"].append(time.monotonic() - t0)
            if "error" in out:
                raise RuntimeError(out["error"])
            lat["sparql_template"].append(out["seconds"])
            gold = q.get("gold_answer") or {}
            row["answer_reproduced"] = out["row_count"] == gold.get("row_count") and (
                not out["rows"] or _short(next(iter(out["rows"][0].values()))) == gold.get("key_value")
            )
            row["rows"] = out["row_count"]
        except Exception as e:
            row["answer_reproduced"] = False
            row["error"] = str(e)[:200]
        code = q["params"].get("code")
        if code:
            t0 = time.monotonic()
            mcp_server.category_summary(code)
            lat["mcp_category_summary"].append(time.monotonic() - t0)
            if args.web:
                s, st = http_time(f"{args.web}/code/{code}")
                if s is not None and st == 200:
                    lat["web_category"].append(s)
        if args.web and q.get("entity_text"):
            s, st = http_time(f"{args.web}/search?q={q['entity_text']}")
            if s is not None and st in (200, 302):
                lat["web_search"].append(s)
        per_q.append(row)

    def rate(rows, key):
        vals = [r[key] for r in rows if key in r]
        return (sum(bool(v) for v in vals), len(vals))

    res["route_top1"] = rate(per_q, "route_ok1")
    res["route_top3"] = rate(per_q, "route_ok3")
    res["reproduced"] = rate(per_q, "answer_reproduced")
    ranks = [r["search_rank"] for r in per_q if "search_rank" in r]
    res["search_at5"] = (sum(1 for r in ranks if r and r <= 5), len(ranks))
    res["search_at1"] = (sum(1 for r in ranks if r == 1), len(ranks))
    res["search_mrr"] = round(sum(1 / r for r in ranks if r) / len(ranks), 3) if ranks else None
    res["by_cat"] = {}
    for cat in ("research", "troubleshooting", "design", "student"):
        rows = [r for r in per_q if r["category"] == cat]
        cr = [r["search_rank"] for r in rows if "search_rank" in r]
        res["by_cat"][cat] = {
            "route_top1": rate(rows, "route_ok1"),
            "route_top3": rate(rows, "route_ok3"),
            "search_at5": (sum(1 for r in cr if r and r <= 5), len(cr)),
            "reproduced": rate(rows, "answer_reproduced"),
        }
    res["latency"] = {k: {"n": len(v), "p50": pct(v, 0.5), "p95": pct(v, 0.95)} for k, v in lat.items()}
    res["per_question"] = per_q
    if args.web:  # named pages, 5 requests each (first one may be a cold cache)
        res["spot"] = []
        for path in args.spot.split(","):
            times, status = [], None
            for _ in range(5):
                t, status = http_time(f"{args.web}{path}")
                if t is not None:
                    times.append(t)
            res["spot"].append(
                {
                    "path": path,
                    "status": status,
                    "first": round(times[0], 3) if times else None,
                    "p50": pct(times, 0.5),
                }
            )

    # performance: category page (precomputed) vs raw aggregate SPARQL on Fuseki
    if not args.skip_raw:
        perf = []
        legacy = SparqlClient(config.LEGACY, timeout=300)
        for code in args.perf_codes.split(","):
            iri = f"https://bmedesign.org/medical-device-kg/id/product-code/{code.lower()}"
            entry = {"code": code}
            total = 0.0
            for name in ("recalls_by_year", "k510_by_year", "mdr_by_year"):
                t0 = time.monotonic()
                try:
                    legacy.select(RAW_AGGREGATES[name] % {"iri": iri, "code": code})
                    entry[name] = round(time.monotonic() - t0, 2)
                except Exception as e:
                    entry[name] = f"error {type(e).__name__}"
                total += time.monotonic() - t0
            entry["raw_total"] = round(total, 2)
            if args.web:
                s, _ = http_time(f"{args.web}/code/{code}")
                entry["page"] = round(s, 3) if s else None
            perf.append(entry)
        t0 = time.monotonic()
        try:
            legacy.select(RAW_AGGREGATES["all_codes_recalls_by_year"])
            res["raw_all_codes_recalls_by_year_s"] = round(time.monotonic() - t0, 1)
        except Exception as e:
            res["raw_all_codes_recalls_by_year_s"] = f"error {type(e).__name__}"
        res["perf"] = perf
    return res


def fmt(pair) -> str:
    k, n = pair
    return f"{k}/{n} ({100 * k / n:.0f}%)" if n else "–"


def report(res: dict, args) -> str:
    L = [
        "# Hub benchmark report",
        "",
        f"Run {datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M UTC')} on the VM; hub build `{config.hub_data_dir().resolve().name}`; "
        f"{res['questions']} questions ({', '.join(f'{v} {k}' for k, v in res['by_category'].items())}). "
        "Gold answers come from verified SPARQL stored in `eval/questions.jsonl` (`gold_sparql`, `gold_answer`).",
        "",
        "## Headline",
        "",
        "| Measure | Result |",
        "|---|---|",
        f"| (a) template-route accuracy, keyword router, top-1 | {fmt(res['route_top1'])} |",
        f"| (a) template-route accuracy, top-3 | {fmt(res['route_top3'])} |",
        f"| gold route re-run reproduces the gold answer | {fmt(res['reproduced'])} |",
        f"| (b) search success@5 (entity lookups) | {fmt(res['search_at5'])} |",
        f"| (b) search success@1 | {fmt(res['search_at1'])} (MRR {res['search_mrr']}) |",
        "",
        "## By question type",
        "",
        "| Type | route top-1 | route top-3 | search@5 | reproduced |",
        "|---|---|---|---|---|",
    ]
    for cat, v in res["by_cat"].items():
        L.append(
            f"| {cat} | {fmt(v['route_top1'])} | {fmt(v['route_top3'])} | {fmt(v['search_at5'])} | {fmt(v['reproduced'])} |"
        )
    names = {
        "web_search": "Door 1 web: search page (HTTP)",
        "web_category": "Door 1 web: category page (HTTP)",
        "web_source_entity": "Door 1 web: CVE / CWE / study page (HTTP, live :3040)",
        "mcp_find_entity": "Door 2 MCP: find_entity",
        "mcp_category_summary": "Door 2 MCP: category_summary",
        "mcp_run_verified_query": "Door 2 MCP: run_verified_query",
        "sparql_template": "Door 3 SPARQL: template on its endpoint",
    }
    L += ["", "## (c) Latency per door (seconds)", "", "| Door | n | p50 | p95 |", "|---|---|---|---|"]
    for k, v in res["latency"].items():
        L.append(f"| {names[k]} | {v['n']} | {v['p50']} | {v['p95']} |")
    if res.get("spot"):
        L += [
            "",
            "## Spot-checked pages (5 requests each, seconds)",
            "",
            "| Page | HTTP | first | p50 |",
            "|---|---|---|---|",
        ]
        L += [f"| `{x['path']}` | {x['status']} | {x['first']} | {x['p50']} |" for x in res["spot"]]
    if res.get("perf"):
        L += [
            "",
            "## Category page vs raw aggregate SPARQL (performance)",
            "",
            "The page reads the precomputed product code × year table (SQLite). The raw alternative computes the same "
            "per-year aggregates live on Fuseki (:3031, TDB2, FDA sets).",
            "",
            "| Code | page (HTTP, s) | recalls/yr | 510(k)/yr | MDR/yr | raw total (s) |",
            "|---|---|---|---|---|---|",
        ]
        for p in res["perf"]:
            L.append(
                f"| {p['code']} | {p.get('page')} | {p['recalls_by_year']} | {p['k510_by_year']} | {p['mdr_by_year']} | {p['raw_total']} |"
            )
        L.append(
            f"\nOne table-building aggregate (recalls by product code × year, all codes) on Fuseki: "
            f"{res.get('raw_all_codes_recalls_by_year_s')} s.\n\n"
            "Read with care: Fuseki timings depend on its cache (a second run of the same queries is several times "
            "faster), and these three per-code aggregates are the cheap part of a page. The expensive parts are "
            "precomputed at build time: GUDID brand × company counts (~110 s on FRINK/QLever for all codes), MDR "
            "problem/outcome lists and paper candidates, plus the joins to the new sources on :3040. The page "
            "serves all of that in one SQLite read with a flat cost, warm or cold. QLever for the new-source "
            "datasets is a later option if their live aggregates get slow (Fuseki stays the test store)."
        )
    misses = [r for r in res["per_question"] if not r["route_ok3"]]
    smiss = [
        r
        for r in res["per_question"]
        if "search_rank" in r and not (r["search_rank"] and r["search_rank"] <= 5)
    ]
    L += [
        "",
        "## Misses (for the next iteration)",
        "",
        "Router top-3 misses: "
        + (
            ", ".join(f"{r['id']} (gold {r['gold_template']}, got {r['route_top1']})" for r in misses)
            or "none"
        ),
        "",
        "Search misses: " + (", ".join(r["id"] for r in smiss) or "none"),
        "",
        "## What these numbers tell us — and what they don't",
        "",
        "* Route accuracy uses a deterministic keyword router, i.e. a lower bound for how findable the catalog is "
        "without an LLM. With Claude + MCP the model reads all template descriptions; that accuracy is **not measured "
        "yet** (no API key). `python eval/run_benchmark.py --llm` is ready for it.",
        "* Search success@5 is measured on the entity phrases written with the questions (not on real user logs).",
        "* Gold answers are what the graph returns today; they prove the queries are reproducible, not that the "
        "underlying FDA / Health Canada data are complete or correct, nor that report counts measure risk.",
        "* Questions on cyber advisories answer from name-matched product -> product code links that nobody has "
        "reviewed (candidate); Open Payments questions count research funding, which says nothing about a "
        "device's safety. Template status: `eval/reports/templates_verify.json`.",
        "",
    ]
    hist = ROOT / "eval" / "reports" / "history.md"
    if hist.exists():
        L += [hist.read_text().rstrip(), ""]
    return "\n".join(L)


# ---------------------------------------------------------------------------- LLM harness
def run_llm(args) -> int:
    key = os.environ.get("ANTHROPIC_API_KEY")
    if not key:
        print("no ANTHROPIC_API_KEY: LLM-in-the-loop accuracy not measured (harness ready)")
        return 0
    import anthropic

    from hub.mcp import server as srv

    tools = {
        f.__name__: f
        for f in (
            srv.find_entity,
            srv.category_summary,
            srv.list_templates,
            srv.run_verified_query,
            srv.run_sparql,
            srv.describe_schema,
        )
    }
    schemas = [
        {
            "name": "find_entity",
            "description": srv.find_entity.__doc__,
            "input_schema": {
                "type": "object",
                "properties": {"text": {"type": "string"}, "type": {"type": "string"}},
                "required": ["text"],
            },
        },
        {
            "name": "category_summary",
            "description": srv.category_summary.__doc__,
            "input_schema": {
                "type": "object",
                "properties": {"product_code": {"type": "string"}},
                "required": ["product_code"],
            },
        },
        {
            "name": "list_templates",
            "description": srv.list_templates.__doc__,
            "input_schema": {"type": "object", "properties": {"audience": {"type": "string"}}},
        },
        {
            "name": "run_verified_query",
            "description": srv.run_verified_query.__doc__,
            "input_schema": {
                "type": "object",
                "properties": {"template_id": {"type": "string"}, "params": {"type": "object"}},
                "required": ["template_id"],
            },
        },
        {
            "name": "run_sparql",
            "description": srv.run_sparql.__doc__,
            "input_schema": {
                "type": "object",
                "properties": {"query": {"type": "string"}, "endpoint": {"type": "string"}},
                "required": ["query"],
            },
        },
        {
            "name": "describe_schema",
            "description": srv.describe_schema.__doc__,
            "input_schema": {"type": "object", "properties": {"source": {"type": "string"}}},
        },
    ]
    client = anthropic.Anthropic(api_key=key)
    results = []
    for q in load_questions(args.questions):
        msgs = [{"role": "user", "content": q["question"]}]
        used = []
        for _ in range(8):
            r = client.messages.create(
                model=args.model, max_tokens=2000, system=srv.INSTRUCTIONS, tools=schemas, messages=msgs
            )
            msgs.append({"role": "assistant", "content": r.content})
            calls = [b for b in r.content if b.type == "tool_use"]
            if not calls:
                break
            out = []
            for c in calls:
                used.append(c.name if c.name != "run_verified_query" else f"tpl:{c.input.get('template_id')}")
                val = tools[c.name](**c.input)
                out.append(
                    {
                        "type": "tool_result",
                        "tool_use_id": c.id,
                        "content": json.dumps(val, default=str)[:20000],
                    }
                )
            msgs.append({"role": "user", "content": out})
        text = (
            " ".join(b.text for b in msgs[-1]["content"] if getattr(b, "type", "") == "text")
            if msgs[-1]["role"] == "assistant"
            else ""
        )
        kv = str((q.get("gold_answer") or {}).get("key_value") or "")
        ok = bool(kv) and kv.lower()[:40] in text.lower()
        results.append(
            {"id": q["id"], "ok": ok, "tools": used, "used_gold_template": f"tpl:{q['template']}" in used}
        )
        print(q["id"], ok, used)
    n = len(results)
    print(
        f"LLM answer contains gold key value: {sum(r['ok'] for r in results)}/{n}; used gold template: "
        f"{sum(r['used_gold_template'] for r in results)}/{n}"
    )
    (ROOT / "eval" / "reports" / "llm_results.json").write_text(json.dumps(results, indent=1))
    return 0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--questions", type=Path, default=QFILE)
    ap.add_argument("--make-gold", action="store_true")
    ap.add_argument("--llm", action="store_true")
    ap.add_argument("--model", default=os.environ.get("HUB_LLM_MODEL", "claude-sonnet-5-5"))
    ap.add_argument("--web", default=os.environ.get("HUB_WEB", "http://127.0.0.1:8090"))
    ap.add_argument("--perf-codes", default="DZE,FRN,LZG,DQY,QKQ")
    ap.add_argument("--skip-raw", action="store_true")
    ap.add_argument("--spot", default=SPOT_PAGES, help="comma-separated paths timed on the web app")
    ap.add_argument("--out", type=Path, default=ROOT / "eval" / "reports" / "benchmark.md")
    a = ap.parse_args(argv)
    if a.make_gold:
        return make_gold(a.questions)
    if a.llm:
        return run_llm(a)
    res = benchmark(a)
    a.out.parent.mkdir(parents=True, exist_ok=True)
    a.out.write_text(report(res, a))
    a.out.with_suffix(".json").write_text(json.dumps(res, indent=1, default=str))
    print(a.out.read_text())
    return 0


if __name__ == "__main__":
    sys.exit(main())
