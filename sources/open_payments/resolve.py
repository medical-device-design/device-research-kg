"""Exact-identifier resolution against existing graphs (read-only), with an on-disk cache.

* GUDID (FRINK medical-device-kg): PDI lookup id -> ex:UDIIdentifier (exact ``ex:identifierId`` match)
  -> every GUDID device record of that identifier (``ex:belongsToDevice`` and the reverse
  ``ex:hasIdentifier``: one DI can be shared by several device records) -> ex:hasProductCode. Polite: <=150 VALUES per query, >=2.5 s apart, backoff.
* clinical-trials-kg (VM Fuseki :3032): NCT -> study exists? + registered references with PMIDs.

Offline tests set ``OP_GUDID_FIXTURE`` / ``OP_CT_FIXTURE`` to JSON files with the same shape as the
cache entries, so no network is needed.
"""

from __future__ import annotations

import json
import os
import time
from pathlib import Path

from common.manifest import utc_now_iso, write_json_atomic
from common.sparql import SparqlClient, endpoint, values_batches

CT_ENDPOINT = os.environ.get("OP_CT_ENDPOINT", "http://localhost:3032/clinical-trials/sparql")
CACHE_MAX_AGE_DAYS = float(os.environ.get("OP_RESOLUTION_CACHE_DAYS", "7"))

GUDID_Q = """PREFIX ex: <https://bmedesign.org/medical-device-kg/ns/>
SELECT ?id ?u ?ag ?d ?pc WHERE {
  VALUES ?id { %s }
  ?u ex:identifierId ?id ; ex:issuingAgency ?ag .
  OPTIONAL { { ?u ex:belongsToDevice ?d } UNION { ?d ex:hasIdentifier ?u }
             OPTIONAL { ?d ex:hasProductCode ?pc } }
}"""
GUDID_QUERY_VERSION = 2  # cache entries from an older query are re-resolved
CT_Q = """PREFIX ct: <https://bmedesign.org/clinical-trials-kg/ns/>
SELECT ?s ?pmid ?type WHERE {
  VALUES ?s { %s }
  ?s a ct:ClinicalStudy .
  OPTIONAL { ?s ct:hasReference ?r . ?r ct:publication ?pub . ?pub ct:pmid ?pmid .
             OPTIONAL { ?r ct:referenceType ?type } }
}"""


def _fresh(entry: dict) -> bool:
    try:
        t = time.mktime(time.strptime(entry["checked_at"], "%Y-%m-%dT%H:%M:%SZ"))
    except (KeyError, ValueError):
        return False
    return (time.time() - t) / 86400 < CACHE_MAX_AGE_DAYS


def _load(path: Path) -> dict:
    return json.loads(path.read_text()) if path.exists() else {}


def _fresh_gudid(entry: dict) -> bool:
    return entry.get("query_version") == GUDID_QUERY_VERSION and _fresh(entry)


def resolve_gudid(ids: set[str], cache_path: Path) -> dict[str, dict]:
    """{lookup_id: {checked_at, hits: [{udi, agency, device, product_code}]}} for every id."""
    fixture = os.environ.get("OP_GUDID_FIXTURE")
    if fixture:
        data = json.loads(Path(fixture).read_text())
        return {i: data.get(i, {"checked_at": utc_now_iso(), "hits": []}) for i in ids}
    cache = _load(cache_path)
    todo = sorted(i for i in ids if not (i in cache and _fresh_gudid(cache[i])))
    if todo:
        client = SparqlClient(endpoint("frink"), timeout=180)
        for batch in values_batches(todo, 150):
            now = utc_now_iso()
            found: dict[str, list] = {i: [] for i in batch}
            vals = " ".join(json.dumps(i) for i in batch)
            for row in client.select(GUDID_Q % vals):
                found[row["id"]].append(
                    {
                        "udi": row["u"],
                        "agency": row["ag"],
                        "device": row.get("d"),
                        "product_code": row.get("pc"),
                    }
                )
            for i, hits in found.items():
                uniq = {json.dumps(h, sort_keys=True) for h in hits}
                cache[i] = {
                    "checked_at": now,
                    "query_version": GUDID_QUERY_VERSION,
                    "hits": [json.loads(h) for h in sorted(uniq)],
                }
            write_json_atomic(cache_path, cache)
            print(f"GUDID resolution {len(cache)} cached ({len(todo)} queried this run)", flush=True)
    return {i: cache[i] for i in ids}


def resolve_trials(ncts: set[str], cache_path: Path) -> dict[str, dict]:
    """{nct: {checked_at, in_ct: bool|None, refs: [{pmid, type}]}}; in_ct None = endpoint unavailable."""
    fixture = os.environ.get("OP_CT_FIXTURE")
    if fixture:
        data = json.loads(Path(fixture).read_text())
        return {n: data.get(n, {"checked_at": utc_now_iso(), "in_ct": False, "refs": []}) for n in ncts}
    cache = _load(cache_path)
    todo = sorted(n for n in ncts if not (n in cache and _fresh(cache[n])))
    if todo:
        client = SparqlClient(CT_ENDPOINT, timeout=300, min_interval=0.1)
        try:
            for batch in values_batches(todo, 100):
                now = utc_now_iso()
                res = {n: {"checked_at": now, "in_ct": False, "refs": []} for n in batch}
                vals = " ".join(f"<https://bmedesign.org/clinical-trials-kg/id/study/{n}>" for n in batch)
                for row in client.select(CT_Q % vals):
                    n = row["s"].rsplit("/", 1)[1]
                    res[n]["in_ct"] = True
                    if row.get("pmid"):
                        ref = {"pmid": row["pmid"], "type": row.get("type")}
                        if ref not in res[n]["refs"]:
                            res[n]["refs"].append(ref)
                cache.update(res)
                write_json_atomic(cache_path, cache)
        except Exception as e:  # noqa: BLE001 - endpoint down: no study links this run, reported
            print(f"clinical-trials-kg unavailable ({e}); NCT links limited to cached entries", flush=True)
    return {n: cache.get(n, {"checked_at": None, "in_ct": None, "refs": []}) for n in ncts}
