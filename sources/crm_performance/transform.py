"""Abbott CRM Product Performance Reports -> RDF (N-Triples) + product code x edition-year table + ML features.

Inputs (raw dir of this run, written by fetch.py): editions.json, text/<key>.words.json.gz (method A),
text/<key>.layout.txt (method B), frink/*.tsv + gudid/*.json (link lookups).

Outputs in --out-dir:
  crm_performance-0000N.nt     the complete graph: editions, models, observations, counts, survival, longevity,
                               SKOS vocabularies, model -> GUDID record and model -> product code link nodes
  ontology.ttl, void.ttl       vocabulary and dataset description (licence: facts only, see README)
  category_year.csv            FDA product code x edition year (hub contract, hub/category_year/README.md)
  ml_features.csv (+ .dictionary.csv)  one row per model per edition
  links.csv, unresolved_models.csv     model -> GUDID resolution
  extraction/                  cells_a/b.csv.gz, cells.csv.gz (merged), pages.csv, agreement.json,
                               consistency.json, assembly_anomalies.csv, conflicts.csv (not loaded: not RDF)
  transform_stats.json         counts used by validate.py

Every number in the graph cites its edition (core:sourceDataset, core:sourceUrl = PDF URL#page=N) and page
(rel:sourcePage = PDF page, rel:printedPage = the page number printed in the footer).
"""

from __future__ import annotations

import csv
import gzip
import json
import os
import shutil
import sys
from collections import Counter, defaultdict
from concurrent.futures import ProcessPoolExecutor
from decimal import Decimal
from pathlib import Path

from rdflib import Literal, Namespace, URIRef
from rdflib.namespace import OWL, RDF, RDFS, SKOS, XSD

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from common.iri import LINK_SCORE, ref_labeler, ref_product_code, ref_udi_identifier  # noqa: E402
from common.manifest import Manifest, read_json, write_json_atomic  # noqa: E402
from common.provenance import provenance_triples  # noqa: E402
from common.rdfio import NTriplesWriter, gyear  # noqa: E402
from common.void import void_ttl  # noqa: E402
from sources.crm_performance import agreement, consistency, corrections, linking, models, vocab  # noqa: E402
from sources.crm_performance import assemble as asm_mod  # noqa: E402
from sources.crm_performance import iri as I  # noqa: E402
from sources.crm_performance.common_args import EXIT_FAILED, EXIT_OK, parse_args  # noqa: E402

HERE = Path(__file__).resolve().parent
T = I.T
MANUFACTURER = "Abbott (formerly St. Jude Medical)"
VOID = Namespace("http://rdfs.org/ns/void#")
DCT = "http://purl.org/dc/terms/"
LICENCE_NOTE = ("Facts (numbers, model numbers, dates) extracted from the Abbott CRM Product Performance Report, "
                "(c) Abbott, All Rights Reserved. Only facts are reproduced, each cited to edition and page; the "
                "report text and PDFs are not redistributed.")  # fmt: skip
SURV_PREF = {"lead": "overall", "generator": "excluding_normal_battery_depletion"}


def log(msg: str) -> None:
    print(f"[crm_performance transform] {msg}", flush=True)


# ---------------------------------------------------------------------------------------------- extraction
def _extract_one(args: tuple[str, str, str]) -> dict:
    """Runs both methods on one edition (separate process; A and B never share state)."""
    key, words_path, layout_path = args
    from sources.crm_performance import extract_layout as B
    from sources.crm_performance import extract_plumber as A

    ca, pa, ea = A.extract_words_doc(A.load_words(words_path), key)
    cb, pb, eb = B.extract_text(Path(layout_path).read_text(encoding="utf-8"), key)
    return {"key": key, "a": (ca, pa, ea), "b": (cb, pb, eb)}


def extract_all(raw_dir: Path, keys: list[str], workers: int) -> dict:
    jobs = [
        (k, str(raw_dir / "text" / f"{k}.words.json.gz"), str(raw_dir / "text" / f"{k}.layout.txt"))
        for k in keys
    ]
    for _k, w, lpath in jobs:
        for p in (w, lpath):
            if not Path(p).exists():
                raise FileNotFoundError(p)
    out = {"cells_a": [], "cells_b": [], "pages_a": [], "pages_b": [], "errors_a": [], "errors_b": []}
    if workers <= 1:
        results = [_extract_one(j) for j in jobs]
    else:
        with ProcessPoolExecutor(max_workers=workers) as ex:
            results = list(ex.map(_extract_one, jobs))
    for r in sorted(results, key=lambda r: r["key"]):
        (ca, pa, ea), (cb, pb, eb) = r["a"], r["b"]
        out["cells_a"] += ca
        out["pages_a"] += pa
        out["errors_a"] += ea
        out["cells_b"] += cb
        out["pages_b"] += pb
        out["errors_b"] += eb
        log(f"{r['key']}: A {len(ca)} cells / {len(ea)} errors, B {len(cb)} cells / {len(eb)} errors")
    return out


CELL_COLS = ["edition", "page", "table", "row", "dagger", "field", "value"]


def write_cells(path: Path, cells: list[dict], extra: tuple[str, ...] = ()) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    cols = CELL_COLS + list(extra)
    rows = sorted(
        cells,
        key=lambda c: (c["edition"], int(c["page"]), c["table"], c["row"], str(c.get("dagger")), c["field"]),
    )
    with gzip.open(path, "wt", encoding="utf-8", newline="") as fh:
        w = csv.writer(fh, lineterminator="\n")
        w.writerow(cols)
        for c in rows:
            # merged cells carry the decided "value"; the methods' own cells only "raw"
            w.writerow([c.get("value", c.get("raw")) if k == "value" else c.get(k, "") for k in cols])


def read_cells(path: Path) -> list[dict]:
    with gzip.open(path, "rt", encoding="utf-8", newline="") as fh:
        return [dict(r) for r in csv.DictReader(fh)]


def write_csv(path: Path, header: list[str], rows: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=header, extrasaction="ignore", lineterminator="\n")
        w.writeheader()
        for r in rows:
            w.writerow(r)


# ---------------------------------------------------------------------------------------------- helpers
def rate_parts(raw: str) -> tuple[Decimal | None, Decimal | None]:
    """'0.35%' -> (0.35, None); '<0.01%' -> (None, 0.01)."""
    try:
        v, below = asm_mod.to_pct(raw)
    except ValueError:
        return None, None
    return (None, v) if below else (v, None)


def months_of(interval: str) -> int:
    return int(interval[1:]) * (12 if interval[0] == "y" else 1)


def interval_label(interval: str) -> str:
    n = int(interval[1:])
    return f"{n} year{'s' if n != 1 else ''}" if interval[0] == "y" else f"{n} months"


def not_reported_keys(cells: list[dict]) -> list[dict]:
    """Count cells a table prints for its other rows (or the other therapy column of a detail page) but leaves
    blank for this row: these are "not reported", which is not the same as a printed 0."""
    by_tab: dict[tuple, dict[tuple, set[str]]] = defaultdict(lambda: defaultdict(set))
    for c in cells:
        f = c["field"]
        if not (f.endswith(".qty") or f.endswith(".rate")):
            continue
        by_tab[(c["edition"], int(c["page"]), c["table"])][(c["row"], str(c.get("dagger")))].add(f)
    out = []
    for (ed, page, table), rows in by_tab.items():
        if table == "detail":
            for (row, dg), fs in rows.items():
                ctx: dict[str, set[str]] = defaultdict(set)
                for f in fs:
                    p = f.split(".")
                    if p[0] in ("with", "without"):
                        ctx[p[0]].add(".".join(p[1:]))
                if len(ctx) == 2:
                    union = ctx["with"] | ctx["without"]
                    for t in ("with", "without"):
                        for rest in sorted(union - ctx[t]):
                            out.append({"edition": ed, "page": page, "table": table, "row": row, "dagger": dg,
                                        "field": f"{t}.{rest}"})  # fmt: skip
            continue
        union = set().union(*rows.values())
        for (row, dg), fs in rows.items():
            for f in sorted(union - fs):
                out.append(
                    {"edition": ed, "page": page, "table": table, "row": row, "dagger": dg, "field": f}
                )
    return out


