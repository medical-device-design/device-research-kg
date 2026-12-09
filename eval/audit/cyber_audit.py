"""Independent audit of the device_cyber graph against live NVD, CISA KEV and the cisagov/CSAF repo.

1. Every CVE in the graph (532) is fetched from the live NVD API 2.0 (one request per CVE, 6.5 s apart
   without an API key, cached). Compared: in NVD, published date, NVD CWE set, NVD max CVSS v3 base score,
   vulnStatus; the KEV flag and date against the live KEV JSON. Each difference is classified with the
   builder's raw NVD snapshot as tie-breaker: graph == snapshot != live -> changed upstream; graph !=
   snapshot -> our defect.
2. Every advisory (193) is compared with its CSAF JSON at the pinned commit and at current HEAD of
   cisagov/CSAF: id, title, dates, version, revision count, CVE set, vendor and product names, CVSS
   scores and vectors, CWE per CVE, remediation count, known_affected edges. HEAD is also listed to find
   ICSMA files the graph does not have.
"""

from __future__ import annotations

import argparse
import json
import subprocess
from collections import defaultdict
from pathlib import Path

import compare as C
from auditlib import (
    DEFAULT_SEED,
    DRKG_ROOT,
    Http,
    JsonCache,
    Sparql,
    Tallies,
    loaded_runs,
    log,
    utc_now,
    write_json,
)
from graphutil import describe, local, many, one

CY = "https://bmedesign.org/device-cyber-kg/ns/"
PREFIXES = f"PREFIX cyber: <{CY}>\n"
NVD = "https://services.nvd.nist.gov/rest/json/cves/2.0"
KEV = "https://www.cisa.gov/sites/default/files/feeds/known_exploited_vulnerabilities.json"
CSAF_REPO = "https://github.com/cisagov/CSAF"
CSAF_RAW = "https://raw.githubusercontent.com/cisagov/CSAF/{sha}/csaf_files/OT/white/{path}"


# ------------------------------------------------------------------------------------------- NVD / KEV
def nvd_live(http: Http, cache: JsonCache, cve_id: str) -> dict | None:
    key = f"nvd|{cve_id}"
    got = cache.get(key)
    if got is not None:
        return got["value"]
    r = http.get(NVD, params={"cveId": cve_id})
    r.raise_for_status()
    vulns = r.json().get("vulnerabilities") or []
    val = {"fetched_at": utc_now(), "cve": vulns[0]["cve"] if vulns else None}
    cache.put(key, val)
    return val


def graph_cves(sp: Sparql) -> dict[str, dict]:
    rows = sp.select(PREFIXES + "SELECT ?v ?id WHERE { ?v a cyber:Vulnerability ; cyber:cveId ?id }")
    iris = {r["id"]: r["v"] for r in rows}
    nodes = describe(sp, list(iris.values()))
    return {cid: nodes[iri] for cid, iri in iris.items()}


