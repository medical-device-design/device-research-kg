"""The PI's own checker (``kgctl check``, bmedesign-kg) on tiny release folders built with our shared helpers.

One test per conformance fix, each with a negative control built the old way, so a pass means kgctl itself
accepts what the helpers now write (not only our reading of its rules, which tests/common/test_void.py and
tests/hub cover in CI).

Needs the master control and a Python with its requirements, so it runs on the VM only:

    KGCTL_MASTER=/srv/medical-device-kg/master/bmedesign-kg \\
    KGCTL_PYTHON=$DRKG_ROOT/kgctl-venv/bin/python  python -m pytest tests/conformance

The master checkout is only read: it is copied to a temp dir with two provisional registry entries.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
from datetime import datetime, timezone
from pathlib import Path

import pytest
from rdflib import Graph, Literal, URIRef
from rdflib.namespace import RDF, RDFS, XSD

from common.iri import CORE, DEVICE_CYBER
from common.provenance import provenance_triples
from common.void import Subset, void_ttl

MASTER = os.environ.get("KGCTL_MASTER")
PY = os.environ.get("KGCTL_PYTHON")
pytestmark = pytest.mark.skipif(
    not (MASTER and PY and Path(MASTER, "kgctl").exists()),
    reason="needs KGCTL_MASTER (bmedesign-kg checkout) and KGCTL_PYTHON (VM only)",
)

REGISTRY = """
  # ---- PROVISIONAL test entries (tests/conformance), not in the master repo ----
  - shortname: device-cyber-kg
    title: Medical device cybersecurity advisories (PROVISIONAL test fixture)
    owner: roche
    developers:
      - {person: roche, since: 2026-12}
    namespace: https://bmedesign.org/device-cyber-kg/
    repo: medical-device-design/device-research-kg
    vm_path: /srv/medical-device-kg/work/device-research-kg/device_cyber
    profiles: [organization]
    core_version: 0.4.0
    current_release: v0.0.1
    status: in-development
    update: {schedule: on-demand, last_refresh: 2026-12-08}
    licence: CC0-1.0
    hosts: {build: hofstra-vm}

  - shortname: device-hub
    title: Medical Device Hub summary graph (PROVISIONAL test fixture)
    owner: roche
    developers:
      - {person: roche, since: 2026-12}
    namespace: https://bmedesign.org/device-hub/
    repo: medical-device-design/device-research-kg
    vm_path: /srv/medical-device-kg/work/device-research-kg/hub
    profiles: []
    core_version: 0.4.0
    current_release: v0.0.1
    status: in-development
    update: {schedule: on-demand, last_refresh: 2026-12-08}
    licence: CC0-1.0
    hosts: {build: hofstra-vm}
"""
# device-hub breaks the registry naming rule (shortnames end in -kg); kgctl reports that as a registry finding
# (REG-SCHEMA), which does not change a graph's measured level. The shortname is a PI decision.

WHEN = "2026-12-08T22:26:12Z"
NS = DEVICE_CYBER.NS


@pytest.fixture(scope="module")
def master(tmp_path_factory) -> Path:
    dest = tmp_path_factory.mktemp("kgctl") / "master"
    shutil.copytree(MASTER, dest, ignore=shutil.ignore_patterns("__pycache__", "runs", ".git"))
    reg = dest / "registry" / "kgs.yaml"
    text = reg.read_text(encoding="utf-8")
    last_top = [ln for ln in text.splitlines() if ln and not ln[0].isspace() and not ln.startswith("#")][-1]
    assert last_top.startswith("graphs:"), "master registry layout changed; update this test"
    reg.write_text(text.rstrip("\n") + "\n" + REGISTRY, encoding="utf-8")
    return dest


def kgctl(master: Path, shortname: str, folder: Path) -> tuple[str, list[dict]]:
    r = subprocess.run(
        [
            PY,
            "kgctl",
            "check",
            shortname,
            "--path",
            str(folder),
            "--reason",
            "device-research-kg fixture test",
        ],
        cwd=master,
        capture_output=True,
        text=True,
        timeout=600,
    )
    m = re.search(r"^run folder: (.+)$", r.stdout, re.M)
    assert m, r.stdout + r.stderr
    run = Path(m.group(1).strip())
    if not run.is_absolute():
        run = master / run
    findings = [json.loads(ln) for ln in (run / "findings.jsonl").read_text().splitlines() if ln.strip()]
    level = re.search(rf"^\| {re.escape(shortname)} \| \*\*(L\d)\*\*", r.stdout, re.M)
    assert level, r.stdout
    return level.group(1), [f for f in findings if f.get("kg") == shortname]


def ids(findings: list[dict]) -> set[str]:
    """Error check ids about the graph's data (registry findings are about kgs.yaml, not the data)."""
    return {
        f["check_id"] for f in findings if f["severity"] == "error" and not f["check_id"].startswith("REG-")
    }


