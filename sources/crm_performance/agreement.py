"""Cell-by-cell agreement between extraction methods A (pdfplumber geometry) and B (pdftotext sequence).

A cell key is (edition, page, table, row, dagger, field). Values are compared after a light normalisation
that only removes presentation differences, never content:
  numbers   thousands separators and spaces removed ("47,236" == "47236"; "< 0.01%" == "<0.01%")
  text      whitespace collapsed and the ™ / ® glyphs removed (a raised ™ can land on its own text line)

Every disagreement (value differs, or only one method found the cell) fails validation unless it is listed
in ``adjudications.csv`` with a decision and a reason:

  edition,page,table,row,dagger,field,decision,value,reason
  decision = use_a | use_b | use_value | drop

``use_value`` sets the value explicitly (e.g. read off the rendered page); ``drop`` keeps the cell out of
the graph (e.g. a FAMILY column that holds stray numbers in the source). Adjudications that match no
disagreement are reported as stale (they fail validation too, so the file cannot rot).

Page scope: ``row`` and ``field`` may be ``*`` (with ``dagger`` ``*``) to settle every disagreement of one
table on one page the same way, for a page-wide source defect checked on the rendered page (e.g. a hidden
legacy text layer under a survival table that pdftotext cannot tell apart from the visible one). An exact
adjudication wins over a page-scope one. ``use_value`` is never allowed with page scope.

Extractor errors: a method that reports an error on a page fails validation unless the page has an
adjudication row with table ``_errors``, row ``A`` or ``B`` (the method), field ``*`` and decision
``accept``: the error was looked at, and the cells of that page come from the other method or are adjudicated.
"""

from __future__ import annotations

import csv
import re
from collections import Counter
from pathlib import Path

from sources.crm_performance import rules

HERE = Path(__file__).resolve().parent
ADJUDICATIONS = HERE / "adjudications.csv"
KEY_FIELDS = ("edition", "page", "table", "row", "dagger", "field")
DECISIONS = ("use_a", "use_b", "use_value", "drop", "accept")
WILD = "*"


def key(c: dict) -> tuple:
    return (c["edition"], int(c["page"]), c["table"], c["row"], str(c["dagger"]), c["field"])


def norm(field: str, raw: str) -> str:
    s = str(raw).strip()
    if re.fullmatch(r"<?\s*\d[\d,\s]*(?:\.\d+)?\s*%?", s):
        return re.sub(r"[\s,]", "", s)
    return " ".join(s.replace("™", " ").replace("®", " ").split())


def load_adjudications(path: Path | None = None) -> dict[tuple, dict]:
    path = path or rules.path("adjudications.csv")
    if not path.exists():
        return {}
    out = {}
    with open(path, newline="", encoding="utf-8") as fh:
        for r in csv.DictReader(fh):
            if r["decision"] not in DECISIONS:
                raise ValueError(f"adjudication with unknown decision {r['decision']!r}: {r}")
            if not r.get("reason", "").strip():
                raise ValueError(f"adjudication without a reason: {r}")
            k = (r["edition"], int(r["page"]), r["table"], r["row"], r["dagger"], r["field"])
            wild = r["table"] != "_errors" and (r["row"] == WILD or r["field"] == WILD)
            if wild and not (r["row"] == WILD and r["field"] == WILD and r["dagger"] == WILD):
                raise ValueError(f"page-scope adjudication must have row, dagger and field '*': {r}")
            if r["table"] == "_errors":
                if not (r["row"] in ("A", "B") and r["field"] == WILD and r["decision"] == "accept"):
                    raise ValueError(f"_errors adjudication must be row A|B, field '*', decision accept: {r}")
            elif r["decision"] == "accept" or (wild and r["decision"] == "use_value"):
                raise ValueError(f"decision {r['decision']!r} not allowed here: {r}")
            if k in out:
                raise ValueError(f"duplicate adjudication for {k}")
            out[k] = r
    return out