def audit_cves(sp: Sparql, work: Path, cache: JsonCache, limit: int) -> dict:
    run_id = (DRKG_ROOT / "device_cyber" / "latest").resolve().name
    snap_dir = DRKG_ROOT / "device_cyber" / "raw" / run_id / "nvd"
    g = graph_cves(sp)
    ids = sorted(g)
    if limit:
        ids = ids[:limit]
    log(f"cyber: {len(g)} CVEs in graph; auditing {len(ids)} against live NVD (6.5 s apart)")
    kev_http = Http(min_interval=1.0)
    kev = kev_http.get(KEV).json()
    kev_by = {v["cveID"]: v for v in kev.get("vulnerabilities", [])}
    snap_kev_files = sorted((DRKG_ROOT / "device_cyber" / "raw" / run_id / "kev").glob("*.json"))
    snap_kev = {}
    if snap_kev_files:
        snap_kev = {
            v["cveID"]: v for v in json.loads(snap_kev_files[0].read_text()).get("vulnerabilities", [])
        }
    http = Http(min_interval=6.5, timeout=60, max_tries=8)
    t = Tallies()
    changed_upstream = []
    for n, cid in enumerate(ids, 1):
        if n % 50 == 0:
            log(f"  NVD {n}/{len(ids)}")
        node = g[cid]
        live_raw = nvd_live(http, cache, cid)
        live = C.nvd_extract(live_raw["cve"]) if live_raw and live_raw.get("cve") else None
        snap_path = snap_dir / f"{cid}.json"
        snap = C.MISSING
        if snap_path.exists():
            sj = json.loads(snap_path.read_text())
            snap = C.nvd_extract(sj.get("cve") or sj) if (sj.get("cve") or sj.get("id")) else None
        g_in = one(node, "inNvd") == "true"
        t.add("in_nvd", g_in == (live is not None), cve=cid, graph=g_in, live=live is not None)
        if live is None:
            continue

        def snap_v(k, snap=snap):
            return C.MISSING if snap is C.MISSING else (None if snap is None else snap[k])

        g_cwes = sorted(local(w) for w in many(node, "nvdWeakness"))
        checks = [
            (
                "nvd_published",
                C.graph_ts(one(node, "nvdPublished")),
                snap_v("published"),
                live["published"],
                None,
            ),
            ("nvd_cwe_set", g_cwes, snap_v("cwes"), live["cwes"], None),
            (
                "nvd_cvss_v3_max_base_score",
                one(node, "nvdCvssV3"),
                snap_v("max_v3"),
                live["max_v3"],
                lambda a, b: (a is None and b is None)
                or (a is not None and b is not None and C.decimal_equal(a, b)),
            ),
            ("nvd_status", one(node, "nvdStatus"), snap_v("status"), live["status"], None),
        ]
        for fld, gv, sv, lv, eq in checks:
            eq = eq or (lambda a, b: a == b)
            cls = C.classify_upstream(gv, sv, lv, eq)
            ok = cls == "match"
            ev = {
                "cve": cid,
                "graph": gv,
                "snapshot": None if sv is C.MISSING else sv,
                "live": lv,
                "classification": cls,
                "graph_lastModified": C.graph_ts(one(node, "nvdLastModified")),
                "live_lastModified": live["last_modified"],
            }
            t.add(fld, ok, **ev)
            if cls == "changed_upstream":
                changed_upstream.append(ev)
        # lastModified moved since our snapshot: informational
        t.add(
            "nvd_unchanged_since_snapshot",
            C.graph_ts(one(node, "nvdLastModified")) == live["last_modified"],
            cve=cid,
            graph=C.graph_ts(one(node, "nvdLastModified")),
            live=live["last_modified"],
            classification="changed_upstream",
        )
        # KEV
        g_kev = one(node, "knownExploited") == "true"
        l_kev = cid in kev_by
        s_kev = (cid in snap_kev) if snap_kev else C.MISSING
        cls = C.classify_upstream(g_kev, s_kev, l_kev)
        t.add(
            "kev_flag",
            cls == "match",
            cve=cid,
            graph=g_kev,
            snapshot=None if s_kev is C.MISSING else s_kev,
            live=l_kev,
            classification=cls,
        )
        if l_kev or g_kev:
            gd = one(node, "kevDateAdded")
            ld = (kev_by.get(cid) or {}).get("dateAdded")
            t.add("kev_date_added", gd == ld, cve=cid, graph=gd, live=ld)
    result = {
        "graph_cves": len(g),
        "audited": len(ids),
        "snapshot_dir": str(snap_dir),
        "kev_catalog_version": kev.get("catalogVersion"),
        "kev_live_count": kev.get("count"),
        "fields": t.summary(),
        "changed_upstream": changed_upstream,
        "nvd_http": http.stats,
    }
    # NVD vector vs CSAF vector (graph stores only the CSAF vectors and the NVD base score)
    vec = sp.select(
        PREFIXES + "SELECT ?id ?vec WHERE { ?v cyber:cveId ?id ; cyber:hasScore ?s . ?s cyber:vector ?vec }"
    )
    g_vec = defaultdict(set)
    for r in vec:
        g_vec[r["id"]].add(r["vec"])
    vt = Tallies()
    for cid in ids:
        lr = cache.get_value(f"nvd|{cid}")
        if not lr or not lr.get("cve"):
            continue
        lv = set(C.nvd_extract(lr["cve"])["vectors"])
        gv = {v for v in g_vec.get(cid, set()) if v.startswith("CVSS:3")}
        if not lv or not gv:
            vt.add("csaf_v3_vector_in_nvd_v3_vectors", None)
            continue
        vt.add(
            "csaf_v3_vector_in_nvd_v3_vectors",
            bool(gv & lv),
            cve=cid,
            csaf=sorted(gv),
            nvd=sorted(lv),
            classification="source_data_quirk (CISA and NVD score independently)",
        )
    result["vector_agreement_informational"] = vt.summary()
    return result


# ------------------------------------------------------------------------------------------- CSAF
def git_head(repo: str) -> str:
    out = subprocess.run(
        ["git", "ls-remote", repo, "refs/heads/develop"], capture_output=True, text=True, timeout=120
    )
    return out.stdout.split()[0]


