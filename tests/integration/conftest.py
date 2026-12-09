"""Fixture-scale graphs for the cross-dataset integration suite (no network, no VM).

``build(tmp, mutate)`` writes one small, CORRECT output per source (N-Triples + ontology.ttl, the same shape
the real runs have) and returns ``{key: [files]}``; ``mutate`` may edit the triple lists first, which is how
the deliberately broken fixtures are made. ``scan(tmp, files)`` runs ``ntscan`` on them.
"""

from __future__ import annotations

from pathlib import Path

import pytest

B = "https://bmedesign.org/"
CORE = B + "core/ns/"
PC = B + "medical-device-kg/id/product-code/"
RDF_TYPE = "http://www.w3.org/1999/02/22-rdf-syntax-ns#type"
LABEL = "http://www.w3.org/2000/01/rdf-schema#label"
XSD = "http://www.w3.org/2001/XMLSchema#"
VOID_DATASET = "http://rdfs.org/ns/void#Dataset"
SHORT = {
    "open_payments": "open-payments-kg",
    "hc_incidents": "hc-device-incidents-kg",
    "device_cyber": "device-cyber-kg",
    "hub": "device-hub",
}


def ns(key: str) -> str:
    return f"{B}{SHORT[key]}/ns/"


def iid(key: str, path: str) -> str:
    return f"{B}{SHORT[key]}/id/{path}"


def lit(v: str, dt: str | None = None) -> str:
    return f'"{v}"^^<{XSD}{dt}>' if dt else f'"{v}"'


def iri(v: str) -> str:
    return f"<{v}>"


def prov(key: str, node: str, rec: str) -> list[tuple[str, str, str]]:
    return [
        (iri(node), iri(CORE + "sourceDataset"), iri(iid(key, "dataset/main"))),
        (iri(node), iri(CORE + "retrievedAt"), lit("2026-12-08T00:00:00Z", "dateTime")),
        (iri(node), iri(CORE + "sourceRecordId"), lit(rec)),
    ]


def dataset(key: str) -> list[tuple[str, str, str]]:
    d = iri(iid(key, "dataset/main"))
    return [(d, iri(RDF_TYPE), iri(VOID_DATASET)), (d, iri(LABEL), lit(f"{key} test dataset"))]


def good_graphs() -> dict[str, list[tuple[str, str, str]]]:
    """One payment for FMF, one Canadian incident for FMF, one cyber product linked to FRN, one hub row."""
    op, hc, cy, hub = (ns(k) for k in SHORT)
    g: dict[str, list] = {k: dataset(k) for k in SHORT}
    pay, prod, link = (
        iid("open_payments", "payment/1"),
        iid("open_payments", "product/di/1"),
        iid("open_payments", "link/1"),
    )
    g["open_payments"] += [
        (iri(pay), iri(RDF_TYPE), iri(op + "ResearchPayment")),
        (iri(pay), iri(op + "amountUSD"), lit("10.00", "decimal")),
        (iri(prod), iri(RDF_TYPE), iri(op + "Product")),
        (iri(prod), iri(LABEL), lit("Syringe A")),
        (iri(link), iri(RDF_TYPE), iri(op + "ProductCodeLink")),
        (iri(link), iri(op + "linkSubject"), iri(prod)),
        (iri(link), iri(op + "linkObject"), iri(PC + "fmf")),
        (iri(link), iri(op + "productCode"), lit("FMF")),
    ]
    for n, r in ((pay, "1"), (prod, "di1"), (link, "l1")):
        g["open_payments"] += prov("open_payments", n, r)
    inc, lk = iid("hc_incidents", "incident/1"), iid("hc_incidents", "link/1")
    g["hc_incidents"] += [
        (iri(inc), iri(RDF_TYPE), iri(hc + "Incident")),
        (iri(inc), iri(hc + "receiptYear"), lit("2024", "gYear")),
        (iri(lk), iri(RDF_TYPE), iri(hc + "ProductCodeLink")),
        (iri(lk), iri(hc + "toProductCode"), iri(PC + "fmf")),
    ]
    for n, r in ((inc, "1"), (lk, "80FMF")):
        g["hc_incidents"] += prov("hc_incidents", n, r)
    cp, cl = iid("device_cyber", "product/acme/pump"), iid("device_cyber", "link/1")
    g["device_cyber"] += [
        (iri(cp), iri(RDF_TYPE), iri(cy + "Product")),
        (iri(cp), iri(LABEL), lit("Acme Pump")),
        (iri(cl), iri(RDF_TYPE), iri(cy + "LinkAssertion")),
        (iri(cl), iri(cy + "linkSubject"), iri(cp)),
        (iri(cl), iri(cy + "linkObject"), iri(PC + "frn")),
        (iri(cl), iri(cy + "confidence"), lit("0.70", "decimal")),
    ]
    for n, r in ((cp, "Acme | Pump"), (cl, "c1")):
        g["device_cyber"] += prov("device_cyber", n, r)
    row = iid("hub", "product-code-year/fmf/2024")
    g["hub"] += [
        (iri(row), iri(RDF_TYPE), iri(hub + "ProductCodeYear")),
        (iri(row), iri(hub + "productCode"), iri(PC + "fmf")),
        (iri(row), iri(hub + "year"), lit("2024", "gYear")),
        (iri(row), iri(hub + "caIncidents"), lit("1", "integer")),
    ]
    g["hub"] += prov("hub", row, "FMF|2024")
    return g