def compare(cells_a: list[dict], cells_b: list[dict], adjudications: dict[tuple, dict] | None = None) -> dict:
    """Returns {merged: [cells with value + provenance], summary, disagreements, unresolved, stale}."""
    adj = load_adjudications() if adjudications is None else adjudications
    a = {}
    dup = Counter()
    for c in cells_a:
        k = key(c)
        if k in a:
            dup["A"] += 1
        a[k] = c
    b = {}
    for c in cells_b:
        k = key(c)
        if k in b:
            dup["B"] += 1
        b[k] = c
    merged, disagreements, unresolved = [], [], []
    used_adj = set()
    n_agree = 0
    by_table = Counter()
    by_table_agree = Counter()
    for k in sorted(set(a) | set(b), key=lambda t: tuple(str(x) for x in t)):
        ca, cb = a.get(k), b.get(k)
        va = norm(k[5], ca["raw"]) if ca else None
        vb = norm(k[5], cb["raw"]) if cb else None
        by_table[k[2]] += 1
        if ca and cb and va == vb:
            n_agree += 1
            by_table_agree[k[2]] += 1
            merged.append({**ca, "value": ca["raw"], "agreement": "both"})
            continue
        d = {
            "key": dict(zip(KEY_FIELDS, k, strict=True)),
            "a": ca["raw"] if ca else None,
            "b": cb["raw"] if cb else None,
        }
        disagreements.append(d)
        r = adj.get(k)
        if r is None:
            pk = (k[0], k[1], k[2], WILD, WILD, WILD)
            r = adj.get(pk)
            if r is not None:
                k = pk
        if r is None:
            unresolved.append(d)
            continue
        used_adj.add(k)
        base = ca or cb
        dec = r["decision"]
        if dec == "drop":
            continue
        val = {
            "use_a": ca["raw"] if ca else None,
            "use_b": cb["raw"] if cb else None,
            "use_value": r["value"],
        }[dec]
        if val in (None, ""):
            unresolved.append({**d, "problem": f"adjudication {dec} has no value"})
            continue
        merged.append(
            {
                **base,
                "raw": val,
                "value": val,
                "agreement": f"adjudicated:{dec}",
                "adjudication_reason": r["reason"],
            }
        )
    # an adjudication is stale when its page was extracted and it settled nothing (a run over part of the
    # editions, e.g. the test fixtures, cannot judge rows for pages it did not read)
    seen = {(k[0], k[1]) for k in a} | {(k[0], k[1]) for k in b}
    stale = [dict(zip(KEY_FIELDS, k, strict=True)) for k in adj
             if k not in used_adj and k[2] != "_errors" and (k[0], k[1]) in seen]  # fmt: skip
    total = len(set(a) | set(b))
    summary = {
        "cells_a": len(a),
        "cells_b": len(b),
        "cells_union": total,
        "agree": n_agree,
        "agreement_rate": round(n_agree / total, 6) if total else None,
        "disagreements": len(disagreements),
        "adjudicated": len(disagreements) - len(unresolved),
        "adjudication_rows_used": len(used_adj),
        "unresolved": len(unresolved),
        "stale_adjudications": len(stale),
        "duplicate_keys": dict(dup),
        "by_table": {t: {"cells": by_table[t], "agree": by_table_agree[t]} for t in sorted(by_table)},
    }
    return {
        "merged": merged,
        "summary": summary,
        "disagreements": disagreements,
        "unresolved": unresolved,
        "stale": stale,
    }


_ERR = re.compile(r"^(\d{4}-[12]) p(\d+): ")


def _err_page(e: str) -> tuple[str, int]:
    m = _ERR.match(e)
    if not m:
        raise ValueError(f"extractor error without an 'EDITION pPAGE:' prefix: {e!r}")
    return m.group(1), int(m.group(2))


def check_errors(
    errors: list[str], method: str, adjudications: dict[tuple, dict] | None = None, pages: set | None = None
) -> dict:
    """Extractor errors ("2025-2 p115: ..."). Returns {accepted, unaccepted, stale} lists. ``pages`` = the
    (edition, page) pairs with cells in this run (None = all); acceptances for other pages are not judged."""
    adj = load_adjudications() if adjudications is None else adjudications
    acc = {(k[0], k[1]) for k in adj if k[2] == "_errors" and k[3] == method}
    accepted = [e for e in errors if _err_page(e) in acc]
    unaccepted = [e for e in errors if _err_page(e) not in acc]
    seen = {_err_page(e) for e in errors}
    stale = sorted(p for p in acc if p not in seen and (pages is None or p in pages))
    return {"accepted": accepted, "unaccepted": unaccepted, "stale": stale}
