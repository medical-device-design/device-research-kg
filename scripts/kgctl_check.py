#!/usr/bin/env python3
"""Helpers for scripts/kgctl_check.sh: run the PI's master-control gate (`kgctl check`) on our graphs.

Standard library only, so the run-discovery and report code is testable in CI without the VM, the master
repo or its dependencies. Subcommands:

  discover KEY --root DRKG_ROOT          latest validated run of a source (JSON on stdout)
  stage    KEY --root R --dest DIR       release folder kgctl reads (data/*.nt symlinks, ontology.ttl, void.ttl)
  sample   --src DIR --dest DIR --base NS [--target N] [--seed S] [--per-class K]
                                         seeded record-consistent sample + every class/predicate topped up
  master   --src MASTER --dest DIR --fragment YAML   temp copy of bmedesign-kg with provisional registry entries
  parse    KEY --run-folder F --checks YAML --out JSON [--meta JSON] [--triage JSON]
  report   --reports DIR [--out MD]      combined eval/reports/kgctl.md from every kgctl_<key>.json

kgctl itself is never modified. See docs/CONFORMANCE.md.
"""

from __future__ import annotations

import argparse
import datetime as dt
import gzip
import hashlib
import heapq
import json
import os
import re
import shutil
import sys
from collections import Counter, defaultdict
from pathlib import Path

# Source key -> provisional shortname. Mirrors common.iri.SOURCES plus crm_performance, which mints its own
# KG in sources/crm_performance/iri.py (a test keeps them in step).
SHORTNAMES = {
    "open_payments": "open-payments-kg",
    "hc_incidents": "hc-device-incidents-kg",
    "device_cyber": "device-cyber-kg",
    "crm_performance": "device-reliability-kg",
    "hub": "device-hub",
}
KEYS = list(SHORTNAMES)
# Graphs whose data may not leave the VM (hc_incidents: Health Canada terms, LOCAL ONLY). Reports committed to
# the public repo carry no literal values or record keys from them; raw kgctl outputs stay on the VM.
LOCAL_ONLY = {"hc_incidents"}
BASE = "https://bmedesign.org/"
RDF_TYPE = "<http://www.w3.org/1999/02/22-rdf-syntax-ns#type>"
LEVELS = ("L1", "L2")


