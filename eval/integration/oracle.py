"""Independent answers ("oracle") built from the raw indexes (``rawindex``) plus direct lookups in FRINK and
clinical-trials-kg. No SPARQL over our graphs, except to read two pieces of LINK DATA that a recount must
take as given (documented in ``rawindex``): device_cyber's CSAF product-id -> canonical product mapping and
its product -> product-code candidates (from the review files).

Every derived table is computed lazily and cached on the instance.
"""

from __future__ import annotations

import json
import re
from collections import defaultdict
from decimal import Decimal
from functools import cached_property
from pathlib import Path

import pandas as pd

from eval.integration.decisions import CYBER_MIN_CONFIDENCE, FAULT_LABELS, cyber_link_counts
from eval.integration.rawindex import to_decimal

FIRST_HC_YEAR = 1998
CYBER_FIRST_YEAR = 2016
CYBER_MIN_CONF = CYBER_MIN_CONFIDENCE  # device_cyber transform.CATEGORY_YEAR_MIN_CONFIDENCE (decisions.py)
EX = "https://bmedesign.org/medical-device-kg/ns/"
PC = "https://bmedesign.org/medical-device-kg/id/product-code/"
MDKG_UDI = "https://bmedesign.org/medical-device-kg/id/udi/"


def looks_like_npi(v: str) -> bool:
    """10 digits starting 1/2 with a valid NPI Luhn check digit (prefix 80840)."""
    v = (v or "").strip()
    if not re.fullmatch(r"[12]\d{9}", v):
        return False
    total = 0
    for i, d in enumerate(reversed([int(c) for c in "80840" + v[:9]])):
        if i % 2 == 0:
            d = d * 2 - 9 if d * 2 > 9 else d * 2
        total += d
    return (10 - total % 10) % 10 == int(v[9])


def code_of(iri: str) -> str:
    return iri.rstrip("/").rsplit("/", 1)[-1].upper()


def dec_str(d: Decimal) -> str:
    """Canonical decimal string (no exponent, trailing zeros removed)."""
    s = format(d.normalize(), "f")
    return s if "." not in s else s.rstrip("0").rstrip(".") or "0"


# LINK DATA read from the graph (see module docstring): CSAF product id -> canonical product, product record
# ids, product -> GUDID device links.
CYBER_LINK_QUERIES = {
    "affected": """PREFIX cyber: <https://bmedesign.org/device-cyber-kg/ns/>
SELECT DISTINCT ?adv ?pid ?prod WHERE { ?ap cyber:ofProduct ?prod ; cyber:inAdvisory ?a ; cyber:csafProductId ?pid .
  ?a cyber:advisoryId ?adv }""",
    "products": """PREFIX cyber: <https://bmedesign.org/device-cyber-kg/ns/>
PREFIX core: <https://bmedesign.org/core/ns/>
SELECT DISTINCT ?prod ?rid WHERE { ?prod a cyber:Product ; core:sourceRecordId ?rid }""",
    "status": """PREFIX cyber: <https://bmedesign.org/device-cyber-kg/ns/>
SELECT DISTINCT ?prod ?pc ?st WHERE { ?l a cyber:LinkAssertion ; cyber:linkType "product-productcode" ;
  cyber:linkSubject ?prod ; cyber:linkObject ?pc ; cyber:reviewStatus ?st }""",
    "udi": """PREFIX cyber: <https://bmedesign.org/device-cyber-kg/ns/>
SELECT DISTINCT ?prod ?obj WHERE { ?l a cyber:LinkAssertion ; cyber:linkType "product-udidevice" ;
  cyber:linkSubject ?prod ; cyber:linkObject ?obj }""",
}


