"""Record-level trace: raw files -> graph, field by field, with readers INDEPENDENT of csaf.py / cwe.py.

For every advisory (or a seeded sample) the CSAF JSON is read here with plain json and compared with the
graph through SPARQL: release dates, revisions (number + date), the product tree (product id, full name,
vendor as published, product name, version), every CVE with its CWE, every CVSS score (vector + base
score) per advisory, every remediation (category, text, URL, product ids) and the known_affected set.
For a seeded sample of CVEs the NVD fields are compared with the cached NVD JSON, and every CWE parent link
(skos:broader) with ChildOf (view 1000) read from the MITRE XML with ElementTree.

The graph side is any `select(query) -> list[dict]`: rdflib in validate.py / CI, Fuseki :3040 on the VM:

  python sources/device_cyber/record_trace.py --raw-dir <raw> --endpoint http://localhost:3040/device_cyber/sparql \
      [--advisories all|N] [--nvd-sample 100] [--seed 20261209] [--out trace.json]
"""

from __future__ import annotations

import argparse
import json
import random
import re
import sys
import zipfile
from collections import Counter, defaultdict
from decimal import Decimal
from pathlib import Path
from xml.etree import ElementTree as ET

PFX = """PREFIX rdfs: <http://www.w3.org/2000/01/rdf-schema#>
PREFIX skos: <http://www.w3.org/2004/02/skos/core#>
PREFIX cyber: <https://bmedesign.org/device-cyber-kg/ns/>
"""
EMAIL = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
SEED = 20261209


def norm_text(s: str | None) -> str:
    """Compare free text modulo whitespace and the e-mail scrub the graph applies (D9)."""
    return " ".join(EMAIL.sub("[e-mail removed]", s or "").split())


def norm_opt(s: str | None) -> str | None:
    return norm_text(s) or None


def expected_url(u: str | None) -> str | None:
    """The graph keeps a remediation URL only if it is an http(s) IRI without spaces or <>"{}|^`\\
    (xsd:anyURI); mailto: links are support e-mail addresses and are dropped with them (D9)."""
    u = (u or "").strip()
    if not u.lower().startswith(("http://", "https://")) or any(c in u for c in ' <>"{}|^`\\'):
        return None
    return u


def norm_name(s: str | None) -> str:
    # letters and digits, '+' read as 'plus' ('Discovery XR656+' = 'Discovery XR656 Plus' != 'Discovery XR656')
    return re.sub(r"[^a-z0-9]+", "", (s or "").lower().replace("+", "plus"))


def day(s: str | None) -> str | None:
    return s[:10] if s else None


# --- independent raw readers ------------------------------------------------------------------
def read_csaf(path: Path) -> dict:
    d = json.loads(path.read_text(encoding="utf-8"))
    tr = d["document"]["tracking"]
    leaves = {}

    def walk(branches, ctx):
        for b in branches or []:
            c = {**ctx, b.get("category"): b.get("name")}
            if "product" in b:
                p = b["product"]
                leaves[p["product_id"]] = {
                    "name": norm_opt(p.get("name")),
                    "vendor": norm_opt(c.get("vendor")),
                    "product": norm_opt(c.get("product_name") or c.get("product_family")),
                    "version": norm_opt(c.get("product_version") or c.get("product_version_range")),
                }
            walk(b.get("branches"), c)

    walk(d.get("product_tree", {}).get("branches"), {})
    for p in d.get("product_tree", {}).get("full_product_names", []) or []:
        leaves.setdefault(
            p["product_id"], {"name": p.get("name"), "vendor": None, "product": None, "version": None}
        )
    vulns = []
    for v in d.get("vulnerabilities", []):
        scores = []
        for s in v.get("scores", []):
            for k, c in s.items():
                if k.startswith("cvss"):
                    scores.append((v["cve"], c.get("vectorString"), Decimal(str(c["baseScore"]))))
        rems = [
            (v["cve"], r["category"], norm_text(r.get("details")), frozenset(r.get("product_ids") or []),
             expected_url(r.get("url")))
            for r in v.get("remediations", [])
        ]  # fmt: skip
        vulns.append({
            "cve": v["cve"],
            "cwe": (v.get("cwe") or {}).get("id"),
            "scores": scores,
            "remediations": rems,
            "known_affected": set(v.get("product_status", {}).get("known_affected", []) or []),
            "urls_dropped": sum(1 for r in v.get("remediations", []) if r.get("url") and not expected_url(r["url"])),
        })  # fmt: skip
    return {
        "id": tr["id"],
        "initial": day(tr.get("initial_release_date")),
        "current": day(tr.get("current_release_date")),
        "revisions": sorted(
            (str(r.get("number")), day(r.get("date"))) for r in tr.get("revision_history", [])
        ),
        "products": leaves,
        "vulns": vulns,
    }


