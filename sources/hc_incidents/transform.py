"""Health Canada MDI extract -> RDF (N-Triples) + product code x year table.

Outputs in --out-dir:
  hc_incidents-0000N.nt   the complete graph (incidents, devices, companies, IMDRF codes, preferred-name
                          codes, product-code link nodes, provenance)
  ontology.ttl, void.ttl  vocabulary and dataset description (licence / interpretation caveats)
  category_year.csv       FDA product code x receipt year (for the hub table, DECISIONS D18)
  incidents.csv           one row per incident: receipt date and the derived device-fault label (D25)
  device_fault_label_mapping.csv  the conclusion-code -> label mapping this build used (D25)
  pref_code_links.csv     matcher result for every Health Canada preferred-name code
  transform_stats.json    raw-side counts used by validate.py (reconciliation, ladder step 3)

Every modelling choice is justified in DECISIONS.md.
"""

from __future__ import annotations

import json
import shutil
import sys
from collections import Counter
from datetime import date, datetime, timezone
from decimal import Decimal
from pathlib import Path

import pandas as pd
from rdflib import Literal, URIRef
from rdflib.namespace import RDF, RDFS, SKOS

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common_args import EXIT_OK, parse_args  # noqa: E402

from common.iri import CORE, HC_INCIDENTS, LINK_SCORE  # noqa: E402
from common.manifest import Manifest, read_json, write_json_atomic  # noqa: E402
from common.provenance import provenance_triples  # noqa: E402
from common.rdfio import GuardError, NTriplesWriter, gyear  # noqa: E402
from common.void import dataset_iri, void_ttl  # noqa: E402
from sources.hc_incidents import fault, iri, matching  # noqa: E402
from sources.hc_incidents.extract import (  # noqa: E402
    CODE_TYPES,
    INCIDENT_TYPES,
    NON_INFORMATIVE_IMDRF,
    ROLES,
    SEVERITIES,
    imdrf_level1,
    imdrf_parent,
    parse_code_table,
    read_all,
    resolve_retired,
    split_roles,
)

HERE = Path(__file__).resolve().parent
SOURCE_URL = "https://hpr-rps.hres.ca/files/extract.zip"
# The top dataset in void.ttl, in the family form (common/void.py): <ns>id/dataset/hc_device_incidents_kg.
# The build node points at it with core:sourceDataset, so void.ttl and the data name the same dataset.
VOID_DATASET = dataset_iri(HC_INCIDENTS)
VOID_TITLE = "Health Canada medical device incidents knowledge graph (local test build)"
# Not CC0 (DECISIONS D20, docs/CONFORMANCE.md B3): a licence document of our own that states the publisher's
# terms; kgctl L2-METADATA reports it, which is the honest outcome until the PI decides.
LICENCE = "https://bmedesign.org/hc-device-incidents-kg/id/licence/health-canada-mdi-terms-of-use"
LETTER_TYPE = {
    "A": "Medical Device Problem",
    "B": "Manufacturer Investigation Method",
    "C": "Manufacturer Investigation Findings",
    "D": "Manufacturer Investigation Conclusion",
    "E": "Health Effect",
    "F": "Health Effect",
}
FIRST_YEAR = 1998
REGIME_BREAK = "2025-05-01"  # EDA §3: monthly receipts fall ~3x from May 2025
t = iri.t


MIN_PLAUSIBLE_YEAR = 1900  # D3: years 0005, 0202, 0222 in the extract are data-entry errors


def _date(s: str) -> date | None:
    """A valid calendar date with a plausible year, else None (dropped and counted, D3)."""
    s = (s or "").strip()
    if not s:
        return None
    try:
        d = date.fromisoformat(s)
    except ValueError:
        return None
    return d if d.year >= MIN_PLAUSIBLE_YEAR else None


def extract_date(inc: pd.DataFrame) -> date:
    """The extract's own date for D3: its last valid receipt date. An awareness or incident date after it
    cannot have been known when the extract was made, so it is dropped and counted like other impossible
    dates (the 2026-07-31 extract has 22 such values, 2026-09-04 .. 2030-11-20)."""
    return max(d for d in (_date(x) for x in inc["RECEIPT_DT"]) if d is not None)