ONTOLOGY = f"""@prefix cyber: <{NS}> .
@prefix owl: <http://www.w3.org/2002/07/owl#> .
@prefix rdfs: <http://www.w3.org/2000/01/rdf-schema#> .
<{NS}> a owl:Ontology ; rdfs:label "fixture" .
cyber:Advisory a owl:Class ; rdfs:label "advisory" .
cyber:LinkAssertion a owl:Class ; rdfs:label "link assertion" .
cyber:linkSubject a owl:ObjectProperty ; rdfs:label "link subject" .
cyber:matchScore a owl:DatatypeProperty ; rdfs:label "match score (0-1)" .
cyber:confidence a owl:DatatypeProperty ; rdfs:label "confidence (old name)" .
"""


def cyber_release(folder: Path, *, old: str | None = None) -> Path:
    """A minimal device-cyber-kg release written with our helpers. ``old`` rebuilds one piece the
    pre-fix way: 'datetime' (retrievedAt as xsd:dateTime), 'confidence' (local score named confidence),
    'void' (the hand-written void.ttl without dcterms:title)."""
    g = Graph()
    ds = URIRef(DEVICE_CYBER.ID + "dataset/cisa_csaf")
    adv = DEVICE_CYBER.mint_verbatim("advisory", "ICSMA-24-001-01")
    org = DEVICE_CYBER.mint("organization", "acme-medical")
    link = DEVICE_CYBER.link_node(str(adv), str(org), "name")
    for node, cls, label in (
        (adv, NS.Advisory, "ICSMA-24-001-01"),
        (org, CORE.Organization, "Acme Medical"),
        (link, NS.LinkAssertion, "advisory names vendor"),
    ):
        g.add((node, RDF.type, cls))
        g.add((node, RDFS.label, Literal(label)))
        for t in provenance_triples(node, ds, WHEN, label):
            g.add(t)
    g.add((link, NS.linkSubject, adv))
    g.add(
        (link, NS.confidence if old == "confidence" else NS.matchScore, Literal("0.8", datatype=XSD.decimal))
    )
    if old == "datetime":
        for s in list(g.subjects(CORE.retrievedAt, None)):
            g.set((s, CORE.retrievedAt, Literal(WHEN, datatype=XSD.dateTime, normalize=False)))
    (folder / "data").mkdir(parents=True)
    g.serialize(folder / "data" / "cyber-00001.nt", format="nt", encoding="utf-8")
    (folder / "ontology.ttl").write_text(ONTOLOGY, encoding="utf-8")
    if old == "void":
        void = (
            "@prefix void: <http://rdfs.org/ns/void#> .\n@prefix rdfs: <http://www.w3.org/2000/01/rdf-schema#> .\n"
            "@prefix dcterms: <http://purl.org/dc/terms/> .\n"
            f'<{DEVICE_CYBER.ID}dataset/device_cyber_kg> a void:Dataset ; rdfs:label "Device cyber" ;\n'
            "  dcterms:license <http://creativecommons.org/publicdomain/zero/1.0/> .\n"
        )
    else:
        void = void_ttl(
            DEVICE_CYBER,
            "Device cybersecurity KG (fixture)",
            datetime(2026, 12, 8, tzinfo=timezone.utc),
            triples=len(g),
            subsets=[
                Subset(str(ds), "CISA ICS medical advisories", source="https://github.com/cisagov/CSAF")
            ],
        )
    (folder / "void.ttl").write_text(void, encoding="utf-8")
    return folder