ONTOLOGY_TERMS = {
    "open_payments": {
        "ResearchPayment": "Class",
        "Product": "Class",
        "ProductCodeLink": "Class",
        "amountUSD": "DatatypeProperty",
        "linkSubject": "ObjectProperty",
        "linkObject": "ObjectProperty",
        "productCode": "DatatypeProperty",
    },
    "hc_incidents": {
        "Incident": "Class",
        "ProductCodeLink": "Class",
        "receiptYear": "DatatypeProperty",
        "toProductCode": "ObjectProperty",
    },
    "device_cyber": {
        "Product": "Class",
        "LinkAssertion": "Class",
        "linkSubject": "ObjectProperty",
        "linkObject": "ObjectProperty",
        "confidence": "DatatypeProperty",
    },
    "hub": {
        "ProductCodeYear": "Class",
        "productCode": "ObjectProperty",
        "year": "DatatypeProperty",
        "caIncidents": "DatatypeProperty",
    },
}


def ontology_ttl(key: str, extra: dict | None = None) -> str:
    terms = {**ONTOLOGY_TERMS[key], **(extra or {})}
    lines = ["@prefix owl: <http://www.w3.org/2002/07/owl#> .", f"@prefix x: <{ns(key)}> ."]
    lines += [f"x:{t} a owl:{kind} ." for t, kind in sorted(terms.items())]
    return "\n".join(lines) + "\n"


def write(tmp: Path, graphs: dict[str, list], ontology_extra: dict | None = None) -> dict[str, list[str]]:
    files = {}
    for key, triples in graphs.items():
        d = Path(tmp) / "out" / key
        d.mkdir(parents=True, exist_ok=True)
        nt = d / f"{key}-00001.nt"
        nt.write_text("".join(f"{s} {p} {o} .\n" for s, p, o in triples), encoding="utf-8")
        onto = d / "ontology.ttl"
        onto.write_text(ontology_ttl(key, (ontology_extra or {}).get(key)), encoding="utf-8")
        files[key] = [str(nt), str(onto)]
    return files


def scan(tmp: Path, files: dict[str, list[str]]) -> Path:
    from eval.integration.ntscan import scan_source

    work = Path(tmp) / "scan"
    for key, fs in files.items():
        scan_source(key, fs, work)
    return work


@pytest.fixture
def make_scan(tmp_path):
    """make_scan(mutate=None, ontology_extra=None) -> (scan dir, keys)."""

    def _make(mutate=None, ontology_extra=None):
        g = good_graphs()
        if mutate:
            mutate(g)
        files = write(tmp_path, g, ontology_extra)
        return scan(tmp_path, files), list(files)

    return _make


class FakeRemote:
    """Stands in for ``eval.integration.remote.Remote``: knows a fixed set of existing IRIs."""

    def __init__(self, existing: set[str]):
        self.known = set(existing)
        self.calls: dict[str, int] = {}

    def existing(self, name, iris, cache, pattern="?s ?p ?o"):
        self.calls[name] = self.calls.get(name, 0) + 1
        return {i for i in iris if i in self.known}

    def stats(self):
        return {"calls": dict(self.calls), "seconds": {}}


@pytest.fixture
def fake_remote():
    return FakeRemote({PC + "fmf", PC + "frn"})


@pytest.fixture
def G():
    """The helpers above, for tests (``conftest`` is not importable by name: tests/conftest.py shares it)."""
    import types

    return types.SimpleNamespace(**{k: v for k, v in _HELPERS.items() if not k.startswith("__")})


_HELPERS = globals()
