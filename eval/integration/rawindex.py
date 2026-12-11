"""Independent indexes of the RAW source files, used to compute expected answers without our graphs.

Nothing here imports ``sources/*``: the parsing rules are re-implemented from each source's DECISIONS.md so
that a bug in a transform cannot hide itself (the two implementations must agree). Where a source's own
link decisions are needed ("raw data plus its accepted links") they are read as DATA:
* hc_incidents: ``out/<run>/pref_code_links.csv`` (accepted = ``linked`` True; D16/D17);
* device_cyber: ``runs/<run>/review_candidates.csv`` + ``review_key.csv`` (candidate product -> code with
  confidence; D16/D28 keep score >= transform.CATEGORY_YEAR_MIN_CONFIDENCE or accepted, never rejected:
  ``decisions.CYBER_MIN_CONFIDENCE``) and the CSAF product-id -> canonical product
  mapping (``cyber:csafProductId`` / ``cyber:ofProduct``) exported once from the graph, because vendor/product
  canonicalisation is a curated alias table (D5/D6), not something a recount should re-guess;
* open_payments: NO source data: PDI -> GUDID -> product code is looked up again on FRINK (``remote``).

    python -m eval.integration.rawindex --work <dir> [--only op|hc|cyber]
"""

from __future__ import annotations

import json
import re
import zipfile
from decimal import Decimal, InvalidOperation
from pathlib import Path

import pandas as pd

from eval.integration.inputs import DEFAULT_ROOT, resolve_snapshot


# ------------------------------------------------------------------------------------------- GS1
def gs1_check_ok(digits: str) -> bool:
    """GS1 mod-10 check digit over any GTIN length (8/12/13/14)."""
    if not digits.isdigit() or len(digits) < 2:
        return False
    body, check = digits[:-1], int(digits[-1])
    total = sum(int(c) * (3 if i % 2 == 0 else 1) for i, c in enumerate(reversed(body)))
    return (10 - total % 10) % 10 == check


_EXCEL = re.compile(r"^\d+(\.\d+)?[eE][+-]?\d+$")
_DECIMAL_NUMBER = re.compile(r"^\d+\.\d+$")
_HIBCC = re.compile(r"^[A-Z0-9][A-Z0-9/\-.$%+ ]*$")


def classify_pdi(raw: str) -> tuple[str, str | None]:
    """(status, lookup id). Re-implementation of open_payments DECISIONS D6/D7 (not its code):
    blank -> missing; Excel notation / decimals -> excel_mangled (never looked up); digits of length
    8/12/13/14 with a valid GS1 check digit -> 14-digit DI (zero-padded); digits otherwise ->
    bad_check_digit (right length) or invalid; letters AND digits -> non_gs1 (HIBCC/ICCBBA, uppercased,
    leading '+' removed); anything else (words) -> invalid."""
    s = (raw or "").strip()
    if not s:
        return "missing", None
    if _EXCEL.match(s) or _DECIMAL_NUMBER.match(s):
        return "excel_mangled", None
    if s.isdigit():
        if len(s) not in (8, 12, 13, 14):
            return "invalid", None
        if not gs1_check_ok(s):
            return "bad_check_digit", None
        return ("gtin14" if len(s) == 14 else "gtin_padded"), s.zfill(14)
    u = s.upper().lstrip("+")
    if any(c.isalpha() for c in u) and any(c.isdigit() for c in u) and _HIBCC.match(u):
        return "non_gs1", u
    return "invalid", None


_NCT = re.compile(r"^NCT\d{8}$")


def norm_nct(raw: str) -> str | None:
    s = re.sub(r"\s+", "", (raw or "")).upper()
    return s if _NCT.match(s) else None


def norm_space(v: str) -> str:
    return re.sub(r"\s+", " ", (v or "")).strip()


def to_decimal(v: str) -> Decimal | None:
    try:
        d = Decimal((v or "").strip())
    except InvalidOperation:
        return None
    return d if d.is_finite() else None


# ------------------------------------------------------------------------------------ Open Payments
OP_KEEP = [
    "Record_ID",
    "Program_Year",
    "Total_Amount_of_Payment_USDollars",
    "Date_of_Payment",
    "Applicable_Manufacturer_or_Applicable_GPO_Making_Payment_ID",
    "Applicable_Manufacturer_or_Applicable_GPO_Making_Payment_Name",
    "Teaching_Hospital_CCN",
    "Teaching_Hospital_ID",
    "Teaching_Hospital_Name",
    "Name_of_Study",
    "ClinicalTrials_Gov_Identifier",
    "Preclinical_Research_Indicator",
]
SLOT = {
    "type": "Indicate_Drug_or_Biological_or_Device_or_Medical_Supply_{i}",
    "name": "Name_of_Drug_or_Biological_or_Device_or_Medical_Supply_{i}",
    "category": "Product_Category_or_Therapeutic_Area_{i}",
    "pdi": "Associated_Device_or_Medical_Supply_PDI_{i}",
}
DEVICE_TYPES = {"device", "medical supply"}