# --------------------------------------------------------------------------- run discovery
def _validation_passed(run_dir: Path) -> tuple[bool, str]:
    v = run_dir / "validation.json"
    if not v.is_file():
        return False, "no validation.json"
    try:
        data = json.loads(v.read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        return False, f"validation.json unreadable: {e}"
    if data.get("passed") is not True:
        return False, "validation.json passed != true"
    m = run_dir / "manifest.json"
    if m.is_file():
        try:
            steps = json.loads(m.read_text(encoding="utf-8")).get("steps") or {}
        except (OSError, ValueError):
            steps = {}
        for name in ("validate", "checks"):  # sources write "validate", the hub build writes "checks"
            st = steps.get(name)
            if isinstance(st, dict) and st.get("status") not in (None, "ok"):
                return False, f"manifest step {name} = {st.get('status')}"
    return True, "validation.json passed"


def data_files(out_dir: Path) -> list[Path]:
    return sorted(
        p for p in out_dir.iterdir() if p.is_file() and (p.name.endswith(".nt") or p.name.endswith(".nt.gz"))
    )


def _triples(run_dir: Path) -> int | None:
    """Triple count the run recorded (manifest outputs[].triples, else counts.triples)."""
    m = run_dir / "manifest.json"
    if not m.is_file():
        return None
    try:
        man = json.loads(m.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    outs = [o.get("triples") for o in man.get("outputs") or [] if isinstance(o, dict)]
    if any(isinstance(t, int) for t in outs):
        return sum(t for t in outs if isinstance(t, int))
    t = (man.get("counts") or {}).get("triples")
    return t if isinstance(t, int) else None


def discover(root: Path, key: str, run_id: str | None = None) -> dict:
    """Latest validated run of `key` under DRKG_ROOT. Prefers the `latest` symlink (what Fuseki :3040 serves);
    falls back to the newest run whose validation passed. With run_id, only that run is considered.
    Raises LookupError when there is none."""
    if key not in SHORTNAMES:
        raise LookupError(f"unknown source key {key!r} (known: {', '.join(KEYS)})")
    src = Path(root) / key
    cands: list[tuple[str, str]] = []
    latest = src / "latest"
    runs = src / "runs"
    if run_id:
        cands.append((run_id, "--run-id"))
    else:
        if latest.is_symlink() or latest.exists():
            cands.append(
                (Path(os.readlink(latest)).name if latest.is_symlink() else latest.resolve().name, "latest")
            )
        if runs.is_dir():
            cands += [
                (p.name, "newest validated") for p in sorted(runs.iterdir(), reverse=True) if p.is_dir()
            ]
    skipped = []
    for run_id, how in cands:
        run_dir, out_dir = src / "runs" / run_id, src / "out" / run_id
        ok, why = _validation_passed(run_dir)
        if ok and out_dir.is_dir() and data_files(out_dir):
            return {
                "key": key,
                "shortname": SHORTNAMES[key],
                "run_id": run_id,
                "run_dir": str(run_dir),
                "out_dir": str(out_dir),
                "selected_by": how,
                "data_files": [p.name for p in data_files(out_dir)],
                "ontology": (out_dir / "ontology.ttl").is_file(),
                "void": (out_dir / "void.ttl").is_file(),
                "triples": _triples(run_dir),
                "skipped": skipped,
            }
        skipped.append({"run_id": run_id, "why": why if not ok else "no N-Triples in out/"})
    raise LookupError(f"{key}: no validated run under {src} (tried {len(cands)}: {skipped[:3]})")


def stage(info: dict, dest: Path) -> Path:
    """Release folder in the layout kgctl reads (bmedkg/graphio.py): data/*.nt, ontology.ttl, void.ttl.
    Symlinks only: the validated output is never copied or changed."""
    out = Path(info["out_dir"])
    dest = Path(dest)
    if dest.exists():
        shutil.rmtree(dest)
    (dest / "data").mkdir(parents=True)
    for name in info["data_files"]:
        (dest / "data" / name).symlink_to(out / name)
    for name in ("ontology.ttl", "void.ttl"):
        if (out / name).is_file():
            (dest / name).symlink_to(out / name)
    if (
        info.get("triples") is None
    ):  # the run did not record it: count lines (N-Triples = one triple per line)
        n = 0
        for name in info["data_files"]:
            with _open(out / name) as fh:
                n += sum(1 for ln in fh if ln.strip() and not ln.startswith("#"))
        info["triples"] = n
    return dest


# --------------------------------------------------------------------------- sampling
def split_nt(line: str):
    """(s, p, o) of one N-Triples line, or None (same rule as bmedkg.conform.split_nt)."""
    line = line.rstrip("\n")
    if not line or line.startswith("#"):
        return None
    if line.endswith(" ."):
        line = line[:-2]
    elif line.endswith("."):
        line = line[:-1].rstrip()
    try:
        s, rest = line.split(" ", 1)
        p, o = rest.split(" ", 1)
    except ValueError:
        return None
    return s, p, o.strip()


def root_of(iri_token: str, base: str) -> str:
    """Record root <base>id/<type>/<key> (same rule as bmedkg.conform.root_of): a record and all its
    part-of-record nodes share one root, so they are kept or dropped together."""
    s = iri_token[1:-1] if iri_token.startswith("<") else iri_token
    if not s.startswith(base + "id/"):
        return s
    seg = [x for x in s[len(base) + 3 :].split("/") if x]
    return base + "id/" + "/".join(seg[:2]) if len(seg) >= 2 else s


def _h(seed: int, root: str) -> int:
    return int(hashlib.sha1(f"{seed}|{root}".encode()).hexdigest()[:12], 16)


def _open(p: Path):
    return gzip.open(p, "rt", encoding="utf-8") if p.name.endswith(".gz") else open(p, encoding="utf-8")


def sample(src: Path, dest: Path, base: str, target: int = 250_000, seed: int = 20261208, per_class: int = 5):
    """Seeded, record-consistent random sample of a release folder.

    Pass 1 counts triples and, per class and per predicate, keeps the `per_class` record roots with the
    smallest seeded hash (so every class and every predicate is represented). Pass 2 keeps every triple whose
    subject's record root is either hash-sampled at rate total/target or one of those top-up roots.
    Deterministic for a given seed; a different seed gives an independent sample."""
    src, dest = Path(src), Path(dest)
    files = sorted([*src.glob("data/*.nt"), *src.glob("data/*.nt.gz")])
    total = 0
    cls_heaps: dict[str, list] = defaultdict(list)
    pred_heaps: dict[str, list] = defaultdict(list)
    cls_subjects: Counter = Counter()
    pred_count: Counter = Counter()
    cache: dict[str, int] = {}

    def push(heaps, k, root, h):
        hp = heaps[k]
        item = (-h, root)  # max-heap on hash: keep the per_class smallest
        if any(r == root for _, r in hp):
            return
        if len(hp) < per_class:
            heapq.heappush(hp, item)
        elif -hp[0][0] > h:
            heapq.heapreplace(hp, item)

    for f in files:
        with _open(f) as fh:
            for line in fh:
                t = split_nt(line)
                if not t:
                    continue
                total += 1
                s, p, o = t
                r = root_of(s, base)
                h = cache.get(r)
                if h is None:
                    if len(cache) > 2_000_000:
                        cache.clear()
                    h = cache[r] = _h(seed, r)
                pred_count[p] += 1
                push(pred_heaps, p, r, h)
                if p == RDF_TYPE:
                    cls_subjects[o] += 1
                    push(cls_heaps, o, r, h)
    rate = max(1, total // max(1, target))
    topup = {r for hp in list(cls_heaps.values()) + list(pred_heaps.values()) for _, r in hp}

    while True:
        kept, roots_hash, roots_topup, s_cls, s_pred = _write_sample(
            src, dest, files, base, seed, rate, topup
        )
        if kept >= target or rate == 1:
            break
        rate = max(1, int(rate * kept / (target * 1.1)))  # hash rate fell short of the floor: sample denser
    man = {
        "method": "record-consistent seeded hash sample (record root = <ns>id/<type>/<key>, as bmedkg.conform.root_of)"
        f" + top-up of the {per_class} lowest-hash records per class and per predicate",
        "seed": seed,
        "target_triples": target,
        "rate": rate,
        "triples_in": total,
        "triples_out": kept,
        "records_by_hash": len(roots_hash),
        "records_topup_only": len(roots_topup - roots_hash),
        "classes": {c: {"full": cls_subjects[c], "sample": s_cls[c]} for c in sorted(cls_subjects)},
        "predicates": {p: {"full": pred_count[p], "sample": s_pred[p]} for p in sorted(pred_count)},
        "classes_missing": sorted(c for c in cls_subjects if not s_cls[c]),
        "predicates_missing": sorted(p for p in pred_count if not s_pred[p]),
        "source": str(src),
        "files": [f.name for f in files],
    }
    (dest / "sample_manifest.json").write_text(json.dumps(man, indent=1), encoding="utf-8")
    return man


def _write_sample(src: Path, dest: Path, files: list[Path], base: str, seed: int, rate: int, topup: set):
    if dest.exists():
        shutil.rmtree(dest)
    (dest / "data").mkdir(parents=True)
    for x in ("ontology.ttl", "void.ttl"):
        if (src / x).exists():
            shutil.copy(src / x, dest / x)
    kept = 0
    roots_hash, roots_topup = set(), set()
    s_cls: Counter = Counter()
    s_pred: Counter = Counter()
    cache: dict[str, int] = {}
    for f in files:
        name = f.name[:-3] if f.name.endswith(".gz") else f.name
        with _open(f) as fh, open(dest / "data" / name, "w", encoding="utf-8") as w:
            for line in fh:
                t = split_nt(line)
                if not t:
                    continue
                s, p, o = t
                r = root_of(s, base)
                h = cache.get(r)
                if h is None:
                    if len(cache) > 2_000_000:
                        cache.clear()
                    h = cache[r] = _h(seed, r)
                by_hash = h % rate == 0
                if by_hash or r in topup:
                    (roots_hash if by_hash else roots_topup).add(r)
                    w.write(line if line.endswith("\n") else line + "\n")
                    kept += 1
                    s_pred[p] += 1
                    if p == RDF_TYPE:
                        s_cls[o] += 1
    return kept, roots_hash, roots_topup, s_cls, s_pred


# --------------------------------------------------------------------------- master copy
def make_master(src: Path, dest: Path, fragment: Path) -> dict:
    """Copy the master control to `dest` and append the provisional `graphs:` items to registry/kgs.yaml.
    The source checkout is only read."""
    src, dest, fragment = Path(src), Path(dest), Path(fragment)
    if dest.exists():
        shutil.rmtree(dest)
    shutil.copytree(src, dest, symlinks=True, ignore=shutil.ignore_patterns("__pycache__", "runs", ".git"))
    reg = dest / "registry" / "kgs.yaml"
    text = reg.read_text(encoding="utf-8")
    frag = fragment.read_text(encoding="utf-8")
    items = frag.split("\ngraphs:\n", 1)[1] if "\ngraphs:\n" in frag else ""
    if not items.strip():
        raise ValueError(f"{fragment}: no 'graphs:' list")
    # graphs: is the last top-level key of the master registry; appending list items keeps it one list.
    last_top = [ln for ln in text.splitlines() if ln and not ln[0].isspace() and not ln.startswith("#")][-1]
    if not last_top.startswith("graphs:"):
        raise ValueError(f"master registry: last top-level key is {last_top!r}, not graphs:; append by hand")
    reg.write_text(
        text.rstrip("\n")
        + "\n\n  # ---- PROVISIONAL (device-research-kg, not in the master repo) ----\n"
        + items,
        encoding="utf-8",
    )
    try:  # verify with the master's own parser when available (the kgctl venv has pyyaml)
        import yaml  # type: ignore

        names = [g["shortname"] for g in yaml.safe_load(reg.read_text(encoding="utf-8"))["graphs"]]
        missing = [s for s in SHORTNAMES.values() if s not in names]
        if missing:
            raise ValueError(f"registry copy lacks {missing}")
    except ImportError:
        pass
    return {
        "master_source": str(src),
        "master_copy": str(dest),
        "fragment": str(fragment),
        "fragment_sha256": hashlib.sha256(frag.encode()).hexdigest(),
        "master_registry_sha256": hashlib.sha256(text.encode()).hexdigest(),
    }


# --------------------------------------------------------------------------- reading kgctl output
def read_checks(path: Path) -> list[dict]:
    """Checks from conformance/checks.yaml: id, level, scope, severity, description. Uses pyyaml when present,
    else a line reader for the file's regular layout (keeps CI free of the master's dependencies)."""
    text = Path(path).read_text(encoding="utf-8")
    try:
        import yaml  # type: ignore

        out = []
        for c in yaml.safe_load(text)["checks"]:
            out.append(
                {
                    "id": c["id"],
                    "level": c["level"],
                    "scope": c.get("scope", "graph"),
                    "severity": c.get("severity", "error"),
                    "enabled": c.get("enabled", True),
                    "description": c.get("description", ""),
                }
            )
        return out
    except ImportError:
        pass
    out, cur = [], None
    for ln in text.splitlines():
        m = re.match(r"^\s*-\s+id:\s*(\S+)", ln)
        if m:
            cur = {
                "id": m.group(1),
                "scope": "graph",
                "severity": "error",
                "enabled": True,
                "description": "",
            }
            out.append(cur)
            continue
        m = re.match(r"^\s+(level|scope|severity|enabled|description):\s*(.*)$", ln)
        if cur is not None and m:
            k, v = m.group(1), m.group(2).strip().strip('"')
            cur[k] = (v.lower() == "true") if k == "enabled" else v
    return out


def _load_findings(run_folder: Path) -> list[dict]:
    p = Path(run_folder) / "findings.jsonl"
    if not p.is_file():
        return []
    return [json.loads(x) for x in p.read_text(encoding="utf-8").splitlines() if x.strip()]


def _triage_for(rules: list[dict], key: str, f: dict) -> dict | None:
    for r in rules:
        if r.get("graph", "*") not in ("*", key):
            continue
        if r["check_id"] != f.get("check_id"):
            continue
        hay = " ".join(str(f.get(k, "")) for k in ("message", "predicate", "subject", "value", "file"))
        if re.search(r.get("match", ""), hay):
            return r
    return None


EXAMPLE_FIELDS = ("message", "subject", "predicate", "value", "file", "line", "fid")
_QUOTED = re.compile(r"'[^']*'|\"[^\"]*\"")


def redact(f: dict, base: str) -> dict:
    """Example finding without data from a LOCAL_ONLY graph: no literal values, no quoted text in messages,
    record keys in our own IRIs replaced by '...' (the type segment stays, e.g. <ns>id/incident/...)."""
    out = dict(f)
    out.pop("value", None)
    if "message" in out:
        out["message"] = _QUOTED.sub("'...'", out["message"])
    s = out.get("subject")
    if s and s.startswith(base + "id/"):
        seg = s[len(base) + 3 :].split("/")
        out["subject"] = base + "id/" + seg[0] + ("/..." if len(seg) > 1 else "")
    return out


def parse(
    key: str,
    run_folder: Path,
    checks_yaml: Path,
    meta: dict | None = None,
    triage: list | None = None,
    level: str = "L2",
) -> dict:
    """One graph's kgctl run -> report dict: measured level, per-level gate, per-check result with counts,
    examples and root-cause class (from the triage rules)."""
    run_folder = Path(run_folder)
    sn = SHORTNAMES[key]
    manifest = json.loads((run_folder / "manifest.json").read_text(encoding="utf-8"))
    findings = _load_findings(run_folder)
    checks = [c for c in read_checks(checks_yaml) if c.get("enabled", True)]
    res = (manifest.get("results") or {}).get(sn) or {}
    graph_f = [f for f in findings if f.get("kg") == sn and not f.get("check_id", "").startswith("REG-")]
    reg_f = [f for f in findings if f.get("check_id", "").startswith("REG-")]
    triage = triage or []
    base = BASE + sn + "/"

    rows = []
    for c in checks:
        if c["scope"] not in ("graph",) or c["level"] not in LEVELS:
            continue
        fs = [f for f in graph_f if f.get("check_id") == c["id"]]
        errs = [f for f in fs if f.get("severity") == "error"]
        warns = [f for f in fs if f.get("severity") == "warning"]
        groups: dict[tuple, dict] = {}
        for f in fs:
            r = _triage_for(triage, key, f)
            gk = (r or {}).get("id", "untriaged:" + re.sub(r"\d+", "N", f.get("message", ""))[:80])
            g = groups.setdefault(
                gk,
                {
                    "triage_id": (r or {}).get("id"),
                    "class": (r or {}).get("class", "untriaged"),
                    "owner": (r or {}).get("owner"),
                    "cause": (r or {}).get("cause"),
                    "fix": (r or {}).get("fix"),
                    "errors": 0,
                    "warnings": 0,
                    "examples": [],
                },
            )
            g["errors" if f.get("severity") == "error" else "warnings"] += 1
            if len(g["examples"]) < 3:
                ex = {k: f[k] for k in EXAMPLE_FIELDS if k in f}
                g["examples"].append(redact(ex, base) if key in LOCAL_ONLY else ex)
        rows.append(
            {
                "check_id": c["id"],
                "level": c["level"],
                "description": c.get("description", ""),
                "result": "fail" if errs else ("warn" if warns else "pass"),
                "errors": len(errs),
                "warnings": len(warns),
                "groups": sorted(groups.values(), key=lambda g: -(g["errors"] + g["warnings"])),
            }
        )
    engine = [f for f in graph_f if f.get("check_id") == "ENGINE"]
    measured = res.get("level") or "L0"
    order = ["L0", "L1", "L2", "L3"]
    gate = {lv: ("pass" if order.index(measured) >= order.index(lv) else "fail") for lv in LEVELS}
    per_level = {
        lv: {
            "result": gate[lv],
            "errors": sum(r["errors"] for r in rows if r["level"] == lv),
            "warnings": sum(r["warnings"] for r in rows if r["level"] == lv),
            "failing_checks": [r["check_id"] for r in rows if r["level"] == lv and r["result"] == "fail"],
        }
        for lv in LEVELS
    }
    reg_rows = Counter((f.get("check_id"), f.get("kg"), f.get("message")) for f in reg_f)
    return {
        "key": key,
        "shortname": sn,
        "generated_at": dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "kgctl_run_id": manifest.get("run_id"),
        "kgctl_command": manifest.get("command"),
        "control": {
            k: (manifest.get("control") or {}).get(k) for k in ("fingerprint", "git_commit", "bmedkg_version")
        },
        "inputs": (manifest.get("inputs") or {}).get(sn, {}),
        "measured_level": measured,
        "level_requested": level,
        "gate_passed": gate[level],
        "per_level": per_level,
        "checks": rows,
        "engine_errors": [{k: f.get(k) for k in ("message", "level")} for f in engine],
        "local_only_redacted": key in LOCAL_ONLY,
        "registry_findings": [
            {"check_id": c, "kg": k, "message": m, "count": n} for (c, k, m), n in sorted(reg_rows.items())
        ],
        "meta": meta or {},
    }


# --------------------------------------------------------------------------- combined markdown
TELLS = {
    "L1-SYNTAX": (
        "every data file in the checked folder parses as N-Triples/Turtle with rdflib",
        "nothing about content; riot in validate.py already checks the full output",
    ),
    "L1-LABEL": (
        "every typed node (except part-of-record nodes with an IRI under a record) has exactly one rdfs:label",
        "label quality or language; untyped nodes are never checked",
    ),
    "L1-PROV": (
        "every typed record carries core:sourceDataset and core:retrievedAt (parts may inherit from their record)",
        "that the provenance values are correct or that the dataset IRI resolves",
    ),
    "L1-SCRUB": (
        "no literal contains an e-mail address (the family regex; phone numbers are allowed by PI decision)",
        "other personal data (names, NPIs, free-text addresses)",
    ),
    "L1-LICENSED": (
        "no IRI or predicate from MedDRA, GMDN definitions or UMLS",
        "licence terms of our own sources (Health Canada, CWE): see void.ttl rights",
    ),
    "L1-CORE-OWNERSHIP": ("our ontology and data never declare terms in the core namespace", "-"),
    "L2-IDFORMAT": (
        "values of core identifier properties match ids/identifiers.yaml after normalization",
        "local identifier properties that are not mapped to core (see L2-COREIDS)",
    ),
    "L2-COREIDS": (
        "local properties that look like shared identifiers are mapped to (or emitted as) core properties",
        "detection is heuristic (name tokens, value patterns on the first 500 values)",
    ),
    "L2-MAPPING": (
        "every predicate used is core, a recognized standard, or declared in ontology.ttl",
        "that the declared domain/range are respected",
    ),
    "L2-CANONICAL": (
        "shared-identifier IRIs (PMID, NCT, DOI, FDA records) use the one canonical form",
        "identifiers stored only as literals",
    ),
    "L2-SHAPES": (
        "the data conforms to core-shapes.ttl and the registry profiles (no inference)",
        "our own shapes.ttl (validate.py runs those)",
    ),
    "L2-METADATA": (
        "void.ttl exists with a title, CC0 licence, a version matching the registry and a snapshot date",
        "which dataset kgctl picks when void.ttl has several titled datasets (it takes an arbitrary one)",
    ),
}


VARIANTS = (("", "as built"), (".conformed", "after kgctl conform"))
CLASS_NAMES = {
    "a": "real defect in our output",
    "b": "provisional-registration artifact",
    "c": "kgctl limitation",
    "untriaged": "not yet triaged",
}


def load_reports(reports_dir: Path) -> list[dict]:
    out = []
    for key in KEYS:
        for suffix, label in VARIANTS:
            p = Path(reports_dir) / f"kgctl_{key}{suffix}.json"
            if p.is_file():
                r = json.loads(p.read_text(encoding="utf-8"))
                r["_variant"] = label
                out.append(r)
    return out


def _checked(m: dict) -> str:
    mode = m.get("mode", "?")
    if mode == "sample":
        s = m.get("sample", {})
        try:
            return f"sample {s['triples_out']:,} of {s['triples_in']:,} triples (seed {s.get('seed')})"
        except (KeyError, TypeError, ValueError):
            return "sample"
    if mode == "full" and isinstance(m.get("triples"), int):
        return f"full ({m['triples']:,} triples)"
    return mode


def report(reports_dir: Path) -> str:
    reps = load_reports(reports_dir)
    L = ["# kgctl conformance (master-control gate) on our graphs", ""]
    L += [
        "Generated by `scripts/kgctl_check.sh`. kgctl is the PI's checker in bmedesign-kg (`kgctl check <graph> --path`):"
        " **L1** gates lakeFS `develop`, **L2** gates `main`. Our namespaces are provisional, so kgctl runs from a"
        " temporary copy of the master control with the provisional registry entries in"
        " `scripts/kgctl_registry_provisional.yaml`. Method, rules and triage classes: `docs/CONFORMANCE.md`.",
        "",
        "Root-cause classes: **a** real defect in our output, **b** provisional-registration artifact, **c** kgctl limitation.",
        "",
        "| graph | variant | run | checked | measured level | L1 | L2 | errors L1 / L2 | warnings |",
        "|---|---|---|---|---|---|---|---|---|",
    ]
    for r in reps:
        m, pl = r.get("meta", {}), r["per_level"]
        L.append(
            f"| {r['shortname']} | {r['_variant']} | {m.get('run_id', '?')} | {_checked(m)} | **{r['measured_level']}** |"
            f" {pl['L1']['result']} | {pl['L2']['result']} | {pl['L1']['errors']} / {pl['L2']['errors']} |"
            f" {pl['L1']['warnings'] + pl['L2']['warnings']} |"
        )
    for r in reps:
        m = r.get("meta", {})
        L += ["", f"## {r['shortname']} (`{r['key']}`), {r['_variant']}", ""]
        L.append(
            f"kgctl run `{r.get('kgctl_run_id')}`, control fingerprint `{(r.get('control') or {}).get('fingerprint')}`;"
            f" our run `{m.get('run_id')}`; kgctl exit {m.get('exit_code', '?')}, {m.get('seconds', '?')} s,"
            f" peak RSS {m.get('peak_rss_mb', '?')} MB."
            + (" Examples are redacted (local-only data)." if r.get("local_only_redacted") else "")
        )
        if r.get("engine_errors"):
            L.append(
                f"\n**kgctl crashed in {len(r['engine_errors'])} check(s)**: "
                + "; ".join(e["message"][:160] for e in r["engine_errors"])
            )
        L += [
            "",
            "| level | check | result | errors | warnings | root cause: class, count |",
            "|---|---|---|---|---|---|",
        ]
        for c in r["checks"]:
            causes = "; ".join(
                f"`{g['triage_id'] or 'untriaged'}` ({g['class']}): {g['errors'] + g['warnings']:,}"
                for g in c["groups"]
            )
            L.append(
                f"| {c['level']} | {c['check_id']} | {c['result']} | {c['errors']:,} | {c['warnings']:,} | {causes or '-'} |"
            )
        groups = [(c, g) for c in r["checks"] for g in c["groups"]]
        if groups:
            L += ["", "Root causes:", ""]
            for c, g in groups:
                ex = (g.get("examples") or [{}])[0]
                where = ", ".join(
                    f"{k} `{ex[k]}`" for k in ("subject", "predicate", "value", "file") if ex.get(k)
                )
                L.append(
                    f"- **{c['check_id']} / `{g['triage_id'] or 'untriaged'}`** ({CLASS_NAMES.get(g['class'], g['class'])},"
                    f" {g['errors']:,} errors, {g['warnings']:,} warnings; owner: {g.get('owner') or '?'}):"
                    f" {g.get('cause') or ex.get('message', '')} Fix: {g.get('fix') or '-'} Example: {where or ex.get('message', '-')}"
                )
        if r.get("registry_findings"):
            L += ["", "Registry findings in this run (about the registry copy, not this graph's data):", ""]
            for f in r["registry_findings"]:
                L.append(f"- {f['check_id']} `{f['kg']}`: {f['message']} (x{f['count']})")
    L += [
        "",
        "## What passing tells us, and what it does not",
        "",
        "| check | passing tells us | it does not tell us |",
        "|---|---|---|",
    ]
    for k, (yes, no) in TELLS.items():
        L.append(f"| {k} | {yes} | {no} |")
    L += [
        "",
        "Not covered by any kgctl check run here: L3 link integrity (needs every family graph loaded together), records"
        " outside a sample, and our own SHACL shapes and guard queries (`validate.py` runs those on the full output).",
        "",
    ]
    return "\n".join(L)


# --------------------------------------------------------------------------- CLI
def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sp = ap.add_subparsers(dest="cmd", required=True)
    p = sp.add_parser("discover")
    p.add_argument("key")
    p.add_argument("--root", required=True)
    p.add_argument("--run-id")
    p = sp.add_parser("stage")
    p.add_argument("key")
    p.add_argument("--root", required=True)
    p.add_argument("--dest", required=True)
    p.add_argument("--run-id")
    p = sp.add_parser("count")
    p.add_argument("key")
    p.add_argument("--info", required=True)
    p = sp.add_parser("sample")
    p.add_argument("--src", required=True)
    p.add_argument("--dest", required=True)
    p.add_argument("--base", required=True)
    p.add_argument("--target", type=int, default=250_000)
    p.add_argument("--seed", type=int, default=20261208)
    p.add_argument("--per-class", type=int, default=5)
    p = sp.add_parser("master")
    p.add_argument("--src", required=True)
    p.add_argument("--dest", required=True)
    p.add_argument("--fragment", required=True)
    p = sp.add_parser("parse")
    p.add_argument("key")
    p.add_argument("--run-folder", required=True)
    p.add_argument("--checks", required=True)
    p.add_argument("--out", required=True)
    p.add_argument("--meta")
    p.add_argument("--triage")
    p.add_argument("--level", choices=LEVELS, default="L2")
    p = sp.add_parser("report")
    p.add_argument("--reports", required=True)
    p.add_argument("--out")
    a = ap.parse_args(argv)

    if a.cmd == "discover":
        try:
            print(json.dumps(discover(Path(a.root), a.key, a.run_id), indent=1))
        except LookupError as e:
            print(str(e), file=sys.stderr)
            return 1
    elif a.cmd == "stage":
        try:
            info = discover(Path(a.root), a.key, a.run_id)
        except LookupError as e:
            print(str(e), file=sys.stderr)
            return 1
        stage(info, Path(a.dest))
        print(json.dumps(info, indent=1))
    elif a.cmd == "count":
        print(json.loads(Path(a.info).read_text(encoding="utf-8")).get("triples") or 0)
    elif a.cmd == "sample":
        man = sample(Path(a.src), Path(a.dest), a.base, a.target, a.seed, a.per_class)
        print(
            json.dumps(
                {
                    k: man[k]
                    for k in (
                        "seed",
                        "rate",
                        "triples_in",
                        "triples_out",
                        "classes_missing",
                        "predicates_missing",
                    )
                }
            )
        )
    elif a.cmd == "master":
        print(json.dumps(make_master(Path(a.src), Path(a.dest), Path(a.fragment)), indent=1))
    elif a.cmd == "parse":
        meta = json.loads(Path(a.meta).read_text(encoding="utf-8")) if a.meta else {}
        tri = (
            json.loads(Path(a.triage).read_text(encoding="utf-8"))["rules"]
            if a.triage and Path(a.triage).is_file()
            else []
        )
        rep = parse(a.key, Path(a.run_folder), Path(a.checks), meta, tri, a.level)
        Path(a.out).write_text(json.dumps(rep, indent=1) + "\n", encoding="utf-8")
        print(f"{a.key}: {rep['measured_level']} -> {a.out}")
    elif a.cmd == "report":
        md = report(Path(a.reports))
        if a.out:
            Path(a.out).write_text(md, encoding="utf-8")
        else:
            print(md)
    return 0


if __name__ == "__main__":
    sys.exit(main())