def read_cwe_parents(zip_path: Path) -> dict[str, set[str]]:
    """CWE id -> ChildOf parents in the research view (1000), straight from the XML."""
    return {k: v for k, (kind, v) in read_cwe_catalog(zip_path).items() if kind == "Weakness"}


def read_cwe_catalog(zip_path: Path) -> dict[str, tuple[str, set[str]]]:
    """CWE id -> (element kind, ChildOf parents in view 1000) for every Weakness, Category, Grouping, View."""
    out: dict[str, tuple[str, set[str]]] = {}
    with zipfile.ZipFile(zip_path) as z:
        name = next(n for n in z.namelist() if n.endswith(".xml"))
        with z.open(name) as fh:
            for _, el in ET.iterparse(fh):
                kind = el.tag.rsplit("}", 1)[-1]
                if kind in ("Category", "Grouping", "View") and el.get("ID"):
                    out["CWE-" + el.get("ID")] = (kind, set())
                    el.clear()
                elif kind == "Weakness":
                    ps = {
                        "CWE-" + rw.get("CWE_ID")
                        for rw in el.iter()
                        if rw.tag.rsplit("}", 1)[-1] == "Related_Weakness"
                        and rw.get("Nature") == "ChildOf"
                        and rw.get("View_ID") == "1000"
                    }
                    out["CWE-" + el.get("ID")] = ("Weakness", ps)
                    el.clear()
    return out


# --- graph side (bulk queries, grouped in python) ---------------------------------------------
Q = {
    "adv": """SELECT ?id ?init ?cur ?rc WHERE { ?a cyber:advisoryId ?id ; cyber:initialReleaseDate ?init ;
              cyber:revisionCount ?rc . OPTIONAL { ?a cyber:currentReleaseDate ?cur } }""",
    "rev": """SELECT ?id ?n ?d WHERE { ?a cyber:advisoryId ?id ; cyber:hasRevision ?r . ?r cyber:revisionNumber ?n .
              OPTIONAL { ?r cyber:revisionDate ?d } }""",
    "prod": """SELECT ?id ?pid ?label ?ver ?p ?pn ?vn WHERE { ?a cyber:advisoryId ?id ; cyber:hasAffectedProduct ?ap .
              ?ap cyber:csafProductId ?pid ; rdfs:label ?label . OPTIONAL { ?ap cyber:versionSpec ?ver }
              OPTIONAL { ?ap cyber:ofProduct ?p . ?p cyber:productName ?pn ; cyber:madeBy ?v .
                         ?v cyber:nameAsPublished ?vn } }""",
    "vuln": """SELECT ?id ?cve ?cwe WHERE { ?a cyber:advisoryId ?id ; cyber:hasVulnerability ?v . ?v cyber:cveId ?cve .
              OPTIONAL { ?v cyber:hasWeakness ?w . ?w cyber:cweId ?cwe } }""",
    "score": """SELECT ?id ?cve ?vec ?b WHERE { ?v cyber:hasScore ?s ; cyber:cveId ?cve . ?s cyber:inAdvisory ?a ;
              cyber:baseScore ?b . ?a cyber:advisoryId ?id . OPTIONAL { ?s cyber:vector ?vec } }""",
    "rem": """SELECT ?id ?r ?cve ?cat ?det ?url ?pid WHERE { ?r a cyber:Remediation ; cyber:inAdvisory ?a ;
              cyber:remediates ?v ; cyber:category ?cat ; cyber:details ?det . ?a cyber:advisoryId ?id .
              ?v cyber:cveId ?cve . OPTIONAL { ?r cyber:url ?url }
              OPTIONAL { ?r cyber:appliesTo ?ap . ?ap cyber:csafProductId ?pid } }""",
    "aff": """SELECT ?id ?cve ?pid WHERE { ?v cyber:affects ?ap ; cyber:cveId ?cve . ?ap cyber:inAdvisory ?a ;
              cyber:csafProductId ?pid . ?a cyber:advisoryId ?id }""",
}