def op_research_files(raw_dir: Path) -> list[Path]:
    return sorted(Path(raw_dir).glob("OP_DTL_RSRCH_PGYR*.csv"))


def build_op(raw_dir: Path, out: Path, chunksize: int = 200_000) -> dict:
    """Device research payments (any of the 5 slots is Device / Medical Supply) -> two parquet files."""
    pays, ments, stats = [], [], {"rows_read": 0, "type_values": {}}
    slot_cols = [SLOT[k].format(i=i) for i in range(1, 6) for k in SLOT]
    for f in op_research_files(raw_dir):
        for ch in pd.read_csv(
            f, usecols=OP_KEEP + slot_cols, dtype=str, keep_default_na=False, chunksize=chunksize
        ):
            stats["rows_read"] += len(ch)
            types = {i: ch[SLOT["type"].format(i=i)].str.strip().str.lower() for i in range(1, 6)}
            for i in range(1, 6):
                for v, n in types[i].value_counts().items():
                    stats["type_values"][v] = stats["type_values"].get(v, 0) + int(n)
            is_dev = pd.concat([types[i].isin(DEVICE_TYPES) for i in range(1, 6)], axis=1).any(axis=1)
            d = ch[is_dev]
            for r in d.itertuples(index=False):
                rec = r._asdict()
                rid = rec["Record_ID"].strip()
                pays.append(
                    {
                        "record_id": rid,
                        "year": int(rec["Program_Year"]),
                        "amount": rec["Total_Amount_of_Payment_USDollars"].strip(),
                        "date": rec["Date_of_Payment"].strip(),
                        "mfr_id": rec["Applicable_Manufacturer_or_Applicable_GPO_Making_Payment_ID"].strip(),
                        "mfr_name": norm_space(
                            rec["Applicable_Manufacturer_or_Applicable_GPO_Making_Payment_Name"]
                        ),
                        "th_ccn": rec["Teaching_Hospital_CCN"].strip(),
                        "th_id": rec["Teaching_Hospital_ID"].strip(),
                        "th_name": norm_space(rec["Teaching_Hospital_Name"]),
                        "study_name": norm_space(rec["Name_of_Study"]),
                        "nct_raw": rec["ClinicalTrials_Gov_Identifier"].strip(),
                        "nct": norm_nct(rec["ClinicalTrials_Gov_Identifier"]),
                        "preclinical": rec["Preclinical_Research_Indicator"].strip(),
                    }
                )
                for i in range(1, 6):
                    t = (rec[SLOT["type"].format(i=i)] or "").strip().lower()
                    if t not in DEVICE_TYPES:
                        continue
                    status, lid = classify_pdi(rec[SLOT["pdi"].format(i=i)])
                    ments.append(
                        {
                            "record_id": rid,
                            "slot": i,
                            "ptype": t,
                            "name": norm_space(rec[SLOT["name"].format(i=i)]),
                            "category": norm_space(rec[SLOT["category"].format(i=i)]).upper(),
                            "pdi_raw": (rec[SLOT["pdi"].format(i=i)] or "").strip(),
                            "pdi_status": status,
                            "lookup_id": lid,
                        }
                    )
    p = pd.DataFrame(pays)
    m = pd.DataFrame(ments)
    out.mkdir(parents=True, exist_ok=True)
    p.to_parquet(out / "op_payments.parquet", index=False)
    m.to_parquet(out / "op_mentions.parquet", index=False)
    stats.update(
        payments=len(p),
        distinct_record_ids=int(p["record_id"].nunique()),
        mentions=len(m),
        usd_total=str(sum((to_decimal(a) or Decimal(0)) for a in p["amount"])),
        pdi_status=m["pdi_status"].value_counts().to_dict(),
    )
    (out / "op_stats.json").write_text(json.dumps(stats, indent=1, default=str))
    return stats