class Oracle:
    def __init__(self, work: Path, remote, cyber_link_rows: dict | None = None):
        self.work = Path(work)
        self.raw = self.work / "raw"
        self.remote = remote
        self._cyber_link_rows = cyber_link_rows  # {"affected": [...], "products": [...], "udi": [...]}

    # ------------------------------------------------------------------------------ Open Payments
    @cached_property
    def op_pay(self) -> pd.DataFrame:
        p = pd.read_parquet(self.raw / "op_payments.parquet")
        p["amount_d"] = p["amount"].map(lambda v: to_decimal(v) or Decimal(0))
        return p

    @cached_property
    def op_ment(self) -> pd.DataFrame:
        return pd.read_parquet(self.raw / "op_mentions.parquet")

    GUDID_Q = (
        "PREFIX ex: <"
        + EX
        + ">\nSELECT ?id ?u ?d ?via ?pc ?lab WHERE { VALUES ?id { %s } ?u ex:identifierId ?id . "
        'OPTIONAL { { ?u ex:belongsToDevice ?d BIND("belongsToDevice" AS ?via) } UNION '
        '{ ?d ex:hasIdentifier ?u BIND("hasIdentifier" AS ?via) } '
        "OPTIONAL { ?d ex:hasProductCode ?pc } OPTIONAL { ?d ex:hasLabeler ?lab } } }"
    )

    @cached_property
    def gudid(self) -> pd.DataFrame:
        """lookup_id -> GUDID UDI identifier / device record / product code / labeler, straight from FRINK.
        A device record counts when EITHER direction links it to the identifier (``?u ex:belongsToDevice ?d``
        or ``?d ex:hasIdentifier ?u``): FRINK does not always state both (``gudid_inverse_gaps``), and
        open_payments follows ``hasIdentifier``."""
        ids = sorted(self.op_ment["lookup_id"].dropna().unique())
        vals = ['"' + i.replace("\\", "\\\\").replace('"', '\\"') + '"' for i in ids]
        rows = self.remote.values_query("frink", self.GUDID_Q, vals, "gudid2", batch=150)
        df = pd.DataFrame(rows, columns=["id", "u", "d", "via", "pc", "lab"]).drop_duplicates()
        df["code"] = df["pc"].map(lambda v: code_of(v) if isinstance(v, str) and v else None)
        return df

    def gudid_inverse_gaps(self) -> pd.DataFrame:
        """(identifier, device record) pairs FRINK states in only one direction: ``via`` names the direction
        that is present."""
        g = self.gudid.dropna(subset=["d"]).groupby(["u", "d"])["via"].agg(lambda s: sorted(set(s)))
        one = g[g.map(len) == 1]
        return pd.DataFrame(
            {"u": [k[0] for k in one.index], "d": [k[1] for k in one.index], "via": [v[0] for v in one]}
        )

    @cached_property
    def op_pay_code(self) -> pd.DataFrame:
        """Distinct (record_id, code): a payment reaches a code when one of its device mentions has a lookup id
        whose GUDID device record lists that code."""
        g = self.gudid.dropna(subset=["code"])[["id", "code"]].drop_duplicates()
        m = self.op_ment.dropna(subset=["lookup_id"])[["record_id", "lookup_id"]]
        pc = m.merge(g, left_on="lookup_id", right_on="id")[["record_id", "code"]].drop_duplicates()
        return pc.merge(self.op_pay[["record_id", "year"]], on="record_id")

    @cached_property
    def op_profiles(self) -> pd.DataFrame:
        return pd.read_parquet(self.raw / "op_profiles.parquet")

    @staticmethod
    def study_key(row) -> str | None:
        """Valid NCT, else manufacturer id + the ORIGINAL study name with case and spacing ignored (D12; the
        study is keyed on the text before redaction, open_payments D28); a study name that is exactly an NPI
        is blanked first (D18). Before D28 the source keyed on the redacted text, which splits or merges a few
        studies (C9.hub_vs_raw.open_payments op_studies)."""
        if row["nct"]:
            return "nct:" + row["nct"]
        name = (
            ""
            if looks_like_npi(row["study_name"])
            else " ".join((row["study_name"] or "").casefold().split())
        )
        if name:
            return f"name:{row['mfr_id']}|{name}"
        return None

    @cached_property
    def op_years(self) -> list[int]:
        return sorted(int(y) for y in self.op_pay["year"].unique())

    def op_code_year(self) -> pd.DataFrame:
        p = self.op_pay.copy()
        p["study"] = p.apply(self.study_key, axis=1)
        x = self.op_pay_code.merge(p[["record_id", "amount_d", "study", "mfr_id"]], on="record_id")
        rows = []
        for (code, year), g in x.groupby(["code", "year"]):
            rows.append(
                {
                    "product_code": code,
                    "year": int(year),
                    "payments": g["record_id"].nunique(),
                    "amount_usd": sum(g.drop_duplicates("record_id")["amount_d"], Decimal(0)),
                    "studies": g["study"].dropna().nunique(),
                    "manufacturers": g["mfr_id"].nunique(),
                }
            )
        agg = pd.DataFrame(rows)
        codes = sorted(agg["product_code"].unique()) if len(agg) else []
        grid = pd.MultiIndex.from_product([codes, self.op_years], names=["product_code", "year"]).to_frame(
            index=False
        )
        out = grid.merge(agg, on=["product_code", "year"], how="left")
        for c in ("payments", "studies", "manufacturers"):
            out[c] = out[c].fillna(0).astype(int)
        out["amount_usd"] = out["amount_usd"].map(lambda v: v if isinstance(v, Decimal) else Decimal(0))
        return out

    # ------------------------------------------------------------------------------ Health Canada
    def _hc(self, name: str) -> pd.DataFrame:
        return pd.read_parquet(self.raw / f"hc_{name}.parquet")

    @cached_property
    def hc_inc(self) -> pd.DataFrame:
        i = self._hc("incident")
        i["year"] = i["RECEIPT_DT"].str[:4].astype(int)
        i["sev"] = i["HAZARD_SEVERITY_CODE_E"]
        i["recall"] = i["INCIDENT_TYPE_E"].str.lower().str.contains("recall")
        return i

    @cached_property
    def hc_dev(self) -> pd.DataFrame:
        return self._hc("incident_device")

    @cached_property
    def hc_company(self) -> pd.DataFrame:
        return self._hc("incident_company")

    @cached_property
    def hc_assign(self) -> pd.DataFrame:
        """Incident -> Health Canada problem / effect code id (as assigned; no retired-code resolution)."""
        return self._hc("incident_patient_device_code").drop_duplicates()

    def hc_code_table(self) -> pd.DataFrame:
        t = self._hc("patient_device_code_table").copy()
        t["imdrf"] = t["DESC_E"].str.extract(r"^([A-G]\d{2,})\s*-", expand=False).fillna("")
        return t

    @cached_property
    def hc_links(self) -> dict[str, str]:
        lk = pd.read_parquet(self.raw / "hc_pref_code_links.parquet")
        acc = lk[lk["linked"] == "True"]
        return dict(zip(acc["pref_code"], acc["fda_code"], strict=True))

    @cached_property
    def hc_inc_code(self) -> pd.DataFrame:
        d = self.hc_dev[["INCIDENT_ID", "PREF_NAME_CODE"]].copy()
        d["code"] = d["PREF_NAME_CODE"].map(self.hc_links)
        pairs = d.dropna(subset=["code"])[["INCIDENT_ID", "code"]].drop_duplicates()
        return pairs.merge(self.hc_inc[["INCIDENT_ID", "year", "sev", "recall"]], on="INCIDENT_ID")

    FAULT_RANK = {
        lab: len(FAULT_LABELS) - i for i, lab in enumerate(FAULT_LABELS)
    }  # higher wins (fault.PRECEDENCE)

    @cached_property
    def hc_fault(self) -> pd.Series:
        """INCIDENT_ID -> device-fault label, recomputed from the raw conclusion codes: the run's mapping file
        (hc_incidents D25, a curated decision read as data) keyed on the assigned code's IMDRF code (legacy codes
        without one: the Health Canada id). A row with ``requires_finding`` REPLACES the code's unconditional row
        for an incident that also has that finding code; otherwise the unconditional row applies. Several
        conclusion codes: the label first in hc_incidents' precedence (``fault.PRECEDENCE``) wins. No
        conclusion code -> unknown."""
        mp = pd.read_parquet(self.raw / "hc_fault_mapping.parquet").fillna("")
        mp["key"] = mp["imdrf_code"].where(mp["imdrf_code"] != "", "id:" + mp["hc_code_id"])
        base = dict(zip(*[mp.loc[mp["requires_finding"] == "", c] for c in ("key", "label")], strict=True))
        cond = {
            (k, f): lab
            for k, f, lab in mp.loc[
                mp["requires_finding"] != "", ["key", "requires_finding", "label"]
            ].itertuples(index=False)
        }
        t = self.hc_code_table()[["PATIENT_DEV_CD", "imdrf"]]
        a = self.hc_assign.merge(t, on="PATIENT_DEV_CD", how="left")
        a["imdrf"] = a["imdrf"].fillna("")
        a["key"] = a["imdrf"].where(a["imdrf"] != "", "id:" + a["PATIENT_DEV_CD"].astype(str).str.strip())
        findings = a[a["imdrf"].str.startswith("C")].groupby("INCIDENT_ID")["imdrf"].agg(set)
        rows = []
        for inc, key in (
            a.loc[a["key"].isin(base), ["INCIDENT_ID", "key"]].drop_duplicates().itertuples(index=False)
        ):
            lab = base[key]
            for f in findings.get(inc, ()):
                lab = cond.get((key, f), lab)
            rows.append((inc, lab))
        conc = pd.DataFrame(rows, columns=["INCIDENT_ID", "label"])
        unknown_labels = sorted(set(conc["label"]) - set(self.FAULT_RANK))
        if unknown_labels:
            raise ValueError(f"mapping labels not in hc_incidents fault.PRECEDENCE: {unknown_labels}")
        conc["rank"] = conc["label"].map(self.FAULT_RANK)
        best = conc.sort_values("rank").groupby("INCIDENT_ID")["label"].last()
        allinc = self.hc_inc["INCIDENT_ID"]
        return best.reindex(allinc.unique()).fillna("unknown")

    def hc_code_year(self) -> pd.DataFrame:
        p = self.hc_inc_code.copy()
        p["fault"] = p["INCIDENT_ID"].map(self.hc_fault)
        for lab in self.FAULT_RANK:
            p[f"fault_{lab}"] = (p["fault"] == lab).astype(int)
        agg = p.groupby(["code", "year"]).agg(
            incidents=("INCIDENT_ID", "nunique"),
            deaths=("sev", lambda s: int((s == "DEATH").sum())),
            injuries=("sev", lambda s: int((s == "INJURY").sum())),
            potential_death_injury=("sev", lambda s: int((s == "POTENTIAL FOR DEATH/INJURY").sum())),
            recall_linked=("recall", "sum"),
            **{f"fault_{lab}": (f"fault_{lab}", "sum") for lab in self.FAULT_RANK},
        )
        last = int(self.hc_inc["year"].max())
        codes = sorted(p["code"].unique())
        grid = pd.MultiIndex.from_product([codes, range(FIRST_HC_YEAR, last + 1)], names=["code", "year"])
        out = agg.reindex(grid, fill_value=0).reset_index().rename(columns={"code": "product_code"})
        for c in ("incidents", "deaths", "injuries", "potential_death_injury", "recall_linked") + tuple(
            f"fault_{lab}" for lab in self.FAULT_RANK
        ):
            out[c] = out[c].astype(int)
        return out

    # ------------------------------------------------------------------------------ device_cyber
    @cached_property
    def cyber_advs(self) -> list[dict]:
        advs = json.loads((self.raw / "cyber_advisories.json").read_text())
        for a in advs:
            for v in a["vulns"]:
                v["max_v3"] = Decimal(v["max_v3"]) if v["max_v3"] is not None else None
            a["year"] = int(a["initial"][:4]) if a["initial"] else None
        return advs

    @cached_property
    def kev(self) -> set[str]:
        return set(json.loads((self.raw / "cyber_kev.json").read_text()))

    @cached_property
    def cyber_cand(self) -> pd.DataFrame:
        c = pd.read_parquet(self.raw / "cyber_code_candidates.parquet")
        c["conf"] = c["confidence"].map(lambda v: to_decimal(v) or Decimal(0))
        return c

    @cached_property
    def cyber_maps(self) -> dict:
        """Link data from the graph: (advisory id, csaf product id) -> product IRIs; "vendor | product" -> IRI."""
        rows = self._cyber_link_rows or {}
        ap = defaultdict(set)
        for r in rows.get("affected", []):
            ap[(r["adv"], r["pid"])].add(r["prod"])
        prod = {r["rid"]: r["prod"] for r in rows.get("products", [])}
        return {"affected": ap, "products": prod}

    @cached_property
    def cyber_code_products(self) -> dict[str, dict[str, tuple]]:
        """code -> {product IRI: (confidence, method)} for kept candidates: device_cyber's category_year rule
        (``decisions.cyber_link_counts``: score >= the source's cut-off or accepted, never rejected). The review
        status is link data read from the graph (``CYBER_LINK_QUERIES["status"]``)."""
        out: dict[str, dict[str, tuple]] = defaultdict(dict)
        prod = self.cyber_maps["products"]
        c = self.cyber_cand
        status = {
            (r["prod"], r["pc"].rsplit("/", 1)[-1].upper()): r["st"]
            for r in (self._cyber_link_rows or {}).get("status", [])
        }
        for r in c.itertuples():
            iri = prod.get(f"{r.vendor} | {r.product}")
            if iri is None:
                continue
            if not cyber_link_counts(
                r.conf, status.get((iri, r.candidate_product_code.upper()), "unreviewed")
            ):
                continue
            prev = out[r.candidate_product_code].get(iri)
            if prev is None or r.conf > prev[0]:
                out[r.candidate_product_code][iri] = (r.conf, r.method)
        return dict(out)

    def cyber_udi_links(self) -> list[dict]:
        return list((self._cyber_link_rows or {}).get("udi", []))

    def cyber_unmapped_candidates(self) -> list[str]:
        prod = self.cyber_maps["products"]
        return sorted(
            {
                f"{v} | {p}"
                for v, p in zip(self.cyber_cand["vendor"], self.cyber_cand["product"], strict=True)
                if f"{v} | {p}" not in prod
            }
        )

    def cyber_hits(self, products: set[str]) -> list[dict]:
        """Per advisory touching any of ``products``: year, counted CVEs (known_affected rule) with fix/score."""
        ap = self.cyber_maps["affected"]
        out = []
        for a in self.cyber_advs:
            pids = {
                p["product_id"] for p in a["products"] if ap.get((a["id"], p["product_id"]), set()) & products
            }
            if not pids:
                continue
            cves = {}
            for v in a["vulns"]:
                if v["known_affected"] and not (pids & set(v["known_affected"])):
                    continue
                cves[v["cve"]] = v
            out.append({"adv": a["id"], "year": a["year"], "cves": cves, "pids": pids})
        return out

    def cyber_code_year(self) -> pd.DataFrame:
        last = max(a["year"] for a in self.cyber_advs if a["year"])
        rows = []
        for code, prods in sorted(self.cyber_code_products.items()):
            per = {y: {"adv": set(), "cve": {}} for y in range(CYBER_FIRST_YEAR, last + 1)}
            for h in self.cyber_hits(set(prods)):
                if h["year"] not in per:
                    continue
                per[h["year"]]["adv"].add(h["adv"])
                for cve, v in h["cves"].items():
                    prev = per[h["year"]]["cve"].get(cve)
                    sc = v["max_v3"] if v["max_v3"] is not None else Decimal(-1)
                    per[h["year"]]["cve"][cve] = {
                        "fix": v["vendor_fix"] or (prev or {}).get("fix", False),
                        "score": max(sc, (prev or {}).get("score", Decimal(-1))),
                    }
            confs = [x[0] for x in prods.values()]
            for y, d in per.items():
                cv = d["cve"]
                mx = max([x["score"] for x in cv.values()] or [Decimal(-1)])
                fixed = sum(1 for x in cv.values() if x["fix"])
                rows.append(
                    {
                        "product_code": code,
                        "year": y,
                        "advisories": len(d["adv"]),
                        "cves": len(cv),
                        "cves_with_vendor_fix": fixed,
                        "share_cves_vendor_fix": (Decimal(fixed) / Decimal(len(cv))).quantize(
                            Decimal("0.001")
                        )
                        if cv
                        else None,
                        "max_cvss": mx if mx >= 0 else None,
                        "critical_or_high_cves": sum(1 for x in cv.values() if x["score"] >= 7),
                        "known_exploited_cves": sum(1 for c in cv if c in self.kev),
                        "linked_products": len(prods),
                        "link_confidence_max": max(confs),
                        "link_confidence_min": min(confs),
                    }
                )
        return pd.DataFrame(rows)

    # ------------------------------------------------------------------------------ crm_performance
    @cached_property
    def crm_links(self) -> pd.DataFrame:
        """Abbott model -> GUDID device record (record_key) as the source linked them (``links.csv``)."""
        return pd.read_parquet(self.raw / "crm_links.parquet")

    CRM_UDI_Q = (
        "PREFIX ex: <"
        + EX
        + ">\nSELECT ?d ?pc ?id ?lab WHERE { VALUES ?d { %s } OPTIONAL { ?d ex:hasProductCode ?pc } "
        "OPTIONAL { ?u ex:belongsToDevice ?d ; ex:identifierId ?id } OPTIONAL { ?d ex:hasLabeler ?lab } }"
    )

    @cached_property
    def crm_frink(self) -> pd.DataFrame:
        """Linked GUDID device record -> product code / DI / labeler, looked up again on FRINK."""
        recs = sorted(self.crm_links["record_key"].unique())
        vals = [f"<{MDKG_UDI}{r}>" for r in recs]
        rows = self.remote.values_query("frink", self.CRM_UDI_Q, vals, "crm_udi", batch=150)
        df = pd.DataFrame(rows, columns=["d", "pc", "id", "lab"]).drop_duplicates()
        df["record_key"] = df["d"].str[len(MDKG_UDI) :]
        df["code"] = df["pc"].map(lambda v: code_of(v) if isinstance(v, str) and v else None)
        return df

    @cached_property
    def crm_model_codes(self) -> pd.DataFrame:
        """Distinct (model, code): the model's linked GUDID device records list that product code on FRINK."""
        f = self.crm_frink.dropna(subset=["code"])[["record_key", "code"]].drop_duplicates()
        return (
            self.crm_links[["model", "record_key"]]
            .merge(f, on="record_key")[["model", "code"]]
            .drop_duplicates()
        )

    # ------------------------------------------------------------------------------ FRINK direct
    def frink_recalls(self, codes: list[str]) -> pd.DataFrame:
        q = (
            "PREFIX ex: <"
            + EX
            + ">\nSELECT ?pc ?year (COUNT(DISTINCT ?r) AS ?n) (COUNT(DISTINCT ?c1) AS ?class1) WHERE { "
            "VALUES ?pc { %s } ?r a ex:RecallRecord ; ex:hasProductCode ?pc ; ex:recallInitiationDate ?d . "
            'OPTIONAL { ?r ex:recallClassification "Class I" . BIND(?r AS ?c1) } BIND(YEAR(?d) AS ?year) } GROUP BY ?pc ?year'
        )
        rows = self.remote.values_query(
            "frink", q, [f"<{PC}{c.lower()}>" for c in codes], "recalls", batch=100
        )
        df = pd.DataFrame(rows, columns=["pc", "year", "n", "class1"])
        df["code"] = df["pc"].map(code_of)
        for c in ("year", "n", "class1"):
            df[c] = pd.to_numeric(df[c]).astype(int)
        return df

    def frink_mdr(self, codes: list[str]) -> pd.DataFrame:
        q = (
            "PREFIX ex: <" + EX + ">\nSELECT ?code ?year ?reports ?deaths WHERE { VALUES ?code { %s } "
            "?s a ex:MDRStatistic ; ex:relatedTPLC ?t ; ex:year ?year ; ex:reportCount ?reports . ?t ex:productCode ?code . "
            "OPTIONAL { ?s ex:deathReportCount ?deaths } }"
        )
        rows = self.remote.values_query("frink", q, [f'"{c}"' for c in codes], "mdr", batch=100)
        df = pd.DataFrame(rows, columns=["code", "year", "reports", "deaths"])
        for c in ("year", "reports", "deaths"):
            df[c] = pd.to_numeric(df[c], errors="coerce").fillna(0).astype(int)
        return df

    def frink_code_info(self, codes: list[str]) -> pd.DataFrame:
        q = (
            "PREFIX ex: <" + EX + ">\nSELECT ?pc ?cls WHERE { VALUES ?pc { %s } "
            "?c a ex:ProductClassificationRecord ; ex:hasProductCode ?pc ; ex:deviceClass ?cls }"
        )
        rows = self.remote.values_query(
            "frink", q, [f"<{PC}{c.lower()}>" for c in codes], "codeinfo", batch=100
        )
        df = pd.DataFrame(rows, columns=["pc", "cls"])
        df["code"] = df["pc"].map(code_of)
        return df

    def trials(self, ncts: list[str], props: list[str]) -> pd.DataFrame:
        sel = " ".join(f"?{p}" for p in props)
        opt = " ".join(f"OPTIONAL {{ ?s ct:{p} ?{p} }}" for p in props)
        q = (
            "PREFIX ct: <https://bmedesign.org/clinical-trials-kg/ns/>\nSELECT ?s "
            + sel
            + " WHERE { VALUES ?s { %s } "
            "?s a ct:ClinicalStudy . " + opt + " }"
        )
        vals = [f"<https://bmedesign.org/clinical-trials-kg/id/study/{n}>" for n in ncts]
        rows = self.remote.values_query("trials", q, vals, "trials_" + "_".join(props), batch=150)
        df = pd.DataFrame(rows, columns=["s", *props])
        df["nct"] = df["s"].str.rsplit("/", n=1).str[-1]
        return df

    def trial_pmids(self, ncts: list[str]) -> pd.DataFrame:
        q = (
            "PREFIX ct: <https://bmedesign.org/clinical-trials-kg/ns/>\nSELECT ?s ?pub WHERE { VALUES ?s { %s } "
            "?s ct:hasReference ?r . ?r ct:publication ?pub }"
        )
        vals = [f"<https://bmedesign.org/clinical-trials-kg/id/study/{n}>" for n in ncts]
        rows = self.remote.values_query("trials", q, vals, "trial_pmids", batch=150)
        df = pd.DataFrame(rows, columns=["s", "pub"])
        df["nct"] = df["s"].str.rsplit("/", n=1).str[-1]
        df["pmid"] = df["pub"].str.rsplit("/", n=1).str[-1]
        return df