def list_icsma_at(sha: str, work: Path) -> list[str]:
    """ICSMA paths at a commit via a blob-less, tree-only clone (no GitHub REST API)."""
    d = work / "csaf-tree"
    if not (d / ".git").exists():
        subprocess.run(
            [
                "git",
                "clone",
                "-q",
                "--filter=blob:none",
                "--no-checkout",
                "--depth",
                "1",
                "--branch",
                "develop",
                CSAF_REPO,
                str(d),
            ],
            check=True,
            timeout=900,
        )
    subprocess.run(
        ["git", "-C", str(d), "fetch", "-q", "--depth", "1", "origin", sha], check=True, timeout=900
    )
    out = subprocess.run(
        ["git", "-C", str(d), "ls-tree", "-r", "--name-only", sha], capture_output=True, text=True, check=True
    ).stdout.splitlines()
    return sorted(p for p in out if "icsma" in p.lower() and p.endswith(".json"))


def csaf_doc(http: Http, cache: JsonCache, sha: str, path: str) -> dict | None:
    key = f"csaf|{sha}|{path}"
    got = cache.get(key)
    if got is not None:
        return got["value"]
    r = http.get(CSAF_RAW.format(sha=sha, path=path))
    if r.status_code == 404:
        val = None
    else:
        r.raise_for_status()
        val = r.json()
    cache.put(key, val)
    return val


def graph_advisories(sp: Sparql) -> dict[str, dict]:
    rows = sp.select(PREFIXES + "SELECT ?a ?id WHERE { ?a a cyber:Advisory ; cyber:advisoryId ?id }")
    iris = {r["id"]: r["a"] for r in rows}
    nodes = describe(sp, list(iris.values()))
    per = {aid: {"node": nodes[iri], "iri": iri} for aid, iri in iris.items()}
    q = {
        "cves": "SELECT ?a ?x WHERE { ?a a cyber:Advisory ; cyber:hasVulnerability/cyber:cveId ?x }",
        "vendors": "SELECT ?a ?x WHERE { ?a a cyber:Advisory ; cyber:concernsVendor/cyber:nameAsPublished ?x }",
        "products": "SELECT ?a ?x WHERE { ?a a cyber:Advisory ; cyber:hasAffectedProduct/cyber:ofProduct/cyber:productName ?x }",
        "remediations": "SELECT ?a ?x WHERE { ?x a cyber:Remediation ; cyber:inAdvisory ?a }",
        "affected": "SELECT ?a ?x WHERE { ?a a cyber:Advisory ; cyber:hasAffectedProduct ?x }",
        "scores": """SELECT ?a ?x WHERE { ?v cyber:cveId ?id ; cyber:hasScore ?s . ?s cyber:inAdvisory ?a ;
                     cyber:cvssVersion ?ver ; cyber:baseScore ?b . OPTIONAL { ?s cyber:vector ?vec }
                     BIND(CONCAT(?id, "|", ?ver, "|", STR(?b), "|", COALESCE(?vec, "")) AS ?x) }""",
        "affects": """SELECT ?a ?x WHERE { ?v cyber:cveId ?id ; cyber:affects ?ap . ?ap cyber:inAdvisory ?a ;
                      cyber:csafProductId ?pid BIND(CONCAT(?id, "|", ?pid) AS ?x) }""",
        "cwe": """SELECT ?a ?x WHERE { ?a cyber:hasVulnerability ?v . ?v cyber:cveId ?id ; cyber:hasWeakness ?w .
                  ?w cyber:cweId ?c BIND(CONCAT(?id, "|", ?c) AS ?x) }""",
    }
    by_iri = {v["iri"]: k for k, v in per.items()}
    for name, query in q.items():
        acc = defaultdict(list)
        for r in sp.select(PREFIXES + query):
            acc[r["a"]].append(r["x"])
        for iri, vals in acc.items():
            if iri in by_iri:
                per[by_iri[iri]][name] = vals
    return per


def _score_key(cve: str, ver: str, score, vec) -> str:
    return f"{cve}|{ver}|{C.Decimal(str(score)).quantize(C.Decimal('0.1'))}|{vec or ''}"