# ---------------------------------------------------------------------------------------------- build
def build(raw_dir: Path, out_dir: Path, run_id: str, workers: int = 3, extracted: dict | None = None) -> dict:
    raw_dir, out_dir = Path(raw_dir), Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    xdir = out_dir / "extraction"
    eds_all = json.loads((raw_dir / "editions.json").read_text())["editions"]
    eds = [e for e in eds_all if e.get("in_scope") and e.get("status") != "refused"]
    if not eds:
        raise RuntimeError("no in-scope editions in editions.json")
    ed_info = {e["key"]: e for e in eds}
    keys = sorted(ed_info, key=lambda k: tuple(int(x) for x in k.split("-")))
    last_of_year = {}
    for k in keys:
        last_of_year[int(k.split("-")[0])] = k
    renders = {k: read_json(raw_dir / "text" / f"{k}.render.json") or {} for k in keys}

    # ---- 1. two independent extractions + agreement -------------------------------------------------
    X = extracted or extract_all(raw_dir, keys, workers)
    write_cells(xdir / "cells_a.csv.gz", X["cells_a"])
    write_cells(xdir / "cells_b.csv.gz", X["cells_b"])
    cmp = agreement.compare(X["cells_a"], X["cells_b"])
    read = {(c["edition"], int(c["page"])) for c in X["cells_a"] + X["cells_b"]}
    err_a = agreement.check_errors(X["errors_a"], "A", pages=read)
    err_b = agreement.check_errors(X["errors_b"], "B", pages=read)
    merged, corr_info = corrections.apply(cmp["merged"])
    write_cells(xdir / "cells.csv.gz", merged, ("agreement",))
    pages = {(p["edition"], int(p["page"])): p for p in X["pages_b"]}
    write_csv(xdir / "pages.csv", ["edition", "page", "printed_page", "kind", "section"],
              sorted(pages.values(), key=lambda p: (p["edition"], int(p["page"]))))  # fmt: skip
    agree_out = {
        "summary": cmp["summary"],
        "unresolved": cmp["unresolved"][:500],
        "stale_adjudications": cmp["stale"],
        "errors": {"A": err_a, "B": err_b},
        "label_corrections": corr_info,
        "disagreements": cmp["disagreements"],
    }
    write_json_atomic(xdir / "agreement.json", agree_out)
    log(f"agreement {cmp['summary']['agreement_rate']} over {cmp['summary']['cells_union']} cells, "
        f"{cmp['summary']['disagreements']} disagreements, {cmp['summary']['unresolved']} unresolved, "
        f"errors unaccepted A {len(err_a['unaccepted'])} B {len(err_b['unaccepted'])}")  # fmt: skip

    # ---- 2. assemble + consistency -------------------------------------------------------------------
    page_sections = {k: vocab.normalise_section(p.get("section", "")) for k, p in pages.items()}
    A = asm_mod.assemble(merged, page_sections)
    viol = consistency.run(A)
    cons = consistency.evaluate(viol, pages=set(pages))
    write_json_atomic(xdir / "consistency.json", cons)
    write_csv(
        xdir / "assembly_anomalies.csv",
        ["edition", "page", "table", "row", "kind", "field", "value"],
        A.anomalies,
    )
    write_csv(xdir / "conflicts.csv", ["key", "value", "page", "table", "other_value", "other_page", "other_table"],
              A.conflicts)  # fmt: skip
    nr = not_reported_keys(merged)

    # ---- 3. links ------------------------------------------------------------------------------------
    matches, devices, gudid = linking.load_lookups(raw_dir)
    all_models = sorted({m for o in A.observations.values() for m in o.models})
    R = linking.resolve(all_models, matches, devices, gudid)

    # ---- 4. graph ------------------------------------------------------------------------------------
    stats: Counter = Counter()
    for f in out_dir.glob("crm_performance-*.nt"):
        f.unlink()
    pdf_url = {k: ed_info[k]["url"] for k in keys}

    def printed(ed: str, page: int) -> int | None:
        p = pages.get((ed, page))
        v = p.get("printed_page") if p else None
        return int(v) if v not in (None, "") else None

    def src_url(ed: str, page: int | None) -> str:
        return pdf_url[ed] + (f"#page={page}" if page else "")

    with NTriplesWriter(out_dir, "crm_performance", forbidden_predicates={str(OWL.sameAs)}) as w:
        add = w.add
        ds_links = I.dataset("gudid-links")
        ds_vocab = I.dataset("vocabulary")
        ds_of = {k: I.dataset(f"ppr-{k}") for k in keys}

        def prov(s, ds, rec, url=None, at=None):
            w.add_all(provenance_triples(s, ds, at, rec, url))

        lookups = read_json(raw_dir / "lookups.json") or {}
        links_at = lookups.get("retrieved_at") or max(ed_info[k]["retrieved_at"] for k in keys)
        vocab_at = max(ed_info[k]["retrieved_at"] for k in keys)

        # datasets + editions
        for k in keys:
            e, ds, en = ed_info[k], ds_of[k], I.edition(k)
            add(ds, RDF.type, VOID.Dataset)
            add(ds, RDFS.label, f"Abbott CRM Product Performance Report {e['label']} (PDF)")
            add(ds, URIRef(DCT + "source"), URIRef(e["url"]))
            add(ds, URIRef(DCT + "rights"), LICENCE_NOTE)
            add(I.dataset("crm-performance"), VOID.subset, ds)
            prov(ds, ds, f"dataset/ppr-{k}", e["url"], e["retrieved_at"])
            add(en, RDF.type, T("ReportEdition"))
            add(en, RDFS.label, f"Abbott CRM Product Performance Report, {e['label']}")
            add(en, T("editionKey"), k)
            add(en, T("editionYear"), gyear(e["year"]))
            add(en, T("editionNumber"), int(e["number"]))
            add(en, T("isLastEditionOfYear"), last_of_year[e["year"]] == k)
            add(en, T("pdfSha256"), e["sha256"])
            pc = renders[k].get("pages") or e.get("pages")
            add(en, T("pageCount"), int(pc) if pc else None)
            prov(en, ds, f"edition/{k}", e["url"], e["retrieved_at"])
            stats["editions"] += 1
        add(ds_links, RDF.type, VOID.Dataset)
        add(
            ds_links,
            RDFS.label,
            "Model -> GUDID device record links (FRINK medical-device-kg lookup + AccessGUDID cross-check)",
        )
        add(I.dataset("crm-performance"), VOID.subset, ds_links)
        prov(ds_links, ds_links, "dataset/gudid-links", None, links_at)
        add(ds_vocab, RDF.type, VOID.Dataset)
        add(
            ds_vocab,
            RDFS.label,
            "crm_performance controlled vocabularies (failure modes, clinical categories, device types)",
        )
        add(I.dataset("crm-performance"), VOID.subset, ds_vocab)
        prov(ds_vocab, ds_vocab, "dataset/vocabulary", None, vocab_at)

        # vocabularies (SKOS)
        sch = {
            n: I.scheme(n) for n in ("failure-mode", "harmonised-class", "clinical-category", "device-type")
        }
        for n, s in sch.items():
            add(s, RDF.type, SKOS.ConceptScheme)
            add(s, RDFS.label, f"crm_performance {n.replace('-', ' ')} scheme")
            prov(s, ds_vocab, f"scheme/{n}", None, vocab_at)
        for slug, (label, defin) in sorted(vocab.HARMONISED.items()):
            c = I.harmonised_class(slug)
            for p, o in ((RDF.type, T("HarmonisedClass")), (RDF.type, SKOS.Concept), (SKOS.inScheme, sch["harmonised-class"]),
                         (SKOS.prefLabel, Literal(label, lang="en")), (RDFS.label, label), (SKOS.definition, Literal(defin, lang="en")),
                         (SKOS.notation, slug)):  # fmt: skip
                add(c, p, o)
            prov(c, ds_vocab, f"harmonised-class/{slug}", None, vocab_at)
        for slug, (label, harm, counts_as, parent) in sorted(vocab.FAILURE_MODES.items()):
            c = I.failure_mode(slug)
            for p, o in ((RDF.type, T("FailureMode")), (RDF.type, SKOS.Concept), (SKOS.inScheme, sch["failure-mode"]),
                         (SKOS.prefLabel, Literal(label, lang="en")), (RDFS.label, label), (SKOS.notation, slug),
                         (SKOS.broadMatch, I.harmonised_class(harm)), (T("countsAsDeviceMalfunction"), counts_as),
                         (T("isAggregate"), slug == "total")):  # fmt: skip
                add(c, p, o)
            if parent:
                add(c, SKOS.broader, I.failure_mode(parent))
                add(c, T("isSubcategoryOf"), I.failure_mode(parent))
            prov(c, ds_vocab, f"failure-mode/{slug}", None, vocab_at)
        for slug, label in sorted(vocab.CLINICAL.items()):
            c = I.clinical_category(slug)
            for p, o in ((RDF.type, T("ClinicalCategory")), (RDF.type, SKOS.Concept), (SKOS.inScheme, sch["clinical-category"]),
                         (SKOS.prefLabel, Literal(label, lang="en")), (RDFS.label, label), (SKOS.notation, slug),
                         (T("isAggregate"), slug == "total")):  # fmt: skip
                add(c, p, o)
            prov(c, ds_vocab, f"clinical-category/{slug}", None, vocab_at)
        for slug, label in sorted(vocab.DEVICE_TYPES.items()):
            c = I.device_type(slug)
            for p, o in ((RDF.type, T("DeviceType")), (RDF.type, SKOS.Concept), (SKOS.inScheme, sch["device-type"]),
                         (SKOS.prefLabel, Literal(label, lang="en")), (RDFS.label, label), (SKOS.notation, slug)):  # fmt: skip
                add(c, p, o)
            prov(c, ds_vocab, f"device-type/{slug}", None, vocab_at)

        # models
        model_obs: dict[str, list] = defaultdict(list)
        for o in A.observations.values():
            for m in o.models:
                model_obs[m].append(o)
        model_type: dict[str, tuple | None] = {}
        model_rows = {}
        for m in sorted(model_obs):
            obs_m = sorted(
                model_obs[m], key=lambda o: (tuple(int(x) for x in o.edition.split("-")), o.population)
            )
            first, last = obs_m[0].edition, obs_m[-1].edition
            # attributes: latest edition that prints them (detail page preferred by assembly)
            attrs: dict[str, asm_mod.Fact] = {}
            for o in obs_m:
                for k, f in o.attrs.items():
                    if len(k) == 1:
                        attrs[k[0]] = f
                    elif k == ("us_regulatory_approval", m):  # approval printed per member of a group
                        attrs["us_regulatory_approval"] = f
            types = [asm_mod.device_type_of(o) for o in reversed(obs_m)]
            dt = next((t for t in types if t), None)
            model_type[m] = dt
            s = I.model(m)
            fam = attrs.get("family")
            add(s, RDF.type, T("DeviceModel"))
            add(s, RDFS.label, f"Abbott model {m}" + (f" ({fam.value})" if fam else ""))
            add(s, T("modelNumber"), m)
            add(s, T("manufacturerName"), MANUFACTURER)
            add(s, T("familyName"), fam.value if fam else None)
            if dt:
                add(s, T("deviceType"), I.device_type(dt[0]))
                add(s, T("chamberConfiguration"), dt[2])
            ap = attrs.get("us_regulatory_approval")
            add(s, T("usApprovalMonth"), Literal(ap.value, datatype=XSD.gYearMonth) if ap else None)
            for a, p in (
                ("insulation", "insulation"),
                ("type_and_or_fixation", "fixation"),
                ("polarity", "polarity"),
            ):
                add(s, T(p), attrs[a].value if a in attrs else None)
            add(s, T("steroidEluting"), attrs["steroid"].value if "steroid" in attrs else None)
            add(
                s,
                T("maxDeliveredEnergyJoules"),
                attrs["max_delivered_energy"].value if "max_delivered_energy" in attrs else None,
            )
            add(s, T("firstEdition"), I.edition(first))
            add(s, T("lastEdition"), I.edition(last))
            lastpage = min(obs_m[-1].pages)
            prov(s, ds_of[last], f"model/{m}", src_url(last, lastpage), ed_info[last]["retrieved_at"])
            model_rows[m] = {"first": first, "last": last, "family": fam.value if fam else "", "type": dt}
            stats["models"] += 1

        # observations and their facts
        def fact_common(s, ed, f: asm_mod.Fact, rec: str):
            add(s, T("sourcePage"), int(f.page))
            add(s, T("printedPage"), printed(ed, int(f.page)))
            add(s, T("sourceTable"), f.table)
            prov(s, ds_of[ed], rec, src_url(ed, int(f.page)), ed_info[ed]["retrieved_at"])

        for (ed, g, pop), o in sorted(A.observations.items()):
            s = I.observation(ed, g, pop)
            add(s, RDF.type, T("PerformanceObservation"))
            add(s, RDFS.label, f"{' / '.join(o.models)} ({pop.replace('_', '-')}) in PPR {ed}")
            add(s, T("inEdition"), I.edition(ed))
            for m in o.models:
                add(s, T("observedModel"), I.model(m))
            add(s, T("reportedAs"), " | ".join(sorted(o.labels)))
            add(s, T("population"), pop)
            add(s, T("hasDetailPage"), bool(o.detail_pages))
            at = o.attrs
            main_page = min(o.detail_pages or o.pages)  # the detail page when there is one
            cited: list[tuple[str, asm_mod.Fact]] = []
            for a, p in (("registered_us_implants", "registeredUsImplants"), ("estimated_active_us_implants", "estimatedActiveUsImplants"),
                         ("worldwide_sales", "worldwideSales"), ("normal_battery_depletion", "normalBatteryDepletion"),
                         ("number_of_us_advisories", "numberOfUsAdvisories"), ("acute_returned", "acuteReturnedForAnalysis"),
                         ("chronic_returned", "chronicReturnedForAnalysis")):  # fmt: skip
                if (a,) in at:
                    add(s, T(p), int(at[(a,)].value))
                    cited.append((p, at[(a,)]))
            if ("estimated_longevity",) in at:
                add(s, T("estimatedLongevityYears"), Decimal(at[("estimated_longevity",)].value))
                cited.append(("estimatedLongevityYears", at[("estimated_longevity",)]))
            for scope, p in (("us", "percentReturnedUs"), ("worldwide", "percentReturnedWorldwide")):
                f = next(
                    (
                        at[(f"pct_returned_{scope}_{t}",)]
                        for t in ("without", "all", "with")
                        if (f"pct_returned_{scope}_{t}",) in at
                    ),
                    None,
                )
                if f is not None:
                    add(s, T(p), Decimal(f.value))
                    cited.append((p, f))
            for (
                p,
                f,
            ) in cited:  # an attribute printed on another page than the observation's gets its own citation
                if int(f.page) == main_page:
                    continue
                c = URIRef(f"{s}/cite/{p}")
                add(c, RDF.type, T("AttributeCitation"))
                add(c, T("ofObservation"), s)
                add(c, T("citedProperty"), T(p))
                fact_common(c, ed, f, f"observation/{ed}/{g}/{pop}/{p}")
                stats["attribute_citations"] += 1
            add(s, T("sourcePage"), main_page)
            add(s, T("printedPage"), printed(ed, main_page))
            prov(
                s,
                ds_of[ed],
                f"observation/{ed}/{g}/{pop}",
                src_url(ed, min(o.detail_pages or o.pages)),
                ed_info[ed]["retrieved_at"],
            )
            stats["observations"] += 1

        other = other_printing_counts(A.conflicts)
        cnt_nodes: dict[tuple, dict] = defaultdict(dict)
        for (ed, g, pop, scope, therapy, mode, q), f in A.counts.items():
            cnt_nodes[(ed, g, pop, scope, therapy, mode)][q] = f
        for key in sorted(cnt_nodes):
            ed, g, pop, scope, therapy, mode = key
            qf, rf = cnt_nodes[key].get("qty"), cnt_nodes[key].get("rate")
            if mode not in vocab.FAILURE_MODES:
                stats["counts_unknown_mode"] += 1
                continue
            s = I.count(ed, g, pop, scope, therapy, mode)
            add(s, RDF.type, T("MalfunctionCount"))
            add(s, T("ofObservation"), I.observation(ed, g, pop))
            add(s, T("scope"), scope)
            add(s, T("therapyImpact"), therapy)
            add(s, T("failureMode"), I.failure_mode(mode))
            if qf is not None:
                add(s, T("quantity"), int(qf.value))
                oc = other.get((ed, g, pop, scope, therapy, mode, "qty"))
                # printed twice with different values: the other printing too, so users see it (D5)
                if oc is not None:
                    add(s, T("quantityInOtherPrinting"), oc["other_value"])
                    add(s, T("otherPrintingPage"), int(oc["other_page"]))
                    add(s, T("otherPrintingTable"), oc["other_table"])
                    stats["counts_printed_differently"] += 1
            add(s, T("reportStatus"), "reported" if qf is not None else "quantity_not_reported")
            if rf is not None:
                v, below = rate_parts(rf.value)
                add(s, T("ratePercent"), v)
                add(s, T("rateBelowPercent"), below)
                add(s, T("rateAsPrinted"), rf.raw.replace(" ", ""))
            fact_common(s, ed, qf or rf, f"count/{ed}/{g}/{pop}/{scope}/{therapy}/{mode}")
            stats["malfunction_counts"] += 1
        # printed blanks: not reported (distinct from a printed 0)
        for c in nr:
            p = c["field"].split(".")
            table, ed = c["table"], c["edition"]
            if p[-1] != "qty":
                continue
            g = models.group_key(c["row"])
            mk = asm_mod._marker({"row": c["row"], "dagger": c["dagger"]})
            pop = mk or ("non_advisory" if (ed, g, "advisory") in A.observations else "all")
            if (ed, g, pop) not in A.observations:
                continue
            if table == "detail":
                if p[0] not in ("with", "without", "all", "malf"):
                    continue
                scope, therapy, mode = "us", asm_mod.THERAPY.get(p[0], "not_split"), ".".join(p[1:-1])
            elif table.startswith(("gen_malf_", "lead_malf_")):
                scope = "worldwide" if "_ww" in table else "us"
                therapy = ("with_compromised_therapy" if table.endswith("_with") else
                           "without_compromised_therapy" if table.endswith("_without") else "not_split")  # fmt: skip
                mode = ".".join(p[:-1])
            else:
                continue
            if mode not in vocab.FAILURE_MODES or (ed, g, pop, scope, therapy, mode) in cnt_nodes:
                continue  # printed somewhere (detail or summary), or only the rate is printed: node already written
            s = I.count(ed, g, pop, scope, therapy, mode)
            add(s, RDF.type, T("MalfunctionCount"))
            add(s, T("ofObservation"), I.observation(ed, g, pop))
            add(s, T("scope"), scope)
            add(s, T("therapyImpact"), therapy)
            add(s, T("failureMode"), I.failure_mode(mode))
            add(s, T("reportStatus"), "not_reported")
            add(s, T("sourcePage"), int(c["page"]))
            add(s, T("printedPage"), printed(ed, int(c["page"])))
            add(s, T("sourceTable"), table)
            prov(
                s,
                ds_of[ed],
                f"count/{ed}/{g}/{pop}/{scope}/{therapy}/{mode}",
                src_url(ed, int(c["page"])),
                ed_info[ed]["retrieved_at"],
            )
            stats["malfunction_counts_not_reported"] += 1

        cl_nodes: dict[tuple, dict] = defaultdict(dict)
        for (ed, g, pop, phase, cat, q), f in A.clinical.items():
            cl_nodes[(ed, g, pop, phase, cat)][q] = f
        for key in sorted(cl_nodes):
            ed, g, pop, phase, cat = key
            if cat not in vocab.CLINICAL:
                stats["clinical_unknown_category"] += 1
                continue
            qf, rf = cl_nodes[key].get("qty"), cl_nodes[key].get("rate")
            s = I.clinical(ed, g, pop, phase, cat)
            add(s, RDF.type, T("ClinicalObservationCount"))
            add(s, T("ofObservation"), I.observation(ed, g, pop))
            add(s, T("phase"), phase)
            add(s, T("clinicalCategory"), I.clinical_category(cat))
            if qf is not None:
                add(s, T("quantity"), int(qf.value))
            add(s, T("reportStatus"), "reported" if qf is not None else "quantity_not_reported")
            if rf is not None:
                v, below = rate_parts(rf.value)
                add(s, T("ratePercent"), v)
                add(s, T("rateBelowPercent"), below)
                add(s, T("rateAsPrinted"), rf.raw.replace(" ", ""))
            fact_common(s, ed, qf or rf, f"clinical/{ed}/{g}/{pop}/{phase}/{cat}")
            stats["clinical_counts"] += 1

        sv_nodes: dict[tuple, dict] = defaultdict(dict)
        for (ed, g, pop, basis, source, interval, metric), f in A.survival.items():
            sv_nodes[(ed, g, pop, basis, source, interval)][metric] = f
        for key in sorted(sv_nodes):
            ed, g, pop, basis, source, interval = key
            d = sv_nodes[key]
            pf = d.get("survival_probability")
            anyf = pf or next(iter(d.values()))
            s = I.survival(ed, g, pop, source, basis, interval)
            add(s, RDF.type, T("SurvivalPoint"))
            add(s, T("ofObservation"), I.observation(ed, g, pop))
            add(s, T("survivalBasis"), basis)
            add(s, T("estimateSource"), source)
            add(s, T("intervalLabel"), interval_label(interval))
            add(s, T("monthsAfterImplant"), months_of(interval))
            add(s, T("survivalPercent"), Decimal(pf.value) if pf else None)
            if "standard_error" in d:
                add(s, T("standardErrorPercent"), Decimal(d["standard_error"].value))
            if "sample_size" in d:
                add(s, T("sampleSize"), int(d["sample_size"].value))
            fact_common(s, ed, anyf, f"survival/{ed}/{g}/{pop}/{source}/{basis}/{interval}")
            stats["survival_points"] += 1

        for (ed, g, pop, pacing), f in sorted(A.longevity.items()):
            s = I.longevity(ed, g, pop, pacing)
            add(s, RDF.type, T("LongevityEstimate"))
            add(s, T("ofObservation"), I.observation(ed, g, pop))
            add(s, T("pacingCondition"), pacing)
            add(s, T("longevityYears"), Decimal(f.value))
            fact_common(s, ed, f, f"longevity/{ed}/{g}/{pop}/{pacing}")
            stats["longevity_estimates"] += 1

        # links: model -> GUDID device record, model -> product code (via the records)
        pc_of: dict[str, dict[str, list[dict]]] = defaultdict(lambda: defaultdict(list))
        for ln in sorted(R["links"], key=lambda r: (r["model"], r["record_key"])):
            subj, obj = I.model(ln["model"]), I.ref_udi_record(ln["record_key"])
            s = I.link(subj, obj, ln["method"])
            label = f"{ln['brand']} ({ln['company']})".strip()
            add(s, RDF.type, T("LinkAssertion"))
            add(
                s, RDFS.label, f"candidate model-udidevice: {ln['model']} -> {label} [{ln['record_key'][:8]}]"
            )
            add(s, T("linkType"), "model-udidevice")
            add(s, T("linkSubject"), subj)
            add(s, T("linkObject"), obj)
            add(s, T("method"), ln["method"])
            add(s, T(LINK_SCORE), Decimal(str(ln["confidence"])))  # 0-1; not core:confidence
            add(s, T("evidence"), ln["evidence"])
            add(s, T("reviewStatus"), "unreviewed")
            add(s, T("targetLabel"), label)
            if ln.get("primary_di"):
                add(s, T("targetDeviceIdentifier"), ref_udi_identifier(ln["primary_di"]))
            lab = (ln.get("labeler") or "").rsplit("/", 1)[-1]
            if lab.isdigit() and len(lab) == 9:
                add(s, T("targetLabeler"), ref_labeler(lab))
            prov(s, ds_links, f"link/{ln['model']}/{ln['record_key']}", None, links_at)
            stats["links_model_udidevice"] += 1
            stats[f"links_method_{ln['method']}"] += 1
            for pc in (ln.get("product_codes") or "").split():
                pc_of[ln["model"]][pc].append({**ln, "_node": s})
        for m in sorted(pc_of):
            for pc in sorted(pc_of[m]):
                recs = pc_of[m][pc]
                subj, obj = I.model(m), ref_product_code(pc)
                s = I.link(subj, obj, "via-gudid")
                add(s, RDF.type, T("LinkAssertion"))
                add(s, RDFS.label, f"candidate model-productcode: {m} -> {pc}")
                add(s, T("linkType"), "model-productcode")
                add(s, T("linkSubject"), subj)
                add(s, T("linkObject"), obj)
                add(s, T("method"), "via-gudid")
                add(s, T(LINK_SCORE), max(Decimal(str(r["confidence"])) for r in recs))
                add(s, T("evidence"), f"product code {pc} on {len(recs)} linked GUDID record(s) of model {m}")
                add(s, T("reviewStatus"), "unreviewed")
                add(s, T("targetLabel"), pc)
                for r in recs:
                    add(s, T("viaDeviceRecord"), r["_node"])
                prov(s, ds_links, f"link/{m}/{pc}", None, links_at)
                stats["links_model_productcode"] += 1
        w.close()
        writer_summary = w.summary()

    shutil.copyfile(HERE / "ontology.ttl", out_dir / "ontology.ttl")
    # void.ttl in the family form (common/void.py) with this folder's void.ttl merged in. The licence is stated
    # as it is (no CC0 claim for facts from an All Rights Reserved report): whether they can be released under
    # CC0 is a PI decision (docs/CONFORMANCE.md), so kgctl L2-METADATA reports it until then.
    (out_dir / "void.ttl").write_text(
        void_ttl(
            I.RELIABILITY,
            "Abbott CRM Product Performance Reports: extracted facts (device-reliability-kg)",
            max(ed_info[k]["retrieved_at"] for k in keys),
            license="Not CC0 (pending PI decision): " + LICENCE_NOTE,
            triples=writer_summary["triples"],
            iri=str(I.dataset("crm-performance")),
            extra=(HERE / "void.ttl").read_text(encoding="utf-8"),
        ),
        encoding="utf-8",
    )

    # ---- 5. tables -----------------------------------------------------------------------------------
    links_rows = sorted(R["links"], key=lambda r: (r["model"], r["record_key"]))
    write_csv(out_dir / "links.csv", ["model", "record_key", "method", "confidence", "model_number", "catalog_number",
              "company", "brand", "labeler", "product_codes", "primary_di", "gudid_crosscheck", "gudid_lists_record",
              "evidence"], links_rows)  # fmt: skip
    unres = []
    for u in R["unresolved"]:
        dt = model_type.get(u["model"])
        unres.append({**u, "device_type": dt[0] if dt else ""})
    write_csv(
        out_dir / "unresolved_models.csv",
        ["model", "device_type", "reason", "gudid_status", "gudid_record_keys"],
        unres,
    )
    res = resolution_by_type(all_models, model_type, R)
    cy = category_year(A, ed_info, last_of_year, pc_of)
    write_csv(out_dir / "category_year.csv", CY_COLS, cy)
    feats = ml_features(A, ed_info, last_of_year, model_type, pc_of)
    write_csv(out_dir / "ml_features.csv", ML_COLUMNS, feats)
    write_csv(out_dir / "ml_features.dictionary.csv", ["column", "role", "type", "unit", "meaning"],
              [dict(zip(("column", "role", "type", "unit", "meaning"), r, strict=True)) for r in ML_DICT])  # fmt: skip
    (out_dir / "ml_features.dictionary.md").write_text(ml_dictionary_md(), encoding="utf-8")

    summary = {
        "editions": keys,
        "stats": dict(sorted(stats.items())),
        "writer": writer_summary,
        "agreement": cmp["summary"] | {"errors_unaccepted_a": len(err_a["unaccepted"]), "errors_unaccepted_b": len(err_b["unaccepted"]),
                                       "errors_accepted_a": len(err_a["accepted"]), "errors_accepted_b": len(err_b["accepted"])},
        "label_corrections": corr_info,
        "consistency": {"hard": {k: {"violations": v["violations"], "excepted": v["excepted"], "failing": len(v["failing"])}
                                 for k, v in cons["hard"].items()},
                        "soft": {k: v["n"] for k, v in cons["soft"].items()}, "stale_exceptions": len(cons["stale_exceptions"])},
        "assembly": {"observations": len(A.observations), "counts": len(A.counts), "clinical": len(A.clinical),
                     "survival": len(A.survival), "longevity": len(A.longevity),
                     "anomalies": dict(Counter(a["kind"] for a in A.anomalies)), "conflicts": len(A.conflicts),
                     "not_reported_cells": len(nr)},
        "models": len(all_models),
        "resolution_by_type": res,
        "links": len(R["links"]),
        "unresolved": len(R["unresolved"]),
        "rejected_candidates": len(R["rejected"]),
        "product_codes": sorted({pc for m in pc_of for pc in pc_of[m]}),
        "category_year_rows": len(cy),
        "ml_feature_rows": len(feats),
    }  # fmt: skip
    write_json_atomic(out_dir / "transform_stats.json", summary)
    return summary


