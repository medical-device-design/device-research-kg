"""Minimal reproductions of the kgctl limitations in docs/CONFORMANCE.md section 4(c), for the PI.

Each case is a tiny release folder (a few records, no data from any of our sources) run through the master
control's own code: `kgctl check`, `kgctl conform`, `reference/sample_release.py` and `bmedkg.conform.root_of`.
The master checkout is only read: it is copied to a temp dir with one provisional registry entry
(`kgctl-repro-kg`). Needs the master's Python (rdflib, pyshacl, pyyaml), so it runs on the VM:

    $DRKG_ROOT/kgctl-venv/bin/python scripts/kgctl_repro.py --master /srv/medical-device-kg/master/bmedesign-kg

Prints one JSON object per case (what kgctl reported) and exits 0; the expectations are in the docs, not asserted
here, so a later kgctl that fixes a limitation shows up as a changed result rather than a crash.
"""

from __future__ import annotations

import argparse
import gzip
import hashlib
import json
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

SN = "kgctl-repro-kg"
BASE = f"https://bmedesign.org/{SN}/"
NS, ID = BASE + "ns/", BASE + "id/"
CORE = "https://bmedesign.org/core/ns/"
XSD = "http://www.w3.org/2001/XMLSchema#"
RDF_TYPE = "<http://www.w3.org/1999/02/22-rdf-syntax-ns#type>"
LABEL = "<http://www.w3.org/2000/01/rdf-schema#label>"
VOID_DS = "<http://rdfs.org/ns/void#Dataset>"

REGISTRY = f"""
  # ---- PROVISIONAL repro entry (device-research-kg scripts/kgctl_repro.py), not in the master repo ----
  - shortname: {SN}
    title: kgctl limitation reproductions (PROVISIONAL, device-research-kg)
    owner: roche
    developers:
      - {{person: roche, since: 2026-12}}
    namespace: {BASE}
    repo: medical-device-design/device-research-kg
    vm_path: /srv/medical-device-kg/work/device-research-kg/tmp
    profiles: []
    core_version: 0.4.0
    current_release: v0.0.1
    status: in-development
    update: {{schedule: on-demand, last_refresh: 2026-12-09}}
    licence: CC0-1.0
    hosts: {{build: hofstra-vm}}
"""

ONTOLOGY = f"""@prefix ex: <{NS}> . @prefix owl: <http://www.w3.org/2002/07/owl#> .
@prefix rdfs: <http://www.w3.org/2000/01/rdf-schema#> .
<{NS}> a owl:Ontology ; rdfs:label "kgctl repro" .
ex:Study a owl:Class ; rdfs:label "study" .
ex:reportedTrialIdentifier a owl:DatatypeProperty ; rdfs:label "study id as typed by the sponsor (not NIH)" .
ex:note a owl:DatatypeProperty ; rdfs:label "note" .
"""

VOID = f"""@prefix void: <http://rdfs.org/ns/void#> . @prefix dcterms: <http://purl.org/dc/terms/> .
@prefix owl: <http://www.w3.org/2002/07/owl#> . @prefix xsd: <http://www.w3.org/2001/XMLSchema#> .
<{ID}dataset/kgctl_repro_kg> a void:Dataset ; dcterms:title "kgctl repro" ;
  dcterms:license <https://creativecommons.org/publicdomain/zero/1.0/> ; owl:versionInfo "v0.0.1" ;
  dcterms:issued "2026-12-09"^^xsd:date .
"""


def lit(v: str, dt: str | None = None) -> str:
    return f'"{v}"' + (f"^^<{XSD}{dt}>" if dt else "")


