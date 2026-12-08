"""Resolve Open Payments device PDIs to GUDID UDI identifiers on FRINK (exact identifierId match).

Input: distinct_pdis.csv from eda_scan.py. Output: pdi_resolution.csv with one row per
(lookup id, udi identifier IRI, device IRI, product code IRI). Unresolved ids get a row
with empty IRIs. Polite: <=200 VALUES per query, sleep between batches, back off on 429/5xx.

Usage: python resolve_frink.py --pdis distinct_pdis.csv --out pdi_resolution.csv
"""

from __future__ import annotations

import argparse
import csv
import json
import time

import requests

ENDPOINT = "https://apps.okn.us/medical-device-kg/sparql"
QUERY = """PREFIX ex: <https://bmedesign.org/medical-device-kg/ns/>
SELECT ?id ?u ?ag ?d ?pc WHERE {
  VALUES ?id { %s }
  ?u ex:identifierId ?id ; ex:issuingAgency ?ag .
  OPTIONAL { ?u ex:belongsToDevice ?d . OPTIONAL { ?d ex:hasProductCode ?pc } }
}"""


def lookup_id(row: dict) -> str | None:
    """The identifierId string to look up in GUDID for one raw PDI row."""
    cls = row["class"]
    if row["di14"]:
        return row["di14"]
    if cls == "other_non_numeric":
        return row["raw_pdi"].strip().upper()
    if cls == "bad_check_digit":  # probe only: never linked, but measure whether GUDID knows it
        return row["raw_pdi"].strip().zfill(14)
    return None


def sparql(q: str, session: requests.Session, tries: int = 6) -> list[dict]:
    delay = 5.0
    for _ in range(tries):
        r = session.post(
            ENDPOINT, data={"query": q}, headers={"Accept": "application/sparql-results+json"}, timeout=180
        )
        if r.status_code == 200:
            return r.json()["results"]["bindings"]
        if r.status_code in (429, 500, 502, 503, 504):
            wait = float(r.headers.get("Retry-After", delay))
            time.sleep(wait)
            delay *= 2
            continue
        r.raise_for_status()
    raise RuntimeError("FRINK query failed after retries")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--pdis", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--batch", type=int, default=150)
    ap.add_argument("--sleep", type=float, default=2.5)
    args = ap.parse_args()
    rows = list(csv.DictReader(open(args.pdis)))
    ids = sorted({i for i in (lookup_id(r) for r in rows) if i})
    s = requests.Session()
    s.headers["User-Agent"] = "device-research-kg/0.1 (academic research; open_payments resolver)"
    found: dict[str, list] = {}
    for k in range(0, len(ids), args.batch):
        batch = ids[k : k + args.batch]
        values = " ".join(json.dumps(i) for i in batch)
        for b in sparql(QUERY % values, s):
            found.setdefault(b["id"]["value"], []).append(
                (
                    b["u"]["value"],
                    b["ag"]["value"],
                    b.get("d", {}).get("value", ""),
                    b.get("pc", {}).get("value", ""),
                )
            )
        time.sleep(args.sleep)
        print(f"{k + len(batch)}/{len(ids)} resolved so far: {len(found)}", flush=True)
    with open(args.out, "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["lookup_id", "udi_identifier_iri", "issuing_agency", "device_iri", "product_code_iri"])
        for i in ids:
            for t in sorted(set(found.get(i, []))) or [("", "", "", "")]:
                w.writerow([i, *t])


if __name__ == "__main__":
    main()