def resolution_by_type(all_models, model_type, R) -> dict:
    linked = {r["model"] for r in R["links"]}
    by: dict[str, Counter] = defaultdict(Counter)
    for m in all_models:
        t = model_type.get(m)
        k = t[0] if t else "unknown"
        by[k]["models"] += 1
        by[k]["resolved"] += m in linked
    return {k: {"models": v["models"], "resolved": v["resolved"], "rate": round(v["resolved"] / v["models"], 4)}
            for k, v in sorted(by.items())}  # fmt: skip


# ---------------------------------------------------------------------------------------------- category_year
CY_COLS = ["product_code", "year", "edition", "models_reported", "observations", "registered_us_implants",
           "estimated_active_us_implants", "us_malfunctions", "us_malfunctions_compromised_therapy",
           "us_malfunctions_per_1000_registered", "models_with_advisory_population", "coverage"]  # fmt: skip


LABEL_TOTALS = ("with_compromised_therapy", "without_compromised_therapy", "not_split")


def other_printing_counts(conflicts: list[dict]) -> dict[tuple, dict]:
    """count key (edition, group, population, scope, therapy, mode, 'qty') -> the conflicts.csv entry, for a count
    printed twice (detail page and summary table, or two summary tables) with different values. The graph keeps
    the detail-page value (D5); the entry holds the other printing's value, page and table."""
    out: dict[tuple, dict] = {}
    for c in conflicts:
        k = tuple(c["key"].split("|vs|")[0].split("|"))
        if len(k) == 7 and k[3] in ("us", "worldwide") and k[6] == "qty":
            out[k] = {**c, "other_value": int(str(c["other_value"]).replace(",", ""))}
    return out