def compare_advisory(t: Tallies, aid: str, g: dict, doc: dict, tag: str) -> None:
    x = C.csaf_extract(doc)
    n = g["node"]

    def chk(field, exp, got, ok=None, **extra):
        t.add(
            f"{tag}:{field}", (exp == got) if ok is None else ok, advisory=aid, csaf=exp, graph=got, **extra
        )

    chk("advisory_id", x["id"], one(n, "advisoryId"))
    chk("title", x["title"], one(n, "title"), ok=C.norm_ws(one(n, "title")) == x["title"])
    chk("initial_release_date", x["initial"], one(n, "initialReleaseDate"))
    chk("current_release_date", x["current"], one(n, "currentReleaseDate"))
    chk("document_version", x["version"], one(n, "documentVersion"))
    chk("revision_count", x["revisions"], int(one(n, "revisionCount") or -1))
    chk("cve_set", x["cves"], sorted(set(g.get("cves", []))))
    g_vendors = {C.norm_name(v) for v in g.get("vendors", [])}
    exp_vendors = {C.norm_name(v) for v in x["vendors"]}
    chk("vendor_names", sorted(exp_vendors), sorted(g_vendors), ok=exp_vendors <= g_vendors)
    exp_products = {C.norm_name(p) for _, p in x["products"]}
    g_products = {C.norm_name(p) for p in g.get("products", [])}
    chk(
        "product_names",
        sorted(exp_products),
        sorted(g_products),
        ok=exp_products == g_products,
        missing_in_graph=sorted(exp_products - g_products),
        extra_in_graph=sorted(g_products - exp_products),
    )
    chk("affected_product_leaves", x["leaves"], len(set(g.get("affected", []))))
    chk("remediation_count", x["remediations"], len(set(g.get("remediations", []))))
    exp_scores = sorted(
        _score_key(cve, ver, s, vec)
        for cve, v in x["vulns"].items()
        for ver, s, vec in v["scores"]
        if s is not None
    )
    g_scores = sorted(_score_key(*(s.split("|") + [""])[:4]) for s in g.get("scores", []))
    chk("cvss_scores_and_vectors", exp_scores, g_scores, ok=sorted(set(exp_scores)) == sorted(set(g_scores)))
    exp_aff = sorted({f"{cve}|{pid}" for cve, v in x["vulns"].items() for pid in v["known_affected"]})
    chk(
        "known_affected_edges",
        len(exp_aff),
        len(set(g.get("affects", []))),
        ok=set(exp_aff) == set(g.get("affects", [])),
    )
    exp_cwe = sorted({f"{cve}|{v['cwe']}" for cve, v in x["vulns"].items() if v["cwe"]})
    g_cwe = set(g.get("cwe", []))
    chk(
        "cwe_per_cve",
        exp_cwe,
        sorted(g_cwe & {e for e in g_cwe if e.split("|")[0] in x["vulns"]}),
        ok=set(exp_cwe) <= g_cwe,
    )


def audit_advisories(sp: Sparql, work: Path, cache: JsonCache) -> dict:
    cursor = json.loads((DRKG_ROOT / "device_cyber" / "cursor.json").read_text())
    pinned = cursor["csaf_commit"]
    head = git_head(CSAF_REPO)
    log(f"cyber: CSAF pinned {pinned[:10]}, HEAD {head[:10]}")
    g = graph_advisories(sp)
    http = Http(min_interval=0.5, timeout=60)
    res = {
        "pinned_commit": pinned,
        "head_commit": head,
        "head_equals_pinned": head == pinned,
        "graph_advisories": len(g),
    }
    t = Tallies()
    for aid in sorted(g):
        path = one(g[aid]["node"], "csafPath")
        doc = csaf_doc(http, cache, pinned, path)
        t.add("pinned:file_exists", doc is not None, advisory=aid, path=path)
        if doc is not None:
            compare_advisory(t, aid, g[aid], doc, "pinned")
        hdoc = doc if head == pinned else csaf_doc(http, cache, head, path)
        t.add("head:file_exists", hdoc is not None, advisory=aid, path=path)
        if hdoc is not None:
            compare_advisory(t, aid, g[aid], hdoc, "head")
    res["fields"] = t.summary()
    try:
        files_head = list_icsma_at(head, work)
        g_paths = {"csaf_files/OT/white/" + one(v["node"], "csafPath") for v in g.values()}
        res["icsma_files_at_head"] = len(files_head)
        res["icsma_at_head_not_in_graph"] = sorted(set(files_head) - g_paths)
        res["graph_paths_not_at_head"] = sorted(g_paths - set(files_head))
    except Exception as e:  # noqa: BLE001 - recorded, not hidden
        res["icsma_listing_error"] = repr(e)
    res["csaf_http"] = http.stats
    return res


def run(args) -> dict:
    work = Path(args.work_dir)
    cache = JsonCache(work / "cache" / "device_cyber", refresh=args.refresh)
    sp = Sparql(f"{args.endpoint_base}/device_cyber/sparql")
    out = {"source": "device_cyber", "started": utc_now()}
    out["graph_run_id"] = loaded_runs().get("device_cyber")
    out["advisories"] = audit_advisories(sp, work, cache)
    write_json(work / "results" / "device_cyber.partial.json", out)
    out["cves"] = audit_cves(sp, work, cache, args.nvd_limit)
    out["finished"] = utc_now()
    return out


def main(argv=None) -> dict:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--work-dir", required=True)
    ap.add_argument("--endpoint-base", default="http://localhost:3040")
    ap.add_argument("--seed", type=int, default=DEFAULT_SEED)
    ap.add_argument("--refresh", action="store_true")
    ap.add_argument("--nvd-limit", type=int, default=0)
    args = ap.parse_args(argv)
    res = run(args)
    write_json(Path(args.work_dir) / "results" / "device_cyber.json", res)
    return res


if __name__ == "__main__":
    main()