def _dec(x: float) -> Decimal:
    return Decimal(str(round(float(x), 3)))


def _most_frequent(df: pd.DataFrame, key: str, val: str) -> dict[str, str]:
    v = df[[key, val]].copy()
    v[val] = v[val].str.strip()
    v = v[v[val] != ""]
    top = (
        v.groupby([key, val])
        .size()
        .reset_index(name="n")
        .sort_values([key, "n", val], ascending=[True, False, True])
    )
    return dict(top.drop_duplicates(key)[[key, val]].itertuples(index=False, name=None))


def build(
    extract_dir: Path,
    fda_tsv: Path,
    out_dir: Path,
    run_id: str,
    retrieved_at: str,
    source_info: dict | None = None,
    fault_mapping: Path = fault.MAPPING,
) -> dict:
    out_dir = Path(out_dir)
    fmap = fault.load_mapping(Path(fault_mapping))
    # core:retrievedAt is the UTC day as xsd:date (docs/CONFORMANCE.md A1); the exact time stays in the manifest
    retrieved_day = retrieved_date(retrieved_at)
    out_dir.mkdir(parents=True, exist_ok=True)
    D = read_all(Path(extract_dir))
    inc, dev, comp = D["INCIDENT"], D["INCIDENT_DEVICE"], D["INCIDENT_COMPANY"]
    asg, pref = D["INCIDENT_PATIENT_DEVICE_CODE"], D["PREF_NAME_CODE_TABLE"]
    codes = parse_code_table(D["PATIENT_DEVICE_CODE_TABLE"])
    res = resolve_retired(codes)
    final, resolved = res["final_all"], res["resolved_all"]
    fda = matching.load_fda_codes(Path(fda_tsv))
    match = matching.classify_all(pref, fda)
    stats: Counter = Counter()
    ds = iri.dataset(run_id)

    with NTriplesWriter(out_dir, "hc_incidents") as w:

        def prov(s: URIRef, rec: str) -> None:
            w.add_all(provenance_triples(s, ds, retrieved_day, rec))

        # ---- dataset node ----------------------------------------------------------------
        w.add(ds, RDF.type, URIRef("http://rdfs.org/ns/void#Dataset"))
        w.add(ds, RDFS.label, f"Health Canada Medical Device Incident extract, build {run_id}")
        w.add(ds, URIRef("http://purl.org/dc/terms/source"), URIRef(SOURCE_URL))
        # provenance block like every record (docs/CONFORMANCE.md A3): the build node comes from the
        # extract download described in void.ttl
        w.add_all(provenance_triples(ds, VOID_DATASET, retrieved_day, run_id, SOURCE_URL))
        if source_info and source_info.get("extract_folder_date"):
            w.add(ds, t("extractFolderDate"), date.fromisoformat(source_info["extract_folder_date"]))
        if source_info and source_info.get("sha256"):
            w.add(ds, t("sourceSha256"), source_info["sha256"])

        # ---- IMDRF / Health Canada codes -------------------------------------------------
        code_iri = {cid: iri.code(cid) for cid in codes["id"]}
        active_by_imdrf: dict[str, URIRef] = {}
        for r in codes[codes["imdrf"].notna()].sort_values("retired").itertuples(index=False):
            active_by_imdrf.setdefault(r.imdrf, code_iri[r.id])
        stubs: dict[str, URIRef] = {}

        def node_for(imdrf: str) -> URIRef:
            if imdrf in active_by_imdrf:
                return active_by_imdrf[imdrf]
            if imdrf not in stubs:
                stubs[imdrf] = iri.imdrf_stub(imdrf)
            return stubs[imdrf]

        scheme = iri.scheme()
        w.add(scheme, RDF.type, SKOS.ConceptScheme)
        w.add(scheme, RDFS.label, "Health Canada patient/device codes (IMDRF terms + retired legacy terms)")
        w.add_all(provenance_triples(scheme, ds, retrieved_day, "PATIENT_DEVICE_CODE_TABLE", SOURCE_URL))

        def code_common(s: URIRef, imdrf: str | None, ctype: str) -> None:
            w.add(s, RDF.type, t("ImdrfCode"))
            w.add(s, RDF.type, SKOS.Concept)
            w.add(s, SKOS.inScheme, scheme)
            w.add(s, t("codeType"), t(CODE_TYPES.get(ctype, CODE_TYPES[""])[1]))
            if imdrf:
                lvl = (len(imdrf) - 1) // 2
                w.add(s, SKOS.notation, imdrf)
                w.add(s, t("level"), lvl)
                w.add(s, t("level1"), node_for(imdrf_level1(imdrf)))
                par = imdrf_parent(imdrf)
                if par:
                    w.add(s, SKOS.broader, node_for(par))

        for r in codes.itertuples(index=False):
            s = code_iri[r.id]
            code_common(s, r.imdrf, r.type)
            w.add(s, RDFS.label, r.desc_e)
            if r.desc_f:
                w.add(s, SKOS.altLabel, Literal(r.desc_f, lang="fr"))
            w.add(s, t("term"), r.term)
            w.add(s, t("retired"), bool(r.retired))
            w.add(s, t("placeholder"), bool(r.placeholder))
            w.add(s, t("termInSource"), True)
            if r.retired:
                fin = final.get(r.id)
                for f in fin or ():  # usually one; "use N and M" gives two (D13)
                    w.add(s, t("replacedBy"), code_iri[f])
                # resolvedTo only to a replacement of the same code type: a retired conclusion must not
                # resolve to a finding, nor a health effect to a device problem (D13)
                for f in resolved.get(r.id, ()):
                    w.add(s, t("resolvedTo"), code_iri[f])
                if resolved.get(r.id):
                    stats["codes_retired_resolved"] += 1
                else:
                    stats["codes_retired_unresolved"] += 1
                if fin and len(resolved.get(r.id, ())) < len(fin):
                    stats["codes_retired_replacement_of_other_code_type"] += 1
            else:
                w.add(s, t("resolvedTo"), s)
            prov(s, r.id)
            stats["codes"] += 1
        # stubs (may create further stubs for their own parents)
        done: set[str] = set()
        while set(stubs) - done:
            for imdrf in sorted(set(stubs) - done):
                s = stubs[imdrf]
                code_common(s, imdrf, LETTER_TYPE.get(imdrf[0], ""))
                w.add(s, RDFS.label, f"IMDRF {imdrf} (term not in Health Canada table)")
                w.add(s, t("termInSource"), False)
                w.add(s, t("retired"), False)
                w.add(s, t("placeholder"), False)
                w.add(s, t("resolvedTo"), s)
                prov(s, imdrf)
                done.add(imdrf)
        stats["imdrf_stub_codes"] = len(stubs)

        # ---- preferred-name codes and product-code link nodes ----------------------------
        pref_iri = {c: iri.pref_code(c) for c in pref["PREF_NAME_CODE"].str.strip()}
        fr = dict(zip(pref["PREF_NAME_CODE"].str.strip(), pref["PREF_DESC_F"].str.strip(), strict=True))
        accepted_fda: dict[str, str] = {}
        for r in match.itertuples(index=False):
            s = pref_iri[r.pref_code]
            w.add(s, RDF.type, t("PreferredNameCode"))
            w.add(s, RDFS.label, r.hc_desc)
            if fr.get(r.pref_code):
                w.add(s, SKOS.altLabel, Literal(fr[r.pref_code], lang="fr"))
            w.add(s, SKOS.notation, r.pref_code)
            w.add(s, t("panelNumber"), r.panel_prefix)
            w.add(s, t("matchClass"), r.match_class)
            prov(s, r.pref_code)
            stats["pref_codes"] += 1
            if not isinstance(r.fda_code, str):
                continue
            ln = iri.product_code_link(s, r.fda_code)
            accepted = bool(r.linked)
            w.add(ln, RDF.type, t("ProductCodeLink"))
            w.add(
                ln,
                RDFS.label,
                f"{r.pref_code} -> FDA {r.fda_code} ({'accepted' if accepted else 'rejected'})",
            )
            w.add(ln, t("fromPrefCode"), s)
            w.add(ln, t("toProductCode"), iri.ref_product_code(r.fda_code))
            w.add(ln, t("method"), iri.METHOD)
            w.add(ln, t(LINK_SCORE), _dec(r.confidence))  # 0-1 score; not core:confidence (common/README.md)
            w.add(ln, t("nameSimilarity"), _dec(r.name_sim))
            w.add(ln, t("evidence"), r.evidence)
            w.add(ln, t("matchClass"), r.match_class)
            w.add(ln, t("matchRule"), r.rule)
            if isinstance(r.specialty_agree, bool):
                w.add(ln, t("panelAgreement"), r.specialty_agree)
            w.add(ln, t("linkStatus"), t("LinkAccepted" if accepted else "LinkRejected"))
            prov(ln, f"{r.pref_code}->{r.fda_code}")
            stats["links_accepted" if accepted else "links_rejected"] += 1
            if accepted:
                accepted_fda[r.pref_code] = r.fda_code

        # ---- companies --------------------------------------------------------------------
        cname = _most_frequent(comp, "COMPANY_ID", "COMPANY_NAME")
        company_iri = {}
        for cid in sorted(comp["COMPANY_ID"].str.strip().unique()):
            s = company_iri[cid] = iri.company(cid)
            w.add(s, RDF.type, t("Company"))
            w.add(s, RDF.type, CORE.Organization)
            w.add(s, RDFS.label, cname.get(cid) or f"(name not given) Health Canada company {cid}")
            prov(s, cid)
            stats["companies"] += 1

        # ---- devices ---------------------------------------------------------------------
        dname = _most_frequent(dev, "DEVICE_ID", "TRADE_NAME")
        device_iri = {}
        for did in sorted(dev["DEVICE_ID"].str.strip().unique()):
            s = device_iri[did] = iri.device(did)
            w.add(s, RDF.type, t("Device"))
            w.add(s, RDFS.label, dname.get(did) or f"Health Canada device {did}")
            prov(s, did)
            stats["devices"] += 1

        # ---- incidents -------------------------------------------------------------------
        inc_iri = {i: iri.incident(i) for i in inc["INCIDENT_ID"].str.strip()}
        latest = extract_date(inc)
        for r in inc.itertuples(index=False):
            iid = r.INCIDENT_ID.strip()
            s = inc_iri[iid]
            sev = r.HAZARD_SEVERITY_CODE_E.strip()
            typ = r.INCIDENT_TYPE_E.strip()
            rd = _date(r.RECEIPT_DT)
            w.add(s, RDF.type, t("Incident"))
            w.add(
                s,
                RDFS.label,
                f"Health Canada device incident {iid} (received {r.RECEIPT_DT.strip()}, {sev.lower() or 'severity not recorded'})",
            )
            w.add(s, t("incidentType"), t(INCIDENT_TYPES[typ]))
            w.add(
                s, t("mandatory"), "Mandatory" in typ or typ.startswith("Batch") or typ.startswith("Summary")
            )
            w.add(s, t("voluntary"), "Voluntary" in typ)
            w.add(s, t("recallLinked"), "recall" in typ)
            w.add(s, t("batchForeign"), typ.startswith("Batch"))
            w.add(s, t("summaryReport"), typ.startswith("Summary"))
            if rd is None:
                stats["receipt_date_invalid"] += 1
            else:
                w.add(s, t("receiptDate"), rd)
                w.add(s, t("receiptYear"), gyear(rd.year))
            for col, prop in (("INC_AWARE_DT", "awarenessDate"), ("INCIDENT_DT", "incidentDate")):
                raw = getattr(r, col).strip()
                d = _date(raw)
                if raw and d is None:
                    stats[f"{col}_invalid_dropped"] += 1
                elif d is not None and d > latest:
                    stats[f"{col}_after_extract_dropped"] += 1
                    d = None
                w.add(s, t(prop), d)
            if sev:
                w.add(s, t("hazardSeverity"), t(SEVERITIES[sev]))
            else:
                stats["severity_blank"] += 1
            region = r.SOURCE_OF_RECALL_E.strip()
            w.add(s, t("regionOfOccurrence"), region or None)
            mr = r.MANDATORY_RPT.strip()
            w.add(s, t("mandatoryReportDays"), int(mr) if mr else None)
            prov(s, iid)
            stats["incidents"] += 1

        # ---- code assignments: direct typed properties (D14) -----------------------------
        ctype = dict(zip(codes["id"], codes["type"], strict=True))
        prop_for = {k: t(v[0]) for k, v in CODE_TYPES.items()}
        for iid, cid in zip(asg["INCIDENT_ID"].str.strip(), asg["PATIENT_DEV_CD"].str.strip(), strict=True):
            ty = ctype[cid]
            w.add(inc_iri[iid], prop_for[ty], code_iri[cid])
            stats[f"assign::{CODE_TYPES[ty][0]}"] += 1

        # ---- derived device-fault label from the investigation conclusions (D25) ----------
        labels = fault.label_incidents(inc["INCIDENT_ID"], asg, codes, fmap)
        for r in labels.itertuples(index=False):
            s = inc_iri[r.incident_id]
            w.add(s, t("deviceFaultLabel"), t(fault.CONCEPT[r.label]))
            for reason in r.reason.split(";"):
                w.add(s, t("deviceFaultReason"), reason)
            for cid in r.basis:
                w.add(s, t("deviceFaultBasis"), code_iri[cid])
            stats[f"fault::{r.label}"] += 1
            stats["fault_basis_links"] += len(r.basis)

        # ---- incident devices (D8, D9) ---------------------------------------------------
        # Repeated (incident, device) rows (59 pairs in the 2026-07-31 extract) differ only in TRADE_NAME:
        # one IncidentDevice node keeps every distinct trade name (D8). Any other difference is an error.
        names: dict[tuple[str, str], list[str]] = {}
        rest: dict[tuple[str, str], tuple] = {}
        for r in dev.itertuples(index=False):
            k = (r.INCIDENT_ID.strip(), r.DEVICE_ID.strip())
            other = (r.PREF_NAME_CODE.strip(), r.RISK_CLASSIFICATION.strip(), r.USAGE_CODE_TERM_E.strip())
            tn = r.TRADE_NAME.strip()
            if k in rest:
                stats["incident_device_duplicate_rows"] += 1
                if rest[k] != other:
                    raise GuardError(f"repeated incident-device row {k} differs outside TRADE_NAME: {other}")
                if tn and tn not in names[k]:
                    names[k].append(tn)
                    stats["incident_device_extra_trade_names"] += 1
                continue
            rest[k] = other
            names[k] = [tn] if tn else []
        seen: set[tuple[str, str]] = set()
        for r in dev.itertuples(index=False):
            iid, did = r.INCIDENT_ID.strip(), r.DEVICE_ID.strip()
            if (iid, did) in seen:
                continue
            seen.add((iid, did))
            s = iri.incident_device(iid, did)
            tns = names[(iid, did)]
            pc = r.PREF_NAME_CODE.strip()
            w.add(s, RDF.type, t("IncidentDevice"))
            w.add(s, RDFS.label, f"{tns[0] if tns else 'device ' + did} in incident {iid}")
            w.add(s, t("incident"), inc_iri[iid])
            w.add(s, t("device"), device_iri[did])
            for tn in tns:
                w.add(s, t("tradeName"), tn)
            w.add(s, t("prefNameCode"), pref_iri[pc])
            rc = r.RISK_CLASSIFICATION.strip()
            if rc:
                w.add(s, t("riskClassRecorded"), int(rc))
                if rc in {"1", "2", "3", "4"}:
                    w.add(s, t("riskClass"), int(rc))
            w.add(s, t("usageSpecialty"), r.USAGE_CODE_TERM_E.strip() or None)
            prov(s, f"{iid}|{did}")
            stats["incident_devices"] += 1

        # ---- incident-company roles (D10) ------------------------------------------------
        cc = comp.assign(
            INCIDENT_ID=comp["INCIDENT_ID"].str.strip(),
            COMPANY_ID=comp["COMPANY_ID"].str.strip(),
            sub=comp["SUBMITTER_FLAG_E"].str.strip() == "Yes",
        )
        grouped = cc.groupby(["INCIDENT_ID", "COMPANY_ID"], sort=False).agg(
            roles=("ROLE_E", lambda x: sorted({p for v in x for p in split_roles(v)})), sub=("sub", "any")
        )
        for (iid, cid), g in grouped.iterrows():
            s = iri.company_role(iid, cid)
            w.add(s, RDF.type, t("IncidentCompanyRole"))
            w.add(
                s,
                RDFS.label,
                f"{cname.get(cid) or 'company ' + cid} — {', '.join(g.roles).lower()} — incident {iid}",
            )
            w.add(s, t("incident"), inc_iri[iid])
            w.add(s, t("company"), company_iri[cid])
            for role in g.roles:
                w.add(s, t("role"), t(ROLES[role]))
            w.add(s, t("submitter"), bool(g["sub"]))
            if "MANUFACTURER" in g.roles:
                w.add(inc_iri[iid], t("manufacturer"), company_iri[cid])
            prov(s, f"{iid}|{cid}")
            stats["incident_company_roles"] += 1

    shutil.copyfile(HERE / "ontology.ttl", out_dir / "ontology.ttl")
    # void.ttl in the family form (common/void.py); this folder's void.ttl (source, citation, caveats, licence
    # document) is merged in. issued = the publisher's extract folder date, else the day we retrieved it.
    folder_date = (source_info or {}).get("extract_folder_date")
    (out_dir / "void.ttl").write_text(
        void_ttl(
            HC_INCIDENTS,
            VOID_TITLE,
            date.fromisoformat(folder_date) if folder_date else retrieved_day,
            license=LICENCE,
            triples=w.triples,
            iri=str(VOID_DATASET),
            extra=(HERE / "void.ttl").read_text(encoding="utf-8"),
        ),
        encoding="utf-8",
    )
    match.to_csv(out_dir / "pref_code_links.csv", index=False)
    shutil.copyfile(fault_mapping, out_dir / "device_fault_label_mapping.csv")
    incidents_table(inc, labels, codes).to_csv(out_dir / "incidents.csv", index=False)
    cy = category_year(inc, dev, asg, codes, resolved, accepted_fda, labels)
    cy.to_csv(out_dir / "category_year.csv", index=False)

    raw = raw_counts(inc, dev, comp, asg, codes, match)
    summary = {"stats": dict(stats), "raw": raw, "writer": w.summary(), "category_year_rows": len(cy)}
    write_json_atomic(out_dir / "transform_stats.json", summary)
    return summary