def test_fixed_source_graph_reaches_l2(master, tmp_path):
    level, f = kgctl(master, "device-cyber-kg", cyber_release(tmp_path / "rel"))
    assert ids(f) == set(), f
    assert level == "L2"


@pytest.mark.parametrize(
    "old, check, needle",
    [
        ("datetime", "L2-SHAPES", "retrievedAt"),  # fix 1: core:retrievedAt as xsd:date
        ("confidence", "L2-COREIDS", "core:confidence"),  # fix 4: local score renamed matchScore
        ("void", "L2-METADATA", "dcterms:title"),  # fix 2: void.ttl in the family form
    ],
)
def test_each_fix_is_what_kgctl_wanted(master, tmp_path, old, check, needle):
    """Negative control: building the piece the old way brings back exactly that kgctl finding."""
    level, f = kgctl(master, "device-cyber-kg", cyber_release(tmp_path / "rel", old=old))
    errs = [x for x in f if x["severity"] == "error" and not x["check_id"].startswith("REG-")]
    assert {x["check_id"] for x in errs} == {check}, errs
    assert any(needle in x["message"] for x in errs)
    assert level == "L1"


def _hub_frames():
    """FDA-only inputs (same shape as tests/hub/test_category_year.py frames())."""
    pd = pytest.importorskip("pandas")
    return {
        "product_codes": pd.DataFrame(
            {"code": ["DZI", "QKQ"], "name": ["Dental implant", "Pathology software"]}
        ),
        "tplc_codes": pd.DataFrame({"code": ["DZI"]}),
        "mdr": pd.DataFrame(
            {
                "code": ["DZI", "DZI"],
                "year": [2023, 2024],
                "reports": [63, 58],
                "deaths": [0, 1],
                "injuries": [5, 4],
                "malfunctions": [58, 53],
                "other": [0, 0],
            }
        ),
        "k510": pd.DataFrame({"code": ["DZI", "QKQ"], "year": [2024, 2024], "n": [2, 1], "denovo": [0, 1]}),
        "pma": pd.DataFrame(columns=["code", "year", "originals", "supplements"]),
        "recalls": pd.DataFrame({"code": ["DZI"], "year": [2024], "n": [3], "class1": [1]}),
        "papers": pd.DataFrame({"code": ["DZI"], "year": [2020], "level": ["strong"], "n": [2]}),
    }


def _hub_release(tmp_path: Path, provenance_on_build_node: bool = True) -> Path:
    f = _hub_frames()
    from hub.category_year import build as cy
    from hub.category_year import rdf

    root = tmp_path / "drkg"
    root.mkdir()
    df, groups, info = cy.assemble(f, root)  # FDA + papers only: no Health Canada columns, so CC0
    out = tmp_path / "out"
    rdf.write_graph(df, groups, out, "20261208T233952Z", WHEN, cy.build_inputs(info))
    rel = tmp_path / "rel"
    (rel / "data").mkdir(parents=True)
    for p in out.glob("*.nt"):
        text = p.read_text(encoding="utf-8")
        if not provenance_on_build_node:
            build = str(rdf.build_dataset_iri("20261208T233952Z"))
            text = "\n".join(
                ln
                for ln in text.splitlines()
                if not (
                    ln.startswith(f"<{build}> <{CORE}") and ("sourceDataset" in ln or "retrievedAt" in ln)
                )
            )
            text += "\n"
        (rel / "data" / p.name).write_text(text, encoding="utf-8")
    shutil.copy(out / "ontology.ttl", rel / "ontology.ttl")
    shutil.copy(out / "void.ttl", rel / "void.ttl")
    return rel


def test_hub_reaches_l2(master, tmp_path):
    """fix 3 + 5: the build node has provenance and the hub writes a family-form void.ttl."""
    level, f = kgctl(master, "device-hub", _hub_release(tmp_path))
    assert ids(f) == set(), f
    assert level == "L2"


def test_hub_build_node_without_provenance_is_l0(master, tmp_path):
    level, f = kgctl(master, "device-hub", _hub_release(tmp_path, provenance_on_build_node=False))
    assert ids(f) == {"L1-PROV"} and level == "L0"