def graph_index(select) -> dict:
    g = {k: select(PFX + q) for k, q in Q.items()}
    idx: dict = defaultdict(lambda: {"revisions": [], "products": defaultdict(lambda: {"vendors": set(), "iris": set(), "pnames": set()}),
                                     "cves": set(), "cwes": defaultdict(set), "scores": [], "rems": {},
                                     "affected": defaultdict(set)})  # fmt: skip
    for r in g["adv"]:
        idx[r["id"]].update(initial=day(r["init"]), current=day(r["cur"]), revision_count=int(r["rc"]))
    for r in g["rev"]:
        idx[r["id"]]["revisions"].append((r["n"], day(r["d"])))
    for r in g["prod"]:  # one row per (affected product, product node, vendor name)
        p = idx[r["id"]]["products"][r["pid"]]
        p.update(name=r["label"], version=r["ver"])
        p.setdefault("iris", set())
        p.setdefault("pnames", set())
        if r["p"]:
            p["iris"].add(r["p"])
            p["pnames"].add(r["pn"])
        if r["vn"]:
            p["vendors"].add(r["vn"])
    for r in g["vuln"]:
        idx[r["id"]]["cves"].add(r["cve"])
        if r["cwe"]:
            idx[r["id"]]["cwes"][r["cve"]].add(r["cwe"])
    for r in g["score"]:
        idx[r["id"]]["scores"].append((r["cve"], r["vec"], Decimal(r["b"])))
    for r in g["rem"]:
        rem = idx[r["id"]]["rems"].setdefault(r["r"], {"cve": r["cve"], "cat": r["cat"], "det": norm_text(r["det"]),
                                                       "url": r["url"], "pids": set()})  # fmt: skip
        if r["pid"]:
            rem["pids"].add(r["pid"])
    for r in g["aff"]:
        idx[r["id"]]["affected"][r["cve"]].add(r["pid"])
    return idx


def compare_advisory(raw: dict, g: dict | None) -> list[str]:
    """Human-readable differences between one raw advisory and the graph ([] = identical)."""
    a = raw["id"]
    if g is None or "initial" not in g:
        return [f"{a}: advisory missing from graph"]
    errs = []
    if (raw["initial"], raw["current"]) != (g["initial"], g["current"]):
        errs.append(f"{a}: dates raw {raw['initial']}/{raw['current']} graph {g['initial']}/{g['current']}")
    if raw["revisions"] != sorted(g["revisions"]) or g["revision_count"] != len(raw["revisions"]):
        errs.append(
            f"{a}: revisions raw {raw['revisions']} graph {sorted(g['revisions'])} (count {g['revision_count']})"
        )
    if set(raw["products"]) != set(g["products"]):
        errs.append(f"{a}: product ids raw-only {sorted(set(raw['products']) - set(g['products']))} "
                    f"graph-only {sorted(set(g['products']) - set(raw['products']))}")  # fmt: skip
    for pid, rp in raw["products"].items():
        gp = g["products"].get(pid)
        if not gp:
            continue
        if rp["name"] and rp["name"] != norm_opt(gp.get("name")):
            errs.append(f"{a}/{pid}: name raw {rp['name']!r} graph {gp.get('name')!r}")
        if rp["version"] != gp.get("version"):
            errs.append(f"{a}/{pid}: version raw {rp['version']!r} graph {gp.get('version')!r}")
        if rp["product"] and (
            not gp["pnames"] or {norm_name(n) for n in gp["pnames"]} != {norm_name(rp["product"])}
        ):
            errs.append(f"{a}/{pid}: product raw {rp['product']!r} graph {sorted(gp['pnames'], key=str)!r}")
        if rp["vendor"] and rp["vendor"] not in gp["vendors"]:
            errs.append(f"{a}/{pid}: vendor raw {rp['vendor']!r} not in graph names {sorted(gp['vendors'])}")
    raw_cves = {v["cve"] for v in raw["vulns"]}
    if raw_cves != g["cves"]:
        errs.append(
            f"{a}: CVEs raw-only {sorted(raw_cves - g['cves'])} graph-only {sorted(g['cves'] - raw_cves)}"
        )
    for v in raw["vulns"]:
        if v["cwe"] and v["cwe"] not in g["cwes"].get(v["cve"], set()):
            errs.append(f"{a}/{v['cve']}: CWE {v['cwe']} not on graph vulnerability")
        ka = {p for p in v["known_affected"] if p in raw["products"]}
        if ka != g["affected"].get(v["cve"], set()):
            errs.append(
                f"{a}/{v['cve']}: known_affected raw {sorted(ka)} graph {sorted(g['affected'].get(v['cve'], set()))}"
            )
    raw_scores = Counter(s for v in raw["vulns"] for s in v["scores"])
    if raw_scores != Counter(g["scores"]):
        errs.append(f"{a}: scores differ raw-only {list((raw_scores - Counter(g['scores'])).elements())[:3]} "
                    f"graph-only {list((Counter(g['scores']) - raw_scores).elements())[:3]}")  # fmt: skip
    raw_rems = Counter((cve, cat, det, frozenset(p for p in pids if p in raw["products"]), url)
                       for v in raw["vulns"] for cve, cat, det, pids, url in v["remediations"])  # fmt: skip
    g_rems = Counter(
        (r["cve"], r["cat"], r["det"], frozenset(r["pids"]), r["url"]) for r in g["rems"].values()
    )
    if raw_rems != g_rems:
        ro, go = list((raw_rems - g_rems).elements()), list((g_rems - raw_rems).elements())
        errs.append(f"{a}: remediations differ ({len(ro)} raw-only, {len(go)} graph-only), e.g. "
                    f"raw {[(x[0], x[1], x[2][:60], sorted(x[3])) for x in ro[:1]]} "
                    f"graph {[(x[0], x[1], x[2][:60], sorted(x[3])) for x in go[:1]]}")  # fmt: skip
    return errs