def _us_total(A, ed, g, pop, other: dict | None = None) -> tuple[int | None, int | None]:
    """(all US malfunctions, with compromised therapy) for one observation, from the printed Total rows:
    generators/ICMs: with + without (or the single ICM table); leads: the not-split total. With ``other``
    (other_printing_counts), a Total printed differently elsewhere takes that other printing's value."""
    c = A.counts

    def val(therapy):
        k = (ed, g, pop, "us", therapy, "total", "qty")
        if k not in c:
            return None
        return other[k]["other_value"] if other and k in other else int(c[k].value)

    w, wo, ns = (val(t) for t in LABEL_TOTALS)
    if w is not None and wo is not None:
        return w + wo, w
    if ns is not None:
        return ns, None
    return None, None


def category_year(A, ed_info, last_of_year, pc_of) -> list[dict]:
    """FDA product code x edition year, from the last edition of each year. A model reaches a code only through
    its accepted GUDID links (every record of the model that carries the code). Observations of a group are
    counted once per code. Cumulative figures (registered implants, malfunctions since approval), not per-year
    increments."""
    rows = []
    obs_by_ed: dict[str, list] = defaultdict(list)
    for (ed, _g, _pop), o in A.observations.items():
        obs_by_ed[ed].append(o)
    for year, ed in sorted(last_of_year.items()):
        acc: dict[str, dict] = {}
        for o in obs_by_ed.get(ed, []):
            codes = sorted({pc for m in o.models for pc in pc_of.get(m, {})})
            for pc in codes:
                r = acc.setdefault(pc, {"product_code": pc, "year": year, "edition": ed, "_models": set(), "observations": 0,
                                        "registered_us_implants": 0, "estimated_active_us_implants": 0, "us_malfunctions": 0,
                                        "us_malfunctions_compromised_therapy": 0, "_reg_for_rate": 0, "_adv": set()})  # fmt: skip
                r["_models"].update(m for m in o.models if pc in pc_of.get(m, {}))
                r["observations"] += 1
                reg = o.attrs.get(("registered_us_implants",))
                act = o.attrs.get(("estimated_active_us_implants",))
                r["registered_us_implants"] += int(reg.value) if reg else 0
                r["estimated_active_us_implants"] += int(act.value) if act else 0
                tot, comp = _us_total(A, ed, o.group, o.population)
                if tot is not None and reg:
                    r["us_malfunctions"] += tot
                    r["_reg_for_rate"] += int(reg.value)
                r["us_malfunctions_compromised_therapy"] += comp or 0
                if o.population == "advisory":
                    r["_adv"].update(o.models)
        for pc in sorted(acc):
            r = acc[pc]
            r["models_reported"] = len(r.pop("_models"))
            r["models_with_advisory_population"] = len(r.pop("_adv"))
            den = r.pop("_reg_for_rate")
            r["us_malfunctions_per_1000_registered"] = (
                str((Decimal(r["us_malfunctions"]) * 1000 / den).quantize(Decimal("0.001"))) if den else ""
            )
            r["coverage"] = f"Abbott CRM PPR {ed} (cumulative since approval; Abbott models only)"
            rows.append(r)
    return rows


