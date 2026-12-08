"""Measure how Open Payments NCT ids connect to the clinical-trials KG and to papers.

(a) NCT -> clinical-trials-kg study IRI exists (local Fuseki :3032, read-only)
(b) that study's ex:hasReference -> ex:publication (PMIDs registered on ClinicalTrials.gov)
(c) NCT mentioned by in-vitro PubMed papers in the local integrated KG (:3031, pmx:relatedTrial)

Usage: python nct_overlap.py --ncts distinct_ncts.csv --out nct_overlap.csv
"""

from __future__ import annotations

import argparse
import csv
import time

import requests

CT = "http://localhost:3032/clinical-trials/sparql"
MDKG = "http://localhost:3031/mdkg-integrated/sparql"
CTNS = "https://bmedesign.org/clinical-trials-kg/"
Q_CT = """PREFIX ct: <%sns/>
SELECT ?s (COUNT(DISTINCT ?pub) AS ?pubs) WHERE {
  VALUES ?s { %s }
  ?s a ?t .
  OPTIONAL { ?s ct:hasReference/ct:publication ?pub }
} GROUP BY ?s"""
Q_PMX = """SELECT ?t (COUNT(DISTINCT ?p) AS ?papers) WHERE {
  VALUES ?t { %s } ?p <http://medicaldevice.com/ontology/pubmed/relatedTrial> ?t } GROUP BY ?t"""


def q(endpoint: str, query: str, tries: int = 5) -> list[dict]:
    for t in range(tries):
        try:
            r = requests.post(
                endpoint,
                data={"query": query},
                headers={"Accept": "application/sparql-results+json"},
                timeout=300,
            )
            r.raise_for_status()
            return r.json()["results"]["bindings"]
        except requests.RequestException:
            if t == tries - 1:
                raise
            time.sleep(5 * (t + 1))
    return []


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--ncts", required=True)
    ap.add_argument("--out", required=True)
    args = ap.parse_args()
    rows = list(csv.DictReader(open(args.ncts)))
    ncts = [r["nct"] for r in rows]
    in_ct, pubs, pmx = {}, {}, {}
    for k in range(0, len(ncts), 50):
        b = ncts[k : k + 50]
        vals = " ".join(f"<{CTNS}id/study/{n}>" for n in b)
        for x in q(CT, Q_CT % (CTNS, vals)):
            n = x["s"]["value"].rsplit("/", 1)[1]
            in_ct[n] = True
            pubs[n] = int(x["pubs"]["value"])
        vals = " ".join(f"<https://clinicaltrials.gov/study/{n}>" for n in b)
        for x in q(MDKG, Q_PMX % vals):
            pmx[x["t"]["value"].rsplit("/", 1)[1]] = int(x["papers"]["value"])
        time.sleep(0.2)
    with open(args.out, "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(
            [
                "nct",
                "rows",
                "device_rows",
                "amount",
                "in_clinical_trials_kg",
                "ct_registered_pubmed_refs",
                "invitro_pubmed_papers",
            ]
        )
        for r in rows:
            n = r["nct"]
            w.writerow(
                [
                    n,
                    r["rows"],
                    r["device_rows"],
                    r["amount"],
                    int(in_ct.get(n, False)),
                    pubs.get(n, 0),
                    pmx.get(n, 0),
                ]
            )
    print(
        "ncts",
        len(ncts),
        "in_ct",
        len(in_ct),
        "with_refs",
        sum(1 for v in pubs.values() if v),
        "pmx",
        len(pmx),
    )


if __name__ == "__main__":
    main()