def build_op_profiles(raw_dir: Path, out: Path) -> dict:
    """CMS reporting-entity profile (canonical manufacturer name + up to 5 alternate names, D14)."""
    info = json.loads((Path(raw_dir) / "fetch_info.json").read_text())
    files = [Path(raw_dir) / e["file"] for e in info if e.get("key") == "reporting-entity-profile"]
    cols = ["AMGPO_Making_Payment_ID", "AMGPO_Making_Payment_Name"] + [
        f"AMGPO_Making_Payment_Alternate_Name{i}" for i in range(1, 6)
    ]
    frames = []
    for f in files:
        d = pd.read_csv(
            f, dtype=str, keep_default_na=False, encoding="utf-8-sig", usecols=lambda c: c in cols
        )
        d = d.rename(columns={"AMGPO_Making_Payment_ID": "mfr_id", "AMGPO_Making_Payment_Name": "name"})
        d.columns = [c.replace("AMGPO_Making_Payment_Alternate_Name", "alt") for c in d.columns]
        frames.append(d.apply(lambda s: s.map(norm_space)))
    p = pd.concat(frames, ignore_index=True) if frames else pd.DataFrame(columns=["mfr_id", "name"])
    out.mkdir(parents=True, exist_ok=True)
    p.to_parquet(out / "op_profiles.parquet", index=False)
    return {"profile_files": [f.name for f in files], "profiles": len(p)}


# ------------------------------------------------------------------------------------ Health Canada
HC_TABLES = (
    "INCIDENT",
    "INCIDENT_DEVICE",
    "INCIDENT_COMPANY",
    "INCIDENT_PATIENT_DEVICE_CODE",
    "PATIENT_DEVICE_CODE_TABLE",
    "PREF_NAME_CODE_TABLE",
)


def read_dsv(path: Path) -> pd.DataFrame:
    df = pd.read_csv(path, sep="|", encoding="utf-8-sig", dtype=str, keep_default_na=False, quotechar='"')
    return df.apply(lambda s: s.str.strip())


def build_hc(extract_dir: Path, links_csv: Path, out: Path) -> dict:
    out.mkdir(parents=True, exist_ok=True)
    stats = {}
    for t in HC_TABLES:
        df = read_dsv(Path(extract_dir) / f"{t}.dsv")
        df.to_parquet(out / f"hc_{t.lower()}.parquet", index=False)
        stats[t] = len(df)
    links = pd.read_csv(links_csv, dtype=str, keep_default_na=False)
    links.to_parquet(out / "hc_pref_code_links.parquet", index=False)
    stats["pref_code_links"] = len(links)
    stats["accepted_links"] = int((links["linked"] == "True").sum())
    (out / "hc_stats.json").write_text(json.dumps(stats, indent=1))
    return stats


# --------------------------------------------------------------------------------------- CSAF / cyber
def _walk_branches(branches, path, leaves):
    for b in branches or []:
        p2 = path + [(b.get("category"), b.get("name"))]
        prod = b.get("product")
        if prod:
            leaves.append((prod.get("product_id"), prod.get("name"), p2))
        _walk_branches(b.get("branches"), p2, leaves)


def parse_csaf(path: Path) -> dict:
    d = json.loads(Path(path).read_text(encoding="utf-8"))
    tr = d["document"]["tracking"]
    leaves: list = []
    _walk_branches(d.get("product_tree", {}).get("branches"), [], leaves)
    products = []
    for pid, name, p in leaves:
        cats = dict((c, n) for c, n in p)
        products.append(
            {
                "product_id": pid,
                "full_name": name,
                "vendor": cats.get("vendor"),
                "product_name": cats.get("product_name"),
            }
        )
    vulns = []
    for v in d.get("vulnerabilities", []):
        v3 = [
            Decimal(str(s["cvss_v3"]["baseScore"]))
            for s in v.get("scores", [])
            if s.get("cvss_v3") and str(s["cvss_v3"].get("version", "")).startswith("3")
        ]
        rems = v.get("remediations", [])
        vulns.append(
            {
                "cve": v.get("cve"),
                "cwe": (v.get("cwe") or {}).get("id"),
                "known_affected": sorted(set((v.get("product_status") or {}).get("known_affected", []))),
                "max_v3": max(v3) if v3 else None,
                "vendor_fix": any(r.get("category") == "vendor_fix" for r in rems),
                "remediation_categories": sorted({r.get("category") for r in rems}),
                "n_remediations": len(rems),
            }
        )
    return {
        "id": tr["id"].strip(),
        "initial": tr.get("initial_release_date", "")[:10],
        "current": tr.get("current_release_date", "")[:10],
        "title": d["document"].get("title", ""),
        "products": products,
        "vulns": vulns,
    }