# ---------------------------------------------------------------------------------------------- ML features
# (column, role, type, unit, meaning). Roles: identifier (never a model input), feature (known at the edition, may be
# a model input), outcome_adjacent (known at the edition but shaped by its malfunctions: not a default input),
# outcome (what the report measures for the edition: never an input for predicting the same edition), label (a target
# derived from outcomes), quality (where the two printings of a count disagree: for excluding or checking rows,
# never an input).
_CUM = "cumulative since approval"
ML_DICT: list[tuple[str, str, str, str, str]] = [
    ("model", "identifier", "string", "", "Abbott model number (one row per model per edition)"),
    ("edition", "identifier", "string", "", "PPR edition key YYYY-N (N=1 first, 2 second edition of the year)"),
    ("group_id", "identifier", "string", "", "Models ever reported together in any edition ('+'-joined, connected over all editions): split train/test by this, never by row"),
    ("reporting_group", "identifier", "string", "", "Models reported together on one row in this edition ('+'-joined); count values are for the whole group"),
    ("source_pages", "identifier", "string", "", "PDF pages the row's facts come from"),
    ("previous_edition", "identifier", "string", "", "The model's previous edition in this table (blank for its first); the _delta columns are this edition minus that one"),
    ("edition_year", "feature", "int", "year", "Year of the edition"),
    ("edition_number", "feature", "int", "", "1 or 2"),
    ("is_last_edition_of_year", "feature", "bool", "", "True for the edition used in category_year.csv"),
    ("device_type", "feature", "string", "", "Device type slug from the report section of the model's detail page (vocab.SECTIONS)"),
    ("family", "feature", "string", "", "Product family as printed (detail page when there is one)"),
    ("us_approval_month", "feature", "string", "YYYY-MM", "US regulatory approval month as printed"),
    ("years_since_approval", "feature", "int", "years", "edition_year - approval year (computed here)"),
    ("group_size", "feature", "int", "models", "Number of models in reporting_group"),
    ("populations", "outcome_adjacent", "string", "", "Populations combined in this row: all, or advisory+non_advisory (the split says the model has an advisory population: see number_of_us_advisories)"),
    ("registered_us_implants", "feature", "int", "devices", f"Registered US implants, {_CUM} (sum over populations): the exposure"),
    ("registered_us_implants_delta", "feature", "int", "devices", "registered_us_implants minus the previous edition's (can be negative: the report revises registrations, check registered_non_decreasing)"),
    ("estimated_active_us_implants", "outcome_adjacent", "int", "devices", "Estimated active US implants (sum over populations): falls with removals, including explants after a malfunction"),
    ("active_share", "outcome_adjacent", "decimal", "fraction", "estimated_active / registered (computed here): partly reflects removals, including explants after a malfunction"),
    ("worldwide_sales", "feature", "int", "devices", "Worldwide sales as printed in the worldwide tables (first table; see conflicts.csv)"),
    ("number_of_us_advisories", "outcome_adjacent", "int", "advisories", "Number of US advisories printed on the detail page (max over populations): advisories usually follow malfunctions"),
    ("advisory_registered_us_implants", "outcome_adjacent", "int", "devices", "Registered US implants of the advisory population (blank if none): exists because of an advisory"),
    ("gudid_records", "feature", "int", "records", "Linked GUDID device records (FRINK)"),
    ("product_codes", "feature", "string", "", "FDA product codes of the linked records (space-separated; GUDID codes are noisy, see README)"),
    ("normal_battery_depletion", "outcome", "int", "devices", f"Devices reported for normal battery depletion, {_CUM}"),
    ("us_malfunctions_total", "outcome", "int", "events", f"US malfunctions, all categories (with + without compromised therapy, or lead total), {_CUM}; blank if not printed"),
    ("us_malfunctions_total_delta", "outcome", "int", "events", "us_malfunctions_total minus the previous edition's: malfunctions confirmed between the two editions (negative when the report re-classifies)"),
    ("us_malfunctions_with_compromised_therapy", "outcome", "int", "events", f"US malfunctions with compromised therapy (generators/ICMs only), {_CUM}"),
    ("us_malfunctions_with_compromised_therapy_delta", "outcome", "int", "events", "Interval count, as for us_malfunctions_total_delta"),
    ("us_malfunctions_per_1000_registered", "outcome", "decimal", "per 1000 registered", "us_malfunctions_total * 1000 / registered (computed here)"),
    *[(f"us_{h}", "outcome", "int", "events", f"US malfunctions in harmonised class '{h}' (sum of the report categories mapped to it), {_CUM}")
      for h in sorted(set(v[1] for v in vocab.FAILURE_MODES.values()) - {"aggregate"})],
    *[(f"us_{h}_delta", "outcome", "int", "events", f"Interval count of us_{h} (this edition minus the previous)")
      for h in sorted(set(v[1] for v in vocab.FAILURE_MODES.values()) - {"aggregate"})],
    ("lead_acute_total", "outcome", "int", "events", f"Lead acute observations (<=30 days), total, {_CUM}"),
    ("lead_acute_total_delta", "outcome", "int", "events", "Interval count of lead_acute_total"),
    ("lead_chronic_total", "outcome", "int", "events", f"Lead chronic complications (>30 days), total, {_CUM}"),
    ("lead_chronic_total_delta", "outcome", "int", "events", "Interval count of lead_chronic_total"),
    ("survival_basis", "outcome", "string", "", "Curve used for surv_y*: overall (leads, ICMs) or excluding normal battery depletion (generators)"),
    ("survival_source", "outcome", "string", "", "detail_page or summary_table: the one printing the surv_y* values come from (never a mix)"),
    ("survival_population", "outcome", "string", "", "Population whose curve is used (the larger one when split)"),
    *[(f"surv_y{n}", "outcome", "decimal", "percent", f"Survival probability at {n} years as printed (blank if that printing has no {n}-year estimate)") for n in range(1, 11)],
    ("max_months_reported", "outcome", "int", "months", "Longest interval with a printed survival estimate in that printing (detail pages go beyond 10 years)"),
    ("label_any_malfunction", "label", "int", "0/1", "1 if us_malfunctions_total > 0, 0 if = 0, blank if not printed"),
    ("label_malfunctions_per_1000_registered", "label", "decimal", "per 1000 registered", "= us_malfunctions_per_1000_registered (cumulative rate target)"),
    ("label_any_new_malfunction", "label", "int", "0/1", "1 if us_malfunctions_total_delta > 0, 0 if <= 0, blank without a previous edition"),
    ("label_new_malfunctions_next_edition", "label", "int", "events", "The NEXT edition's us_malfunctions_total minus this one (forecast target; blank for the model's last edition)"),
    ("printings_disagree_label_totals", "quality", "int", "cells", "US malfunction Total cells of this row (the counts us_malfunctions_total and the labels are computed from) printed with a different value on the detail page and in a summary table; the detail-page value is used (D5)"),
    ("us_malfunctions_total_other_printing", "quality", "int", "events", "us_malfunctions_total recomputed with the other printing's Total values (blank when the printings agree)"),
    ("printings_disagree_us_counts", "quality", "int", "cells", "All US malfunction count cells of this row (category rows included, so also the us_<class> outcomes) whose two printings differ"),
    ("label_check_printings", "quality", "int", "0/1", "1 if a label of this row is computed from a Total whose printings disagree: this edition (all labels), the previous one (label_any_new_malfunction) or the next one (label_new_malfunctions_next_edition); 0 when the disagreeing Total feeds no label (us_malfunctions_total blank). Exclude or check these rows"),
]  # fmt: skip
ML_COLUMNS = [c for c, *_ in ML_DICT]
ML_DELTA = ["registered_us_implants", "us_malfunctions_total", "us_malfunctions_with_compromised_therapy",
            *[f"us_{h}" for h in sorted(set(v[1] for v in vocab.FAILURE_MODES.values()) - {"aggregate"})],
            "lead_acute_total", "lead_chronic_total"]  # fmt: skip