def raw_data_notes(raw: dict) -> list[str]:
    """Facts about the raw file itself that the graph cannot carry (reported, not errors)."""
    out = []
    dropped = sum(v["urls_dropped"] for v in raw["vulns"])
    if dropped:
        out.append(
            f"{raw['id']}: {dropped} remediation URL(s) not http(s) IRIs (mailto:/malformed), not in graph"
        )
    for v in raw["vulns"]:
        dangling = sorted(p for p in v["known_affected"] if p not in raw["products"])
        if dangling:
            out.append(f"{raw['id']}/{v['cve']}: known_affected ids not in product tree {dangling}")
        for cve, _, _, pids, _ in v["remediations"]:
            bad = sorted(p for p in pids if p not in raw["products"])
            if bad:
                out.append(f"{raw['id']}/{cve}: remediation product ids not in product tree {bad}")
    return out


NVD_Q = """SELECT ?cve ?pub ?mod ?st ?cv WHERE { ?v cyber:cveId ?cve ; cyber:inNvd true .
           OPTIONAL { ?v cyber:nvdPublished ?pub } OPTIONAL { ?v cyber:nvdLastModified ?mod }
           OPTIONAL { ?v cyber:nvdStatus ?st } OPTIONAL { ?v cyber:nvdCvssV3 ?cv } }"""
NVD_MULTI = {
    "weakness": "SELECT ?cve ?x WHERE { ?v cyber:cveId ?cve ; cyber:nvdWeakness ?w . ?w cyber:cweId ?x }",
    "reference": "SELECT ?cve ?x WHERE { ?v cyber:cveId ?cve ; cyber:nvdReference ?x }",
    "cpe": "SELECT ?cve ?x WHERE { ?v cyber:cveId ?cve ; cyber:hasCpeMatch ?m . ?m cyber:criteria ?x }",
}
CWE_Q = "SELECT ?c ?p WHERE { ?w cyber:cweId ?c . OPTIONAL { ?w skos:broader ?b . ?b cyber:cweId ?p } }"


def ts(s: str | None) -> str | None:
    return s[:19] if s else None


