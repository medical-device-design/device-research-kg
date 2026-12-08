"""FDA product code x program year export for the hub: <out-dir>/category_year.csv.

Hub contract (Session 5): columns `product_code`, `year`, then measures; every (code, year) this source
covers is present, zeros included; codes this source never links are left out.

A payment counts toward a code when one of its device mentions has a PDI that resolves exactly to a
GUDID record listing that code (the same path as op:ProductCodeLink in the graph). Each payment counts
once per code, so `amount_usd` is the sum of distinct payments (not additive across codes: D-notes, Q16).

Called by transform.py; can also be run on its own for an existing run (reads the staged years and the
GUDID resolution cache, no network when the cache is fresh):
    python category_year.py --run-dir <source>/runs/<id>
"""

from __future__ import annotations

import csv
from collections import defaultdict
from decimal import Decimal
from pathlib import Path

import records as R  # noqa: N812

COLUMNS = ["product_code", "year", "payments", "amount_usd", "studies", "manufacturers", "coverage"]
COVERAGE = (
    "CMS Open Payments research payments that name a device, PY{y0}-{y1}; payment -> code only via an "
    "exact reported PDI = GUDID DI match ({rate} of device payments reach a code); amounts are distinct "
    "payments per code and do not add up across codes"
)


def code_of(pc_iri: str) -> str:
    return pc_iri.rstrip("/").rsplit("/", 1)[1].upper()


def payment_codes(p: R.Payment, gudid: dict) -> set[str]:
    codes = set()
    for mm in p.mentions:
        if mm.pdi.lookup_id:
            for h in gudid.get(mm.pdi.lookup_id, {}).get("hits", []):
                if h.get("product_code"):
                    codes.add(code_of(h["product_code"]))
    return codes


def build_rows(payments: list[R.Payment], gudid: dict, years: list[int]) -> list[dict]:
    agg: dict[tuple[str, int], dict] = defaultdict(
        lambda: {"payments": 0, "amount": Decimal(0), "studies": set(), "mfrs": set()}
    )
    codes: set[str] = set()
    reached = 0
    for p in payments:
        pcs = payment_codes(p, gudid)
        reached += bool(pcs)
        sk = R.study_key(p)
        for c in pcs:
            codes.add(c)
            a = agg[(c, p.program_year)]
            a["payments"] += 1
            a["amount"] += p.amount or Decimal(0)
            if sk:
                a["studies"].add(sk)
            a["mfrs"].add(p.manufacturer_id)
    rate = f"{100 * reached / max(len(payments), 1):.1f}%"
    cov = COVERAGE.format(y0=min(years), y1=max(years), rate=rate) if years else ""
    rows = []
    for c in sorted(codes):
        for y in sorted(years):
            a = agg.get((c, y))
            rows.append(
                {
                    "product_code": c,
                    "year": y,
                    "payments": a["payments"] if a else 0,
                    "amount_usd": str(a["amount"]) if a else "0.00",
                    "studies": len(a["studies"]) if a else 0,
                    "manufacturers": len(a["mfrs"]) if a else 0,
                    "coverage": cov,
                }
            )
    return rows


def write_csv(rows: list[dict], path: Path) -> Path:
    tmp = path.with_suffix(".tmp")
    with open(tmp, "w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=COLUMNS)
        w.writeheader()
        w.writerows(rows)
    tmp.replace(path)
    return path


def main() -> int:
    import json

    import resolve
    from common_args import EXIT_OK, parse_args
    from transform import stage_year

    a = parse_args(__doc__)
    info = json.loads((a.raw_dir / "fetch_info.json").read_text())
    research = sorted((e for e in info if e["key"].startswith("research-")), key=lambda e: e["year"])
    payments: list[R.Payment] = []
    for e in research:
        payments.extend(stage_year(a.raw_dir / e["file"], e["sha256"], a.source_dir / "stage"))
    ids = {mm.pdi.lookup_id for p in payments for mm in p.mentions if mm.pdi.lookup_id}
    gudid = resolve.resolve_gudid(ids, a.source_dir / "cache" / "gudid_resolution.json")
    rows = build_rows(payments, gudid, [int(e["year"]) for e in research])
    out = write_csv(rows, a.out_dir / "category_year.csv")
    print(f"wrote {out}: {len(rows):,} rows, {len({r['product_code'] for r in rows})} codes", flush=True)
    return EXIT_OK


if __name__ == "__main__":
    import sys

    sys.exit(main())