def study(i: int, *, ds_iri: bool = False, extra: list[str] = ()) -> list[str]:
    s = f"<{ID}study/s{i}>"
    ds = f"<{ID}dataset/source_a>" if ds_iri else lit("Repro source A")
    return [
        f"{s} {RDF_TYPE} <{NS}Study> .",
        f"{s} {LABEL} {lit(f'study {i}')} .",
        f"{s} <{CORE}sourceDataset> {ds} .",
        f"{s} <{CORE}retrievedAt> {lit('2026-12-09', 'date')} .",
        f"{s} <{CORE}sourceRecordId> {lit(f's{i}')} .",
        *[f"{s} {x} ." for x in extra],
    ]


def release(root: Path, name: str, lines: list[str]) -> Path:
    d = root / name
    (d / "data").mkdir(parents=True)
    (d / "data" / "data.nt").write_text("\n".join(lines) + "\n", encoding="utf-8")
    (d / "ontology.ttl").write_text(ONTOLOGY, encoding="utf-8")
    (d / "void.ttl").write_text(VOID, encoding="utf-8")
    return d


def check(py: str, master: Path, folder: Path) -> dict:
    r = subprocess.run(
        [py, "kgctl", "check", SN, "--path", str(folder), "--reason", "kgctl limitation repro"],
        cwd=master, capture_output=True, text=True, timeout=600,
    )  # fmt: skip
    m = re.search(r"^run folder: (.+)$", r.stdout, re.M)
    if not m:
        return {"error": (r.stdout + r.stderr)[-800:]}
    run = Path(m.group(1).strip())
    run = run if run.is_absolute() else master / run
    fs = [json.loads(x) for x in (run / "findings.jsonl").read_text().splitlines() if x.strip()]
    fs = [f for f in fs if f.get("kg") == SN and not f["check_id"].startswith("REG-")]
    level = re.search(rf"^\| {re.escape(SN)} \| \*\*(L\d)\*\*", r.stdout, re.M)
    sugg = sorted(run.glob("suggested_mappings.*.tsv"))
    return {
        "level": level.group(1) if level else None,
        "errors": sorted(
            {(f["check_id"], f.get("message", "")[:140]) for f in fs if f["severity"] == "error"}
        ),
        "suggested": [
            ln.split("\t")[:4] for p in sugg for ln in p.read_text().splitlines()[1:] if ln.strip()
        ],
    }