def compare_nvd(raw_dir: Path, select, cves: list[str]) -> list[str]:
    g = {r["cve"]: r for r in select(PFX + NVD_Q)}
    multi = {k: defaultdict(set) for k in NVD_MULTI}
    for k, q in NVD_MULTI.items():
        for r in select(PFX + q):
            multi[k][r["cve"]].add(r["x"])
    errs = []
    for cve in cves:
        f = raw_dir / "nvd" / f"{cve}.json"
        n = json.loads(f.read_text())["cve"] if f.exists() else {"_not_found": True}
        if n.get("_not_found"):
            if cve in g:
                errs.append(f"{cve}: not in NVD cache but graph says inNvd")
            continue
        r = g.get(cve)
        if r is None:
            errs.append(f"{cve}: in NVD cache but graph has no NVD fields")
            continue
        if (ts(n.get("published")), ts(n.get("lastModified")), n.get("vulnStatus")) != (
            ts(r["pub"]),
            ts(r["mod"]),
            r["st"],
        ):
            errs.append(
                f"{cve}: NVD published/lastModified/status raw {(n.get('published'), n.get('lastModified'), n.get('vulnStatus'))} graph {(r['pub'], r['mod'], r['st'])}"
            )
        v3 = [Decimal(str(m["cvssData"]["baseScore"])) for k in ("cvssMetricV31", "cvssMetricV30")
              for m in n.get("metrics", {}).get(k, [])]  # fmt: skip
        if (max(v3) if v3 else None) != (Decimal(r["cv"]) if r["cv"] else None):
            errs.append(f"{cve}: NVD CVSS v3 raw max {max(v3) if v3 else None} graph {r['cv']}")
        wk = {d["value"] for w in n.get("weaknesses", []) for d in w.get("description", [])
              if re.fullmatch(r"CWE-\d+", d["value"])}  # fmt: skip
        if wk != multi["weakness"][cve]:
            errs.append(f"{cve}: NVD CWEs raw {sorted(wk)} graph {sorted(multi['weakness'][cve])}")
        refs = {u for x in n.get("references", []) if (u := expected_url(x.get("url")))}  # http(s) only
        if len(refs) != len(multi["reference"][cve]):
            errs.append(
                f"{cve}: NVD references raw {len(refs)} distinct graph {len(multi['reference'][cve])}"
            )
        cpes = {cm["criteria"] for c in n.get("configurations", []) for nd in c.get("nodes", [])
                for cm in nd.get("cpeMatch", [])}  # fmt: skip
        if cpes != multi["cpe"][cve]:
            errs.append(f"{cve}: CPE criteria raw {len(cpes)} graph {len(multi['cpe'][cve])}")
    return errs


KEV_Q = """SELECT ?cve ?k ?d WHERE { ?v a cyber:Vulnerability ; cyber:cveId ?cve .
           OPTIONAL { ?v cyber:knownExploited ?k } OPTIONAL { ?v cyber:kevDateAdded ?d } }"""


def compare_kev(raw_dir: Path, select, cves: list[str]) -> list[str]:
    """knownExploited / kevDateAdded of every CVE vs the raw CISA KEV catalog."""
    p = raw_dir / "kev" / "known_exploited_vulnerabilities.json"
    kev = {v["cveID"]: v for v in json.loads(p.read_text())["vulnerabilities"]} if p.exists() else {}
    g = {r["cve"]: r for r in select(PFX + KEV_Q)}
    errs = []
    for cve in cves:
        r, k = g.get(cve), kev.get(cve)
        if r is None:
            errs.append(f"{cve}: not in graph")
            continue
        flag = str(r["k"]).lower() in ("true", "1") if r["k"] is not None else None
        want = (cve in kev, day(k.get("dateAdded")) if k else None)
        if (flag, day(r["d"])) != want:
            errs.append(f"{cve}: KEV raw {want} graph {(flag, day(r['d']))}")
    return errs


def product_merges(raws: list[dict], idx: dict) -> list[dict]:
    """Product nodes that carry raw product names differing in letters or digits ('+' read as 'plus'), i.e.
    a slug collision such as 'Discovery XR656' / 'Discovery XR656+': spelling variants may share a node,
    different models may not."""
    names: dict[str, set[str]] = defaultdict(set)
    for r in raws:
        gp = idx.get(r["id"], {}).get("products", {})
        for pid, rp in r["products"].items():
            for iri in gp.get(pid, {}).get("iris", ()):  # every product node of the affected product
                if rp["product"]:
                    names[iri].add(rp["product"])
    out = []
    for iri, ns in sorted(names.items()):
        if len({norm_name(n) for n in ns}) > 1:
            out.append({"product": iri, "raw_names": sorted(ns)})
    return out


def compare_cwe_parents(raw_dir: Path, select) -> tuple[int, list[str]]:
    xml = read_cwe_parents(raw_dir / "cwe" / "cwec_latest.xml.zip")
    graph: dict[str, set[str]] = defaultdict(set)
    for r in select(PFX + CWE_Q):
        graph[r["c"]]
        if r["p"]:
            graph[r["c"]].add(r["p"])
    errs = []
    for c, ps in sorted(graph.items()):
        if c in xml and xml[c] != ps:
            errs.append(f"{c}: parents XML {sorted(xml[c])} graph {sorted(ps)}")
        for p in xml.get(c, set()):
            if p not in graph:
                errs.append(f"{c}: XML parent {p} not in graph (ancestor closure incomplete)")
    return len(graph), errs


