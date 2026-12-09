"""Part C7/C8: run every cross-dataset question on the combined store and compare with the oracle."""

from __future__ import annotations

import re
import time
import traceback
from collections import Counter
from decimal import Decimal, InvalidOperation

from eval.integration.oracle import dec_str
from eval.integration.questions import QUESTIONS, Question
from eval.integration.results import FAIL, PASS, WARN, Check

_NUM = re.compile(r"^[+-]?(\d+(\.\d*)?|\.\d+)([eE][+-]?\d+)?$")


def norm(v) -> str:
    """One canonical string per value: numbers as plain decimals without trailing zeros (so 10, 10.0 and
    "10.00"^^xsd:decimal agree), booleans lower-case, everything else stripped text."""
    if v is None:
        return ""
    if isinstance(v, bool):
        return "true" if v else "false"
    if isinstance(v, int | Decimal):
        return dec_str(Decimal(v))
    if isinstance(v, float):
        return "" if v != v else dec_str(Decimal(repr(v)))  # NaN (pandas missing) -> blank
    s = str(v).strip()
    if _NUM.match(s):
        try:
            return dec_str(Decimal(s))
        except InvalidOperation:
            return s
    return s


def keyed(rows: list[dict], cols: list[str]) -> list[tuple]:
    return [tuple(norm(r.get(c)) for c in cols) for r in rows]


def compare(q: Question, expected: list[dict], actual: list[dict]) -> dict:
    cols = list(expected[0].keys()) if expected else (list(actual[0].keys()) if actual else [])
    e, a = keyed(expected, cols), keyed(actual, cols)
    if q.compare == "set":
        es, as_ = set(e), set(a)
        missing, extra = sorted(es - as_), sorted(as_ - es)
        equal = not missing and not extra
    else:
        ec, ac = Counter(e), Counter(a)
        missing, extra = sorted((ec - ac).elements()), sorted((ac - ec).elements())
        equal = ec == ac
    return {
        "columns": cols,
        "equal": equal,
        "expected_rows": len(e),
        "actual_rows": len(a),
        "missing_in_graph": [list(x) for x in missing[:25]],
        "extra_in_graph": [list(x) for x in extra[:25]],
        "n_missing": len(missing),
        "n_extra": len(extra),
        "sample": [dict(zip(cols, x, strict=True)) for x in e[:8]],
    }


def run_question(q: Question, run, oracle) -> Check:
    c = Check(id=f"C8.{q.id}", title=q.question, status=PASS)
    c.counts = {"sources": q.sources, "federated": q.federated, "persona": q.persona, "compare": q.compare}
    c.tells_us = (
        "The combined graph returns exactly the answer recomputed from the raw files (+ the sources' accepted "
        "link decisions and direct FRINK / clinical-trials-kg lookups) for this cross-source question."
    )
    c.does_not_tell_us = (
        "That the link decisions themselves are right (both sides take accepted links as given), or that "
        "other questions over the same joins would also agree."
    )
    if q.note:
        c.notes.append(q.note)
    try:
        t0 = time.monotonic()
        actual = q.sparql(run) if callable(q.sparql) else run(q.sparql)
        t1 = time.monotonic()
        expected = q.expected(oracle)
        t2 = time.monotonic()
    except Exception as e:  # a broken question is a FAIL, not a crash of the suite
        c.status = FAIL
        c.evidence = {"error": f"{type(e).__name__}: {e}", "trace": traceback.format_exc()[-2000:]}
        return c
    cmp = compare(q, expected, actual)
    c.evidence = cmp
    c.counts.update(
        graph_seconds=round(t1 - t0, 2), oracle_seconds=round(t2 - t1, 2), rows=cmp["expected_rows"]
    )
    c.seconds = round(t2 - t0, 2)
    c.status = PASS if cmp["equal"] else FAIL
    if not cmp["expected_rows"]:
        c.status = WARN if c.status == PASS else c.status
        c.notes.append("empty answer on both sides: the question does not discriminate")
    return c


def run_part_c(run, oracle, only: list[str] | None = None) -> list[Check]:
    qs = [q for q in QUESTIONS.values() if not only or q.id in only]
    checks = [run_question(q, run, oracle) for q in qs]
    multi = [q.id for q in qs if len({s.split(" ")[0] for s in q.sources}) < 2]
    fed = [q.id for q in qs if q.federated]
    summ = Check(
        id="C7.questions", title="At least 25 cross-dataset questions, each joining >= 2 sources", status=PASS
    )
    summ.counts = {
        "questions": len(qs),
        "federated": len(fed),
        "combined_only": len(qs) - len(fed),
        "passed": sum(1 for c in checks if c.status == PASS),
        "failed": [c.id for c in checks if c.status == FAIL],
        "single_source": multi,
    }
    summ.status = PASS if len(qs) >= 25 and not multi and fed else FAIL
    if only:
        summ.status = WARN
        summ.notes.append(f"subset run: {only}")
    summ.tells_us = "The question set has the breadth the plan asks for (count, joins, federation mix)."
    summ.does_not_tell_us = "Whether the answers are right - see the C8.* checks."
    return [summ, *checks]