def raw_counts(inc, dev, comp, asg, codes, match) -> dict:
    """Raw-side numbers for reconciliation (validate.py compares them with SPARQL on the graph)."""
    sev = inc["HAZARD_SEVERITY_CODE_E"].str.strip()
    ctype = dict(zip(codes["id"], codes["type"], strict=True))
    by_type = Counter(CODE_TYPES[ctype[c.strip()]][0] for c in asg["PATIENT_DEV_CD"])
    year = inc["RECEIPT_DT"].str[:4]
    return {
        "incidents": int(len(inc)),
        "incident_device_pairs": int(dev[["INCIDENT_ID", "DEVICE_ID"]].drop_duplicates().shape[0]),
        "devices": int(dev["DEVICE_ID"].nunique()),
        "companies": int(comp["COMPANY_ID"].nunique()),
        "incident_company_pairs": int(comp[["INCIDENT_ID", "COMPANY_ID"]].drop_duplicates().shape[0]),
        "codes": int(len(codes)),
        "pref_codes": int(len(match)),
        "deaths": int((sev == "DEATH").sum()),
        "injuries": int((sev == "INJURY").sum()),
        "assignments_total": int(len(asg)),
        **{f"assign::{k}": int(v) for k, v in by_type.items()},
        "links_accepted": int(match["linked"].sum()),
        "links_rejected": int((match["fda_code"].notna() & ~match["linked"]).sum()),
        "deaths_by_year": {y: int(n) for y, n in year[sev == "DEATH"].value_counts().sort_index().items()},
        "injuries_by_year": {y: int(n) for y, n in year[sev == "INJURY"].value_counts().sort_index().items()},
        "incidents_by_year": {y: int(n) for y, n in year.value_counts().sort_index().items()},
    }