ML_SPLIT_NOTE = """How to split without leakage
- One row is a model in one edition; the same model appears in up to 18 editions, and its cumulative counts carry
  over from one edition to the next. Never split at random over rows: the test set would contain later or earlier
  editions of training models.
- Split by group_id (all models ever reported together, in all their editions, go to the same side), or by time
  (train on editions up to year T, test on later editions; then also drop test models seen in training if the
  question is about new models).
- Outcome and label columns describe the same edition: never use them as inputs to predict that edition. For a
  forecast, use this edition's features (and, if wanted, its outcomes) to predict label_new_malfunctions_next_edition.
- outcome_adjacent columns (advisories, the advisory population, active implants and active_share) are known at
  the edition but are shaped by its malfunctions: advisories usually follow malfunctions, and active implants fall
  with removals. Leave them out of the default feature set: they leak the labels of the same edition.
- quality columns flag rows whose label Totals are printed with different values on the detail page and in a
  summary table (label_check_printings = 1): exclude them, or check that the result holds with
  us_malfunctions_total_other_printing. Never use them as inputs.
- Rows of one reporting group share the group's counts (group_size > 1): weight or de-duplicate them per
  reporting_group before summing.
- Cumulative counts are not independent across editions; the _delta columns are the interval counts.
"""


def _group_ids(rows: list[dict]) -> dict[str, str]:
    """model -> '+'-joined connected component of models ever reported together (any edition)."""
    parent: dict[str, str] = {}

    def find(x):
        parent.setdefault(x, x)
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    for r in rows:
        for ms in r["_groups"]:
            for m in ms:
                parent.setdefault(m, m)
                parent[find(m)] = find(ms[0])
    comp: dict[str, set] = defaultdict(set)
    for m in parent:
        comp[find(m)].add(m)
    return {m: "+".join(sorted(comp[find(m)])) for m in parent}