def run_trace(
    raw_dir: Path, select_, advisories: str = "all", nvd_sample: int | None = 100, seed: int = SEED
) -> dict:
    """nvd_sample=None traces NVD and KEV fields of every CVE; an int draws a seeded sample."""

    def select(q):  # unbound OPTIONAL variables -> None for every backend (rdflib, Fuseki JSON)
        return [defaultdict(lambda: None, r) for r in select_(q)]

    files = sorted((raw_dir / "csaf").rglob("icsma-*.json"))
    raws = [read_csaf(f) for f in files]
    rng = random.Random(seed)
    if advisories != "all":
        raws = sorted(rng.sample(raws, min(int(advisories), len(raws))), key=lambda r: r["id"])
    idx = graph_index(select)
    adv_errs = {r["id"]: e for r in raws if (e := compare_advisory(r, idx.get(r["id"])))}
    notes = [n for r in raws for n in raw_data_notes(r)]
    all_cves = sorted({v["cve"] for f in files for v in read_csaf(f)["vulns"]})
    if nvd_sample is None:
        sample = all_cves
    else:
        sample = sorted(random.Random(seed).sample(all_cves, min(nvd_sample, len(all_cves))))
    nvd_errs = compare_nvd(raw_dir, select, sample) + compare_kev(raw_dir, select, sample)
    merges = product_merges(raws, idx)
    traced_nodes = {
        i for r in raws for gp in idx.get(r["id"], {}).get("products", {}).values() for i in gp["iris"]
    }
    graph_nodes = {r["p"] for r in select(PFX + "SELECT ?p WHERE { ?p a cyber:Product }")}
    unreached = sorted(graph_nodes - traced_nodes) if advisories == "all" else []
    n_cwe, cwe_errs = compare_cwe_parents(raw_dir, select)
    fields = {
        "advisories": len(raws),
        "products": sum(len(r["products"]) for r in raws),
        "cve_in_advisory": sum(len(r["vulns"]) for r in raws),
        "scores": sum(len(v["scores"]) for r in raws for v in r["vulns"]),
        "remediations": sum(len(v["remediations"]) for r in raws for v in r["vulns"]),
        "revisions": sum(len(r["revisions"]) for r in raws),
    }
    return {
        "ok": not adv_errs and not nvd_errs and not cwe_errs and not merges and not unreached,
        "seed": seed,
        "traced": fields,
        "advisories_with_differences": len(adv_errs),
        "advisory_differences": {k: v[:10] for k, v in list(adv_errs.items())[:20]},
        "nvd_cves_traced": len(sample),
        "nvd_differences": nvd_errs[:20],
        "nvd_differences_total": len(nvd_errs),
        "product_merges": merges,
        "product_nodes_traced": len(traced_nodes),
        "product_nodes_in_graph": len(graph_nodes),
        "product_nodes_not_reached": unreached[:20],
        "cwe_nodes_traced": n_cwe,
        "cwe_parent_differences": cwe_errs[:20],
        "raw_data_notes": notes[:50],
        "raw_data_notes_total": len(notes),
    }


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--raw-dir", type=Path, required=True)
    g = ap.add_mutually_exclusive_group(required=True)
    g.add_argument("--endpoint")
    g.add_argument("--nt-dir", type=Path)
    ap.add_argument("--advisories", default="all")
    ap.add_argument("--nvd-sample", type=int, default=None, help="default: every CVE")
    ap.add_argument("--seed", type=int, default=SEED)
    ap.add_argument("--out", type=Path)
    a = ap.parse_args()
    if a.endpoint:
        sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
        from common.sparql import SparqlClient

        client = SparqlClient(a.endpoint, min_interval=0.0)

        select = client.select
    else:
        from rdflib import Graph

        sys.path.insert(0, str(Path(__file__).resolve().parent))
        import cq

        gr = Graph()
        for f in sorted(a.nt_dir.glob("*.nt")):
            gr.parse(f, format="nt")
        select = cq.rdflib_select(gr)
    res = run_trace(a.raw_dir, select, a.advisories, a.nvd_sample, a.seed)
    text = json.dumps(res, indent=1, default=str)
    if a.out:
        a.out.write_text(text)
    print(text[:4000])
    return 0 if res["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