def retrieved_date(retrieved_at: str) -> date:
    """UTC calendar day of an ISO timestamp ('2026-12-08T21:24:45Z' -> 2026-12-08); a bare date passes through."""
    if "T" not in retrieved_at:
        return date.fromisoformat(retrieved_at)
    return datetime.fromisoformat(retrieved_at.replace("Z", "+00:00")).astimezone(timezone.utc).date()


def incidents_table(inc: pd.DataFrame, labels: pd.DataFrame, codes: pd.DataFrame) -> pd.DataFrame:
    """The incident export: one row per incident, in extract order, with the device-fault label (D25)."""
    imdrf = dict(zip(codes["id"], codes["imdrf"], strict=True))
    lab = labels.set_index("incident_id")
    ids = inc["INCIDENT_ID"].str.strip()
    basis = lab.loc[ids, "basis"].tolist()
    return pd.DataFrame(
        {
            "incident_id": ids.tolist(),
            "receipt_date": inc["RECEIPT_DT"].str.strip().tolist(),
            "device_fault_label": lab.loc[ids, "label"].tolist(),
            "device_fault_reason": lab.loc[ids, "reason"].tolist(),
            "device_fault_basis": [";".join(b) for b in basis],
            "device_fault_basis_imdrf": [";".join(imdrf.get(c) or c for c in b) for b in basis],
        }
    )