def conform(py: str, master: Path, folder: Path, out: Path) -> dict:
    r = subprocess.run(
        [py, "kgctl", "conform", SN, "--path", str(folder), "--out", str(out), "--work", str(out) + ".work"],
        cwd=master, capture_output=True, text=True, timeout=600,
    )  # fmt: skip
    rep = out / "conform_report.json"
    report = json.loads(rep.read_text()) if rep.exists() else {"error": (r.stdout + r.stderr)[-800:]}
    data = "".join(
        (gzip.open(f, "rt") if f.name.endswith(".gz") else open(f)).read()
        for f in sorted(out.glob("data/*.nt*"))
    )
    per_node: dict[str, list[str]] = {}
    for ln in data.splitlines():
        if f"<{CORE}sourceDataset>" in ln:
            s, _, o = ln.partition(f" <{CORE}sourceDataset> ")
            per_node.setdefault(s, []).append(o.rstrip(" ."))
    return {"report": report, "sourceDataset_values_per_node": per_node}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--master", type=Path, required=True)
    ap.add_argument("--python", default=sys.executable)
    a = ap.parse_args()
    tmp = Path(tempfile.mkdtemp(prefix="kgctl-repro-"))
    master = tmp / "master"
    shutil.copytree(a.master, master, ignore=shutil.ignore_patterns("__pycache__", "runs", ".git"))
    reg = master / "registry" / "kgs.yaml"
    reg.write_text(reg.read_text(encoding="utf-8").rstrip("\n") + "\n" + REGISTRY, encoding="utf-8")
    out = {}

    # C1: a local study-id property whose values happen to match the NIH project-number pattern
    #     ^[A-Z][A-Z0-9]{2}[A-Z]{2}\d{6}$ (bmedkg/checks/core_ids.py DISTINCTIVE). CIMRD123456 is a sponsor's
    #     internal study number, not an NIH grant. Control: the same property with values that do not match.
    ids = ["CIMRD123456", "CIMRD654321", "CIMRD111222"]
    c1 = [x for i, v in enumerate(ids) for x in study(i, extra=[f"<{NS}reportedTrialIdentifier> {lit(v)}"])]
    c1c = [
        x
        for i, v in enumerate(["S-2019-7", "TRIAL 4", "x12"])
        for x in study(i, extra=[f"<{NS}note> {lit(v)}"])
    ]
    out["C1_nih_pattern_false_positive"] = check(a.python, master, release(tmp, "c1", c1))
    out["C1_control_non_matching_values"] = check(a.python, master, release(tmp, "c1c", c1c))

    # C2: core:sourceDataset as an IRI (a void:Dataset node). `kgctl check` accepts it; `kgctl conform` reads only
    #     literals (lit_value), so it treats those nodes as having no sourceDataset. All-IRI: it adds nothing and
    #     notes "no record provenance". Mixed file: it adds the file's literal to every IRI node (two values).
    c2 = [x for i in range(3) for x in study(i, ds_iri=True)]
    c2 += [
        f"<{ID}dataset/source_a> {RDF_TYPE} {VOID_DS} .",
        f"<{ID}dataset/source_a> {LABEL} {lit('source A')} .",
    ]
    c2 += [f"<{ID}dataset/source_a> <{CORE}sourceDataset> <{ID}dataset/source_a> ."]
    c2 += [f"<{ID}dataset/source_a> <{CORE}retrievedAt> {lit('2026-12-09', 'date')} ."]
    c2m = [x for i in range(3) for x in study(i, ds_iri=True)] + study(9)
    out["C2_check_accepts_iri"] = check(a.python, master, release(tmp, "c2", c2))
    out["C2_conform_all_iri"] = conform(a.python, master, tmp / "c2", tmp / "c2-conformed")
    out["C2_conform_mixed"] = conform(a.python, master, release(tmp, "c2m", c2m), tmp / "c2m-conformed")

    # C3: the record root is the first two path segments after id/ (bmedkg.conform.root_of), so a three-segment
    #     scheme puts every node of a type into one "record".
    sys.path.insert(0, str(master))
    from bmedkg.conform import root_of  # noqa: PLC0415

    iris = [f"{ID}product/di/00812345000011", f"{ID}product/di/00812345000028", f"{ID}study/s1"]
    out["C3_record_roots"] = {i: root_of(f"<{i}>", BASE) for i in iris}

    # C5: the PI's 1-in-100 sampler drops a singleton record. 300 studies with provenance plus one typed dataset
    #     node without it: the full release fails L1-PROV (L0); the sample (when that node is not drawn) passes L1.
    node = next(
        f"{ID}dataset/build_{k}" for k in range(1000)
        if int(hashlib.md5(f"{ID}dataset/build_{k}".encode()).hexdigest()[:8], 16) % 100 != 0
    )  # fmt: skip
    c5 = [x for i in range(300) for x in study(i)] + [
        f"<{node}> {RDF_TYPE} {VOID_DS} .",
        f"<{node}> {LABEL} {lit('build')} .",
    ]
    full = release(tmp, "c5", c5)
    out["C5_full_release"] = check(a.python, master, full)
    sample = tmp / "c5-sample"
    s = subprocess.run(
        [a.python, "reference/sample_release.py", SN, str(full), str(sample), "100"],
        cwd=master, capture_output=True, text=True, timeout=600,
    )  # fmt: skip
    out["C5_sampler"] = (s.stdout + s.stderr).strip()[-300:]
    out["C5_pi_sample_1_in_100"] = check(a.python, master, sample)

    print(json.dumps(out, indent=1, default=list))
    shutil.rmtree(tmp, ignore_errors=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
