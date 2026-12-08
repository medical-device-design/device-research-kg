"""Build the open_payments human spot-check sheet (ladder step 5) from the loaded graph.

50 payments drawn with a fixed seed from every op:ResearchPayment on :3040. For each one the reviewer
checks up to three claims against the official sources and writes Y / N / U (unsure) in the *_ok columns:

  payment_ok   amount, date, manufacturer, device name(s) match the CMS record (cms_record_url)
  device_ok    the GUDID device at accessgudid_url has this DI and its product code is graph_product_codes
  trial_ok     clinicaltrials_url is the study named in the payment (title / sponsor plausibly match)

The sheet shows only the values a reviewer must compare, not how they were linked; graph IRIs are kept in
a separate key file (open_payments_key.json) so the scorer can trace errors.

Usage (VM): python eval/review/make_open_payments_sheet.py [--endpoint http://localhost:3040/open_payments/sparql]
"""

from __future__ import annotations

import argparse
import csv
import json
import random
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from common.sparql import SparqlClient  # noqa: E402

SEED = 20261210
N = 50
PFX = """PREFIX op: <https://bmedesign.org/open-payments-kg/ns/>
PREFIX rdfs: <http://www.w3.org/2000/01/rdf-schema#>
PREFIX core: <https://bmedesign.org/core/ns/>
"""
DETAIL = (
    PFX
    + """SELECT ?p ?rid ?year ?date ?usd ?url ?mfr ?pre ?nct ?ct ?study
  (GROUP_CONCAT(DISTINCT ?pname; separator=" | ") AS ?products)
  (GROUP_CONCAT(DISTINCT ?di; separator=" | ") AS ?dis)
  (GROUP_CONCAT(DISTINCT ?code; separator=" | ") AS ?codes) WHERE {
  VALUES ?p { %s }
  ?p core:sourceRecordId ?rid ; op:programYear ?year ; op:amountUSD ?usd ; core:sourceUrl ?url ;
     op:paidBy/rdfs:label ?mfr ; op:preclinicalResearch ?pre .
  OPTIONAL { ?p op:paymentDate ?date }
  OPTIONAL { ?p op:forStudy ?s . ?s rdfs:label ?study . OPTIONAL { ?s op:nctId ?nct } OPTIONAL { ?s op:clinicalTrialsStudy ?ct } }
  ?p op:mentionsDevice ?m . OPTIONAL { ?m op:productName ?pname }
  OPTIONAL { ?m op:udiIdentifier ?u ; op:normalizedDI ?di .
             OPTIONAL { ?m op:ofProduct ?prod . ?l a op:ProductCodeLink ; op:linkSubject ?prod ; op:productCode ?code } }
} GROUP BY ?p ?rid ?year ?date ?usd ?url ?mfr ?pre ?nct ?ct ?study"""
)
FIELDS = [
    "item",
    "program_year",
    "cms_record_url",
    "manufacturer",
    "amount_usd",
    "payment_date",
    "device_names",
    "preclinical",
    "payment_ok",
    "device_di",
    "accessgudid_url",
    "graph_product_codes",
    "device_ok",
    "nct",
    "clinicaltrials_url",
    "study_name",
    "trial_ok",
    "reviewer",
    "note",
]


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--endpoint", default="http://localhost:3040/open_payments/sparql")
    ap.add_argument("--out", default=str(ROOT / "eval" / "review" / "open_payments.csv"))
    a = ap.parse_args()
    c = SparqlClient(a.endpoint, timeout=600, min_interval=0)
    pays = sorted(r["p"] for r in c.select(PFX + "SELECT ?p WHERE { ?p a op:ResearchPayment }"))
    pick = random.Random(SEED).sample(pays, N)
    rows = {r["p"]: r for r in c.select(DETAIL % " ".join(f"<{p}>" for p in pick))}
    key, out = {}, []
    for i, p in enumerate(pick, start=1):
        r = rows[p]
        item = f"OP-{i:02d}"
        di = (r.get("dis") or "").split(" | ")[0]
        key[item] = {"payment": p, "record_id": r["rid"], "study_ct": r.get("ct")}
        out.append(
            {
                "item": item,
                "program_year": r["year"],
                "cms_record_url": r["url"],
                "manufacturer": r["mfr"],
                "amount_usd": r["usd"],
                "payment_date": r.get("date", ""),
                "device_names": r.get("products", ""),
                "preclinical": r["pre"],
                "payment_ok": "",
                "device_di": di,
                "accessgudid_url": f"https://accessgudid.nlm.nih.gov/devices/{di}" if di else "",
                "graph_product_codes": r.get("codes", "") if di else "",
                "device_ok": "" if di else "n/a",
                "nct": r.get("nct", "") if r.get("ct") else "",
                "clinicaltrials_url": f"https://clinicaltrials.gov/study/{r['nct']}" if r.get("ct") else "",
                "study_name": r.get("study", ""),
                "trial_ok": "" if r.get("ct") else "n/a",
                "reviewer": "",
                "note": "",
            }
        )
    with open(a.out, "w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=FIELDS)
        w.writeheader()
        w.writerows(out)
    Path(a.out).with_name("open_payments_key.json").write_text(
        json.dumps({"seed": SEED, "n": N, "population": len(pays), "items": key}, indent=1)
    )
    print(f"wrote {a.out}: {N} of {len(pays):,} payments (seed {SEED})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