def ml_features(A, ed_info, last_of_year, model_type, pc_of) -> list[dict]:
    rows = _ml_base_rows(A, ed_info, last_of_year, model_type, pc_of, other_printing_counts(A.conflicts))
    gid = _group_ids(rows)
    by_model: dict[str, list[dict]] = defaultdict(list)
    for r in rows:
        r["group_id"] = gid[r["model"]]
        by_model[r["model"]].append(r)
    for rs in by_model.values():  # rows are in edition order per model
        for i, r in enumerate(rs):
            prev = rs[i - 1] if i else None
            nxt = rs[i + 1] if i + 1 < len(rs) else None
            r["previous_edition"] = prev["edition"] if prev else ""
            for c in ML_DELTA:
                r[f"{c}_delta"] = r[c] - prev[c] if prev and r[c] != "" and prev[c] != "" else ""
            t = r["us_malfunctions_total"]
            r["label_any_malfunction"] = "" if t == "" else int(t > 0)
            r["label_malfunctions_per_1000_registered"] = r["us_malfunctions_per_1000_registered"]
            d = r["us_malfunctions_total_delta"]
            r["label_any_new_malfunction"] = "" if d == "" else int(d > 0)
            r["label_new_malfunctions_next_edition"] = (
                nxt["us_malfunctions_total"] - t
                if nxt and t != "" and nxt["us_malfunctions_total"] != ""
                else ""
            )
            # a disagreeing Total matters only where us_malfunctions_total (and so a label) is computed
            r["label_check_printings"] = int(
                any(
                    x and x["printings_disagree_label_totals"] and x["us_malfunctions_total"] != ""
                    for x in (r, prev, nxt)
                )
            )
    for r in rows:
        r.pop("_groups")
    missing = [c for c in ML_COLUMNS if any(c not in r for r in rows)]
    if missing:
        raise ValueError(f"ml_features: columns without values: {missing}")
    return rows


def ml_dictionary_md() -> str:
    lines = [
        "# ml_features.csv: data dictionary",
        "",
        "One row per model per edition of the Abbott CRM Product Performance Report.",
        "Roles: **identifier** (never a model input), **feature** (known at the edition: the default inputs),",
        "**outcome_adjacent** (known at the edition but shaped by its malfunctions: not a default input), **outcome**",
        "(what the report measures for the edition), **label** (a target derived from outcomes), **quality** (the two",
        "printings of a label count disagree: exclude or check; never an input).",
        "",
        "## " + ML_SPLIT_NOTE.replace("\n- ", "\n\n- ", 1),
        "## Columns",
        "",
        "| column | role | type | unit | meaning |",
        "|---|---|---|---|---|",
    ]
    lines += [f"| {c} | {r} | {t} | {u} | {m} |" for c, r, t, u, m in ML_DICT]
    return "\n".join(lines) + "\n"