def build_cyber(raw_dir: Path, run_dir: Path, out: Path) -> dict:
    out.mkdir(parents=True, exist_ok=True)
    advs = [parse_csaf(p) for p in sorted((Path(raw_dir) / "csaf").rglob("*.json"))]
    (out / "cyber_advisories.json").write_text(json.dumps(advs, default=str))
    kev_path = Path(raw_dir) / "kev" / "known_exploited_vulnerabilities.json"
    kev = json.loads(kev_path.read_text()) if kev_path.exists() else {"vulnerabilities": []}
    kev_ids = sorted({v["cveID"] for v in kev.get("vulnerabilities", [])})
    (out / "cyber_kev.json").write_text(json.dumps(kev_ids))
    cand = pd.read_csv(Path(run_dir) / "review_candidates.csv", dtype=str, keep_default_na=False)
    key = pd.read_csv(Path(run_dir) / "review_key.csv", dtype=str, keep_default_na=False)
    links = cand.merge(key, on="item_id", how="left", validate="one_to_one")
    links.to_parquet(out / "cyber_code_candidates.parquet", index=False)
    return {
        "advisories": len(advs),
        "advisory_ids_unique": len({a["id"] for a in advs}),
        "cves": len({v["cve"] for a in advs for v in a["vulns"]}),
        "kev_catalog": len(kev_ids),
        "code_candidates": len(links),
    }


# ----------------------------------------------------------------------------------------------- CLI
# ------------------------------------------------------------------------------------- crm_performance
def build_crm(out_dir: Path, out: Path) -> dict:
    """crm_performance: the source's model -> GUDID device record links (``links.csv``: link decisions, read as
    data like hc_incidents' accepted links) and its ``category_year.csv``. The report PDFs are not re-extracted
    here (the source runs two independent extractors itself); product codes are looked up again on FRINK from
    the linked device records (``oracle.crm_model_codes``)."""
    out.mkdir(parents=True, exist_ok=True)
    links = pd.read_csv(out_dir / "links.csv", dtype=str, keep_default_na=False)
    links.to_parquet(out / "crm_links.parquet", index=False)
    cy = pd.read_csv(out_dir / "category_year.csv", dtype=str, keep_default_na=False)
    cy.to_parquet(out / "crm_category_year.parquet", index=False)
    return {"links": len(links), "models_linked": links["model"].nunique(), "category_year_rows": len(cy)}


def build_all(
    work: Path, root: Path = DEFAULT_ROOT, only: str | None = None, runs: dict | None = None
) -> dict:
    """``runs``: key -> RunInput to index (default: the hub snapshot, see ``inputs.resolve_snapshot``)."""
    runs = runs or resolve_snapshot(root)
    out = Path(work) / "raw"
    res = {}
    if only in (None, "op"):
        r = runs["open_payments"]
        raw = Path(r.out_dir.replace("/out/", "/raw/"))
        res["op"] = build_op(raw, out)
    if only in (None, "op", "opprof"):
        r = runs["open_payments"]
        res["op_profiles"] = build_op_profiles(Path(r.out_dir.replace("/out/", "/raw/")), out)
    if only in (None, "hc"):
        r = runs["hc_incidents"]
        raw = Path(r.out_dir.replace("/out/", "/raw/"))
        extract = raw / "extract"
        if not extract.exists():  # extract.zip only: unpack into the work dir (local only, never uploaded)
            extract = out / "hc_extract"
            with zipfile.ZipFile(raw / "extract.zip") as z:
                z.extractall(extract)
        res["hc"] = build_hc(extract, Path(r.out_dir) / "pref_code_links.csv", out)
        mapping = Path(r.out_dir) / "device_fault_label_mapping.csv"
        if mapping.exists():  # the curated D25 mapping the run used (a decision, read as data)
            pd.read_csv(mapping, dtype=str, keep_default_na=False).to_parquet(
                out / "hc_fault_mapping.parquet"
            )
            res["hc"]["fault_mapping_rows"] = sum(1 for _ in mapping.open()) - 1
    if only in (None, "cyber"):
        r = runs["device_cyber"]
        raw = Path(r.out_dir.replace("/out/", "/raw/"))
        res["cyber"] = build_cyber(raw, Path(r.run_dir), out)
    if only in (None, "crm") and "crm_performance" in runs:
        res["crm"] = build_crm(Path(runs["crm_performance"].out_dir), out)
    prev = (
        json.loads((out / "rawindex.json").read_text()) if only and (out / "rawindex.json").exists() else {}
    )
    (out / "rawindex.json").write_text(json.dumps({**prev, **res}, indent=1, default=str))
    return res


def main(argv: list[str] | None = None) -> int:
    import argparse

    ap = argparse.ArgumentParser(prog="python -m eval.integration.rawindex")
    ap.add_argument("--work", required=True, type=Path)
    ap.add_argument("--root", type=Path, default=DEFAULT_ROOT)
    ap.add_argument("--only", choices=["op", "opprof", "hc", "cyber", "crm"])
    a = ap.parse_args(argv)
    print(json.dumps(build_all(a.work, a.root, a.only), indent=1, default=str))
    return 0


if __name__ == "__main__":
    import sys

    sys.exit(main())