def category_year(inc, dev, asg, codes, resolved, accepted_fda: dict[str, str], labels=None) -> pd.DataFrame:
    """FDA product code x receipt year (D18). Zero = observed none; unlinked codes are absent."""
    d = dev.assign(pref=dev["PREF_NAME_CODE"].str.strip(), INCIDENT_ID=dev["INCIDENT_ID"].str.strip())
    d["product_code"] = d["pref"].map(accepted_fda)
    pairs = d.dropna(subset=["product_code"])[["INCIDENT_ID", "product_code"]].drop_duplicates()
    i = inc.assign(INCIDENT_ID=inc["INCIDENT_ID"].str.strip())
    i["year"] = i["RECEIPT_DT"].str[:4].astype(int)
    i["sev"] = i["HAZARD_SEVERITY_CODE_E"].str.strip()
    i["recall"] = i["INCIDENT_TYPE_E"].str.contains("recall")
    p = pairs.merge(i[["INCIDENT_ID", "year", "sev", "recall"]], on="INCIDENT_ID")
    base = p.groupby(["product_code", "year"]).agg(
        incidents=("INCIDENT_ID", "nunique"),
        deaths=("sev", lambda s: int((s == "DEATH").sum())),
        injuries=("sev", lambda s: int((s == "INJURY").sum())),
        potential_death_injury=("sev", lambda s: int((s == "POTENTIAL FOR DEATH/INJURY").sum())),
        recall_linked=("recall", "sum"),
    )
    # resolved IMDRF codes per incident
    rid = {
        cid: (resolved.get(cid, ()) if ret else (cid,))
        for cid, ret in zip(codes["id"], codes["retired"], strict=True)
    }
    imdrf = dict(zip(codes["id"], codes["imdrf"], strict=True))
    term = dict(zip(codes["imdrf"], codes["term"], strict=True))
    a = asg.assign(INCIDENT_ID=asg["INCIDENT_ID"].str.strip(), cid=asg["PATIENT_DEV_CD"].str.strip())
    a["rcid"] = a["cid"].map(lambda c: list(rid.get(c, ())))
    a = a.explode("rcid")
    a["rimdrf"] = a["rcid"].map(imdrf)
    a = a.dropna(subset=["rimdrf"])
    a = a[~a["rimdrf"].isin(NON_INFORMATIVE_IMDRF)]
    a["l1"] = a["rimdrf"].str[:3]
    a = (
        a[["INCIDENT_ID", "l1"]]
        .drop_duplicates()
        .merge(p[["INCIDENT_ID", "product_code", "year"]], on="INCIDENT_ID")
    )
    prob = a[a["l1"].str.startswith("A")]
    concl = a[a["l1"].str.startswith("D")]
    pc = prob.groupby(["product_code", "year", "l1"]).size().reset_index(name="n")
    pc = pc.sort_values(["product_code", "year", "n", "l1"], ascending=[True, True, False, True])
    tops = {}
    for (code, yr), g in pc.groupby(["product_code", "year"], sort=False):
        tops[(code, yr)] = [f"{r.l1} {term.get(r.l1, '?')} ({r.n})" for r in g.head(3).itertuples()]
    coded = prob.groupby(["product_code", "year"])["INCIDENT_ID"].nunique()
    investigated = concl.groupby(["product_code", "year"])["INCIDENT_ID"].nunique()
    mech = {
        "D01": "design",
        "D02": "component",
        "D03": "manufacturing",
        "D11": "user",
        "D12": "known_inherent_risk",
    }
    mc = (
        concl[concl["l1"].isin(mech)]
        .groupby(["product_code", "year", "l1"])["INCIDENT_ID"]
        .nunique()
        .unstack(fill_value=0)
    )

    last_year = int(i["year"].max())
    codes_seen = sorted(base.index.get_level_values(0).unique())
    grid = pd.MultiIndex.from_product(
        [codes_seen, range(FIRST_YEAR, last_year + 1)], names=["product_code", "year"]
    )
    out = base.reindex(grid, fill_value=0).reset_index()
    out["incidents_with_device_problem_code"] = [
        int(coded.get(k, 0)) for k in zip(out.product_code, out.year, strict=True)
    ]
    out["incidents_with_investigation_conclusion"] = [
        int(investigated.get(k, 0)) for k in zip(out.product_code, out.year, strict=True)
    ]
    for code_, name in mech.items():
        col = mc[code_] if code_ in mc.columns else pd.Series(dtype=int)
        out[f"conclusion_{name}"] = [int(col.get(k, 0)) for k in zip(out.product_code, out.year, strict=True)]
    if labels is not None:  # incidents per device-fault label (D25); they add up to `incidents`
        fl = p[["INCIDENT_ID", "product_code", "year"]].merge(
            labels[["incident_id", "label"]], left_on="INCIDENT_ID", right_on="incident_id"
        )
        fc = fl.groupby(["product_code", "year", "label"])["INCIDENT_ID"].nunique().unstack(fill_value=0)
        for lab in fault.PRECEDENCE:
            col = fc[lab] if lab in fc.columns else pd.Series(dtype=int)
            out[f"fault_{lab}"] = [int(col.get(k, 0)) for k in zip(out.product_code, out.year, strict=True)]
    for n in (1, 2, 3):
        out[f"top_problem_l1_{n}"] = [
            (tops.get(k, [])[n - 1] if len(tops.get(k, [])) >= n else "")
            for k in zip(out.product_code, out.year, strict=True)
        ]
    max_date = i["RECEIPT_DT"].max()
    out["partial_year"] = out["year"] == last_year
    out["regime_break"] = out["year"] >= int(REGIME_BREAK[:4])
    out["coverage"] = f"Health Canada MDI extract, receipts {i['RECEIPT_DT'].min()}..{max_date}"
    for c in ("incidents", "deaths", "injuries", "potential_death_injury", "recall_linked"):
        out[c] = out[c].astype(int)
    return out


def main() -> int:
    a = parse_args(__doc__)
    m = Manifest(a.run_dir)
    info = read_json(a.raw_dir / "fetch_info.json") or {}
    retrieved = info.get("retrieved_at") or m.data.get("started_at")
    summary = build(
        a.raw_dir / "extract", a.raw_dir / "frink" / "product_codes.tsv", a.out_dir, a.run_id, retrieved, info
    )
    for k, v in summary["stats"].items():
        m.set_count(k, v)
    m.set_count("triples", summary["writer"]["triples"])
    for f in summary["writer"]["files"]:
        m.add_output(f["path"], triples=f["triples"])
    for extra in (
        "category_year.csv",
        "pref_code_links.csv",
        "incidents.csv",
        "device_fault_label_mapping.csv",
    ):
        m.add_output(a.out_dir / extra)
    m.save()
    print(json.dumps(summary["stats"], indent=1))
    return EXIT_OK


if __name__ == "__main__":
    sys.exit(main())