def _ml_base_rows(A, ed_info, last_of_year, model_type, pc_of, other: dict) -> list[dict]:
    by_me: dict[tuple[str, str], list] = defaultdict(list)
    for (ed, _g, _pop), o in A.observations.items():
        for m in o.models:
            by_me[(m, ed)].append(o)
    harm = {k: v[1] for k, v in vocab.FAILURE_MODES.items() if "." not in k}
    rows = []
    for (m, ed), obs in sorted(
        by_me.items(), key=lambda x: (x[0][0], tuple(int(v) for v in x[0][1].split("-")))
    ):
        e = ed_info[ed]
        obs = sorted(obs, key=lambda o: o.population)
        groups = sorted({o.group for o in obs})
        dt = model_type.get(m)

        def isum(attr, obs=obs):
            vals = [int(o.attrs[(attr,)].value) for o in obs if (attr,) in o.attrs]
            return sum(vals) if vals else ""

        reg = isum("registered_us_implants")
        act = isum("estimated_active_us_implants")
        fam = next((o.attrs[("family",)].value for o in obs if ("family",) in o.attrs), "")
        ap = next((o.attrs[k].value for o in obs for k in (("us_regulatory_approval",), ("us_regulatory_approval", m))
                   if k in o.attrs), "")  # fmt: skip
        adv = next((o for o in obs if o.population == "advisory"), None)
        nadv = [
            o.attrs[("number_of_us_advisories",)].value
            for o in obs
            if ("number_of_us_advisories",) in o.attrs
        ]
        tots = [_us_total(A, ed, o.group, o.population) for o in obs]
        tot = sum(t[0] for t in tots) if all(t[0] is not None for t in tots) else ""
        own = {(ed, o.group, o.population) for o in obs}
        dis = [k for k in other if k[:3] in own and k[3] == "us"]
        dis_tot = [k for k in dis if k[5] == "total" and k[4] in LABEL_TOTALS]
        alts = [_us_total(A, ed, o.group, o.population, other) for o in obs]
        alt = sum(t[0] for t in alts) if all(t[0] is not None for t in alts) else ""
        comp = sum(t[1] for t in tots) if all(t[1] is not None for t in tots) else ""
        appr_year = int(ap[:4]) if ap and str(ap)[:4].isdigit() else None
        r = {
            "model": m, "edition": ed, "_groups": [o.models for o in obs],
            "years_since_approval": e["year"] - appr_year if appr_year else "", "edition_year": e["year"], "edition_number": e["number"],
            "is_last_edition_of_year": last_of_year[e["year"]] == ed, "device_type": dt[0] if dt else "",
            "family": fam, "us_approval_month": ap, "reporting_group": "|".join(groups),
            "group_size": max(len(o.models) for o in obs), "populations": "+".join(o.population for o in obs),
            "registered_us_implants": reg, "estimated_active_us_implants": act,
            "active_share": str((Decimal(act) / Decimal(reg)).quantize(Decimal("0.0001"))) if reg and act != "" else "",
            "worldwide_sales": isum("worldwide_sales"), "normal_battery_depletion": isum("normal_battery_depletion"),
            "number_of_us_advisories": max(nadv) if nadv else "",
            "advisory_registered_us_implants": int(adv.attrs[("registered_us_implants",)].value) if adv and ("registered_us_implants",) in adv.attrs else "",
            "us_malfunctions_total": tot, "us_malfunctions_with_compromised_therapy": comp,
            "us_malfunctions_per_1000_registered": str((Decimal(tot) * 1000 / Decimal(reg)).quantize(Decimal("0.001"))) if tot != "" and reg else "",
            "printings_disagree_label_totals": len(dis_tot), "printings_disagree_us_counts": len(dis),
            "us_malfunctions_total_other_printing": alt if dis_tot else "",
        }  # fmt: skip
        hsum: Counter = Counter()
        seen_h = set()
        for o in obs:
            for therapy in ("with_compromised_therapy", "without_compromised_therapy", "not_split"):
                for mode, h in harm.items():
                    if h == "aggregate":
                        continue
                    f = A.counts.get((ed, o.group, o.population, "us", therapy, mode, "qty"))
                    if f is not None:
                        hsum[h] += int(f.value)
                        seen_h.add(h)
        for h in sorted(set(harm.values()) - {"aggregate"}):
            r[f"us_{h}"] = hsum[h] if h in seen_h else ""
        for ph in ("acute", "chronic"):
            vals = [A.clinical.get((ed, o.group, o.population, ph, "total", "qty")) for o in obs]
            r[f"lead_{ph}_total"] = (
                sum(int(v.value) for v in vals) if vals and all(v is not None for v in vals) else ""
            )
        kind = "lead" if dt and dt[0].startswith("lead") else "generator"
        basis = SURV_PREF[kind] if not (dt and dt[0] == "icm") else "overall"
        sp = max(
            obs,
            key=lambda o: int(o.attrs[("registered_us_implants",)].value)
            if ("registered_us_implants",) in o.attrs
            else -1,
        )

        def one_curve(b, sp=sp, ed=ed):
            """one printed curve, never a mix of the detail page and the summary table: the printing with more
            yearly points (a tie goes to the detail page)"""
            by_src: dict[str, dict] = defaultdict(dict)
            for (e2, g2, p2, b2, src, iv, met), f in A.survival.items():
                if (
                    e2 == ed
                    and g2 == sp.group
                    and p2 == sp.population
                    and b2 == b
                    and met == "survival_probability"
                ):
                    by_src[src][iv] = f
            if not by_src:
                return "", {}
            ranked = sorted(
                (sum(i.startswith("y") for i in ivs), name == "detail_page", name)
                for name, ivs in by_src.items()
            )
            return ranked[-1][2], by_src[ranked[-1][2]]

        src, curve = one_curve(basis)
        if not curve:
            for alt in (
                "overall",
                "including_normal_battery_depletion",
                "excluding_normal_battery_depletion",
            ):
                src, curve = one_curve(alt)
                if curve:
                    basis = alt
                    break
        r["survival_basis"] = basis if curve else ""
        r["survival_source"] = src if curve else ""
        r["survival_population"] = sp.population if curve else ""
        for n in range(1, 11):
            f = curve.get(f"y{n}")
            r[f"surv_y{n}"] = str(f.value) if f else ""
        r["max_months_reported"] = max((months_of(iv) for iv in curve), default="")
        pcs = pc_of.get(m, {})
        r["gudid_records"] = len({x["record_key"] for v in pcs.values() for x in v}) if pcs else 0
        r["product_codes"] = " ".join(sorted(pcs))
        r["source_pages"] = " ".join(str(p) for p in sorted({p for o in obs for p in o.pages}))
        rows.append(r)
    return rows


# ---------------------------------------------------------------------------------------------- CLI
def main() -> int:
    a = parse_args("crm_performance transform")
    m = Manifest(a.run_dir)
    try:
        workers = int(os.environ.get("CRM_EXTRACT_WORKERS", "3"))
        s = build(a.raw_dir, a.out_dir, a.run_id, workers)
    except Exception as e:  # noqa: BLE001
        m.step("transform", "failed", error=repr(e))
        m.save()
        log(f"FAILED: {e!r}")
        raise
    for f in sorted(a.out_dir.glob("crm_performance-*.nt")):
        m.add_output(f)
    for extra in (
        "category_year.csv",
        "ml_features.csv",
        "ml_features.dictionary.csv",
        "ml_features.dictionary.md",
        "links.csv",
        "unresolved_models.csv",
    ):
        m.add_output(a.out_dir / extra)
    m.set_count("triples", s["writer"]["triples"])
    m.set_count("observations", s["assembly"]["observations"])
    m.set_count("models", s["models"])
    m.set_count("links", s["links"])
    m.step("transform", "ok", editions=len(s["editions"]), agreement=s["agreement"]["agreement_rate"])
    m.save()
    log(f"done: {s['writer']['triples']} triples, {s['models']} models, {s['links']} links, "
        f"{len(s['product_codes'])} product codes")  # fmt: skip
    return EXIT_OK


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception:  # noqa: BLE001
        sys.exit(EXIT_FAILED)
