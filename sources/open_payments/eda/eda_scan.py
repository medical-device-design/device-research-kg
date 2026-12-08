"""Exploratory pass over CMS Open Payments research-payment CSVs (PY2021-2025).

Run BEFORE any converter (advisor feedback item 4). Streams each CSV in chunks, reads
only the columns we might keep (plus Covered_Recipient_Type, a category), and writes
eda_stats.json + distinct_pdis.csv + distinct_ncts.csv to --out.

Personal-data columns (covered_recipient_*, principal_investigator_*, recipient
address) are never loaded, so they cannot leak into the outputs.

Usage: python eda_scan.py --raw <raw-run-dir> --out <eda-out-dir>
"""

from __future__ import annotations

import argparse
import collections
import glob
import json
import os
import re
from decimal import Decimal

import pandas as pd

SLOTS = range(1, 6)
BASE_COLS = [
    "Change_Type",
    "Covered_Recipient_Type",
    "Noncovered_Recipient_Entity_Name",
    "Teaching_Hospital_CCN",
    "Teaching_Hospital_ID",
    "Teaching_Hospital_Name",
    "Submitting_Applicable_Manufacturer_or_Applicable_GPO_Name",
    "Applicable_Manufacturer_or_Applicable_GPO_Making_Payment_ID",
    "Applicable_Manufacturer_or_Applicable_GPO_Making_Payment_Name",
    "Applicable_Manufacturer_or_Applicable_GPO_Making_Payment_State",
    "Applicable_Manufacturer_or_Applicable_GPO_Making_Payment_Country",
    "Related_Product_Indicator",
    "Total_Amount_of_Payment_USDollars",
    "Date_of_Payment",
    "Form_of_Payment_or_Transfer_of_Value",
    "Expenditure_Category1",
    "Preclinical_Research_Indicator",
    "Delay_in_Publication_Indicator",
    "Name_of_Study",
    "Dispute_Status_for_Publication",
    "Record_ID",
    "Program_Year",
    "Payment_Publication_Date",
    "ClinicalTrials_Gov_Identifier",
    "Research_Information_Link",
    "Context_of_Research",
]
SLOT_FIELDS = [
    "Covered_or_Noncovered_Indicator_{i}",
    "Indicate_Drug_or_Biological_or_Device_or_Medical_Supply_{i}",
    "Product_Category_or_Therapeutic_Area_{i}",
    "Name_of_Drug_or_Biological_or_Device_or_Medical_Supply_{i}",
    "Associated_Drug_or_Biological_NDC_{i}",
    "Associated_Device_or_Medical_Supply_PDI_{i}",
]
COLS = BASE_COLS + [f.format(i=i) for i in SLOTS for f in SLOT_FIELDS]
DEVICE_TYPES = {"device", "medical supply"}
EMAIL_RE = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
NCT_RE = re.compile(r"^NCT\d{8}$")
EXCEL_RE = re.compile(r"^\d+(\.\d+)?[eE]\+?\d+$")
# Practice names that likely embed an individual's name (sole proprietorships).
INDIVIDUAL_ENTITY_RE = re.compile(r"\b(M\.?D\.?|D\.?O\.?|DDS|DMD|DPM|PLLC|P\.?A\.?|P\.?C\.?)\b\.?$", re.I)


def gtin_check_ok(d14: str) -> bool:
    digits = [int(c) for c in d14]
    total = sum(d * (3 if i % 2 == 0 else 1) for i, d in enumerate(digits[:13]))
    return (10 - total % 10) % 10 == digits[13]


def classify_pdi(raw: str) -> tuple[str, str | None]:
    """Return (class, normalized 14-digit DI or None)."""
    s = raw.strip()
    if not s:
        return "empty", None
    if EXCEL_RE.match(s) or (("." in s) and s.replace(".", "").isdigit()):
        return "excel_mangled", None
    if s.isdigit():
        if len(s) > 14:
            return "numeric_too_long", None
        if len(s) < 8:
            return "numeric_too_short", None
        d14 = s.zfill(14)
        if not gtin_check_ok(d14):
            return "bad_check_digit", None
        return ("gtin14" if len(s) == 14 else f"gtin_zero_stripped_len{len(s)}"), d14
    if s.startswith("+"):
        return "hibcc", None
    if s.startswith("=") or s.startswith("&"):
        return "iccbba", None
    return "other_non_numeric", None


def nct_class(raw: str) -> tuple[str, str | None]:
    s = raw.strip().upper().replace(" ", "")
    if not s:
        return "empty", None
    if NCT_RE.match(s):
        return "valid", s
    m = re.search(r"NCT\d{8}", s)
    if m:
        return "embedded_valid", m.group(0)
    if s in {"N/A", "NA", "NONE", "0", "-"}:
        return "placeholder", None
    return "other", None


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--raw", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--chunksize", type=int, default=200_000)
    args = ap.parse_args()
    os.makedirs(args.out, exist_ok=True)

    S: dict = {
        "per_year": {},
        "completeness": {},
        "pdi_classes": collections.Counter(),
        "pdi_examples": collections.defaultdict(list),
        "nct_classes": collections.Counter(),
        "nct_examples": collections.defaultdict(list),
    }
    pdi_stats: dict[str, dict] = {}  # raw PDI -> info
    nct_stats: dict[str, dict] = {}
    rec_years: dict[str, list] = collections.defaultdict(list)
    amounts_all: list[float] = []
    amounts_dev: list[float] = []
    mfr_all = collections.Counter()
    mfr_dev = collections.Counter()
    mfr_dev_n = collections.Counter()
    mfr_names = collections.defaultdict(collections.Counter)
    dev_names = collections.Counter()
    dev_names_amt = collections.Counter()
    ther = collections.Counter()
    ther_dev = collections.Counter()
    th_amt = collections.Counter()
    th_names = collections.defaultdict(collections.Counter)
    th_dev_amt = collections.Counter()
    nc_entities = collections.Counter()
    nc_individual_like = collections.Counter()
    email_hits = collections.Counter()
    type_counts = collections.Counter()
    type_counts_slot = collections.Counter()
    covered_types = collections.Counter()
    change_types = collections.Counter()
    form = collections.Counter()
    form_dev = collections.Counter()
    preclin = collections.Counter()
    preclin_dev = collections.Counter()
    delay = collections.Counter()
    dispute = collections.Counter()
    devices_per_row = collections.Counter()
    date_mismatch = 0
    date_bad = 0
    study_names_dev = set()
    study_names_all = set()
    ril_hosts = collections.Counter()
    full_dup = 0
    seen_hash = set()
    nonempty: dict = collections.defaultdict(collections.Counter)
    rows_total: collections.Counter = collections.Counter()

    files = sorted(glob.glob(os.path.join(args.raw, "OP_DTL_RSRCH_PGYR*.csv")))
    for path in files:
        year = re.search(r"PGYR(\d{4})", path).group(1)
        Y = {
            "rows": 0,
            "device_rows": 0,
            "device_mentions": 0,
            "drug_bio_only_rows": 0,
            "no_product_rows": 0,
            "amount_total": Decimal(0),
            "amount_device_rows": Decimal(0),
            "negative": 0,
            "zero": 0,
            "preclinical_device_rows": 0,
            "nct_device_rows": 0,
            "device_rows_valid_pdi": 0,
            "device_mentions_with_pdi": 0,
        }
        for chunk in pd.read_csv(
            path, usecols=COLS, dtype=str, chunksize=args.chunksize, keep_default_na=False, encoding="utf-8"
        ):
            n = len(chunk)
            Y["rows"] += n
            rows_total[year] += n
            for c in COLS:
                nonempty[year][c] += int((chunk[c].str.strip() != "").sum())
            amt = pd.to_numeric(chunk["Total_Amount_of_Payment_USDollars"], errors="coerce")
            Y["negative"] += int((amt < 0).sum())
            Y["zero"] += int((amt == 0).sum())
            Y["amount_total"] += sum(Decimal(x) for x in chunk["Total_Amount_of_Payment_USDollars"] if x)
            amounts_all.extend(amt.dropna().tolist())
            # dup check over kept business fields (excluding Record_ID)
            key_cols = [c for c in COLS if c not in ("Record_ID", "Change_Type")]
            hashes = pd.util.hash_pandas_object(chunk[key_cols], index=False)
            for h in hashes.tolist():
                if h in seen_hash:
                    full_dup += 1
                else:
                    seen_hash.add(h)
            for rec in chunk["Record_ID"].tolist():
                rec_years[rec].append(year)
            dts = pd.to_datetime(chunk["Date_of_Payment"], format="%m/%d/%Y", errors="coerce")
            date_bad += int(dts.isna().sum())
            date_mismatch += int((dts.dt.year.astype("Int64").astype(str) != chunk["Program_Year"]).sum())
            for col, ctr in (
                ("Covered_Recipient_Type", covered_types),
                ("Change_Type", change_types),
                ("Delay_in_Publication_Indicator", delay),
                ("Dispute_Status_for_Publication", dispute),
            ):
                ctr.update(chunk[col].tolist())
            for col in (
                "Name_of_Study",
                "Context_of_Research",
                "Noncovered_Recipient_Entity_Name",
                "Research_Information_Link",
                "Teaching_Hospital_Name",
                "Name_of_Drug_or_Biological_or_Device_or_Medical_Supply_1",
            ):
                email_hits[col] += int(chunk[col].str.contains(EMAIL_RE, na=False).sum())
            for link in chunk["Research_Information_Link"]:
                if link:
                    m = re.match(r"https?://([^/]+)", link.strip(), re.I)
                    ril_hosts[(m.group(1).lower() if m else "not_a_url")] += 1

            rows = chunk.to_dict("records")
            for r, a in zip(rows, amt.tolist(), strict=False):
                a = 0.0 if pd.isna(a) else a
                types = []
                dev_slots = []
                for i in SLOTS:
                    t = r[f"Indicate_Drug_or_Biological_or_Device_or_Medical_Supply_{i}"].strip()
                    if t:
                        types.append(t.lower())
                        type_counts_slot[t] += 1
                    if t.lower() in DEVICE_TYPES:
                        dev_slots.append(i)
                mid = r["Applicable_Manufacturer_or_Applicable_GPO_Making_Payment_ID"]
                mfr_names[mid][r["Applicable_Manufacturer_or_Applicable_GPO_Making_Payment_Name"]] += 1
                mfr_all[mid] += a
                thid = r["Teaching_Hospital_CCN"].strip()
                if thid:
                    th_amt[thid] += a
                    th_names[thid][r["Teaching_Hospital_Name"]] += 1
                nce = r["Noncovered_Recipient_Entity_Name"].strip()
                if nce:
                    nc_entities[nce] += 1
                    if INDIVIDUAL_ENTITY_RE.search(nce):
                        nc_individual_like[nce] += 1
                form[r["Form_of_Payment_or_Transfer_of_Value"]] += 1
                preclin[r["Preclinical_Research_Indicator"]] += 1
                study_names_all.add(r["Name_of_Study"].strip().lower())
                for i in SLOTS:
                    ta = r[f"Product_Category_or_Therapeutic_Area_{i}"].strip()
                    if ta:
                        ther[ta.upper()] += 1
                if not types:
                    Y["no_product_rows"] += 1
                type_counts["device_row" if dev_slots else ("drug_bio_row" if types else "no_product")] += 1
                nct_c, nct_n = nct_class(r["ClinicalTrials_Gov_Identifier"])
                S["nct_classes"][nct_c] += 1
                if nct_c in ("other", "placeholder", "embedded_valid") and len(S["nct_examples"][nct_c]) < 15:
                    S["nct_examples"][nct_c].append(r["ClinicalTrials_Gov_Identifier"])
                if nct_n:
                    st = nct_stats.setdefault(nct_n, {"rows": 0, "device_rows": 0, "amount": 0.0})
                    st["rows"] += 1
                    st["amount"] += a
                if not dev_slots:
                    if types:
                        Y["drug_bio_only_rows"] += 1
                    continue
                # ---- device rows ----
                Y["device_rows"] += 1
                Y["amount_device_rows"] += Decimal(r["Total_Amount_of_Payment_USDollars"] or "0")
                amounts_dev.append(a)
                devices_per_row[len(dev_slots)] += 1
                mfr_dev[mid] += a
                mfr_dev_n[mid] += 1
                form_dev[r["Form_of_Payment_or_Transfer_of_Value"]] += 1
                preclin_dev[r["Preclinical_Research_Indicator"]] += 1
                if r["Preclinical_Research_Indicator"] == "Yes":
                    Y["preclinical_device_rows"] += 1
                if nct_n:
                    Y["nct_device_rows"] += 1
                    nct_stats[nct_n]["device_rows"] += 1
                if thid:
                    th_dev_amt[thid] += a
                study_names_dev.add(r["Name_of_Study"].strip().lower())
                any_valid = False
                for i in dev_slots:
                    Y["device_mentions"] += 1
                    name = r[f"Name_of_Drug_or_Biological_or_Device_or_Medical_Supply_{i}"].strip()
                    dev_names[name.upper()] += 1
                    dev_names_amt[name.upper()] += a
                    ta = r[f"Product_Category_or_Therapeutic_Area_{i}"].strip()
                    ther_dev[ta.upper() or "(blank)"] += 1
                    raw = r[f"Associated_Device_or_Medical_Supply_PDI_{i}"]
                    cls, di = classify_pdi(raw)
                    S["pdi_classes"][cls] += 1
                    if cls != "empty":
                        Y["device_mentions_with_pdi"] += 1
                    if cls not in ("gtin14", "empty") and len(S["pdi_examples"][cls]) < 12:
                        S["pdi_examples"][cls].append(raw)
                    if di:
                        any_valid = True
                    if cls != "empty":
                        p = pdi_stats.setdefault(
                            raw.strip(),
                            {
                                "class": cls,
                                "di14": di,
                                "mentions": 0,
                                "amount": 0.0,
                                "names": collections.Counter(),
                                "mfr": collections.Counter(),
                                "years": set(),
                            },
                        )
                        p["mentions"] += 1
                        p["amount"] += a
                        p["names"][name] += 1
                        p["mfr"][mid] += 1
                        p["years"].add(year)
                if any_valid:
                    Y["device_rows_valid_pdi"] += 1
        Y["amount_total"] = str(Y["amount_total"])
        Y["amount_device_rows"] = str(Y["amount_device_rows"])
        S["per_year"][year] = Y
        print(year, Y, flush=True)

    # completeness
    for y, ctr in nonempty.items():
        S["completeness"][y] = {c: round(ctr[c] / rows_total[y], 4) for c in COLS}
    # record ids
    multi = {k: v for k, v in rec_years.items() if len(v) > 1}
    S["record_id"] = {
        "distinct": len(rec_years),
        "rows": sum(rows_total.values()),
        "ids_appearing_more_than_once": len(multi),
        "within_same_year_dups": sum(1 for v in multi.values() if len(set(v)) < len(v)),
        "cross_year": sum(1 for v in multi.values() if len(set(v)) > 1),
        "numeric": sum(1 for k in rec_years if k.isdigit()),
        "min": min(rec_years, key=lambda x: int(x) if x.isdigit() else 0),
        "max": max(rec_years, key=lambda x: int(x) if x.isdigit() else 0),
    }
    S["full_row_duplicates_excluding_record_id"] = full_dup
    S["date_unparseable"] = date_bad
    S["date_year_ne_program_year"] = date_mismatch
    ser_all = pd.Series(amounts_all)
    ser_dev = pd.Series(amounts_dev)
    qs = [0, 0.01, 0.1, 0.25, 0.5, 0.75, 0.9, 0.99, 0.999, 1]
    S["amount_quantiles_all"] = {str(q): round(float(ser_all.quantile(q)), 2) for q in qs}
    S["amount_quantiles_device"] = {str(q): round(float(ser_dev.quantile(q)), 2) for q in qs}
    S["type_counts_rows"] = dict(type_counts)
    S["type_counts_slots"] = dict(type_counts_slot)
    S["covered_recipient_type"] = dict(covered_types)
    S["change_type"] = dict(change_types)
    S["form_all"] = dict(form)
    S["form_device"] = dict(form_dev)
    S["preclinical_all"] = dict(preclin)
    S["preclinical_device"] = dict(preclin_dev)
    S["delay_in_publication"] = dict(delay)
    S["dispute"] = dict(dispute)
    S["devices_per_device_row"] = {str(k): v for k, v in sorted(devices_per_row.items())}
    S["email_hits"] = dict(email_hits)
    S["research_link_hosts"] = dict(ril_hosts.most_common(20))
    S["noncovered_entities"] = {
        "distinct": len(nc_entities),
        "individual_like_distinct": len(nc_individual_like),
        "individual_like_rows": sum(nc_individual_like.values()),
    }
    S["distinct_study_names_all"] = len(study_names_all)
    S["distinct_study_names_device"] = len(study_names_dev)
    lab = lambda mid: mfr_names[mid].most_common(1)[0][0]  # noqa: E731
    S["top_manufacturers_all_usd"] = [(lab(m), m, round(v, 2)) for m, v in mfr_all.most_common(15)]
    S["top_manufacturers_device_usd"] = [
        (lab(m), m, round(v, 2), mfr_dev_n[m]) for m, v in mfr_dev.most_common(20)
    ]
    S["distinct_manufacturers_all"] = len(mfr_all)
    S["distinct_manufacturers_device"] = len(mfr_dev)
    S["top_device_names_by_mentions"] = dev_names.most_common(20)
    S["top_device_names_by_usd"] = [(k, round(v, 2)) for k, v in dev_names_amt.most_common(20)]
    S["distinct_device_names"] = len(dev_names)
    S["top_therapeutic_all"] = ther.most_common(15)
    S["top_therapeutic_device"] = ther_dev.most_common(20)
    S["distinct_therapeutic_raw"] = len(ther)
    S["teaching_hospitals"] = {
        "distinct_ccn": len(th_amt),
        "distinct_ccn_device": len(th_dev_amt),
        "ccn_with_multiple_name_spellings": sum(1 for v in th_names.values() if len(v) > 1),
    }
    S["top_teaching_hospitals_device_usd"] = [
        (th_names[k].most_common(1)[0][0], k, round(v, 2)) for k, v in th_dev_amt.most_common(15)
    ]
    S["distinct_pdis_raw"] = len(pdi_stats)
    S["distinct_pdis_by_class"] = dict(collections.Counter(p["class"] for p in pdi_stats.values()))
    S["distinct_valid_di14"] = len({p["di14"] for p in pdi_stats.values() if p["di14"]})
    S["distinct_ncts"] = len(nct_stats)
    S["distinct_ncts_device"] = sum(1 for v in nct_stats.values() if v["device_rows"])
    with open(os.path.join(args.out, "eda_stats.json"), "w") as f:
        json.dump(S, f, indent=1, default=str)
    with open(os.path.join(args.out, "distinct_pdis.csv"), "w") as f:
        f.write("raw_pdi,class,di14,mentions,amount,years,top_name,top_mfr_id\n")
        for raw, p in sorted(pdi_stats.items(), key=lambda kv: -kv[1]["mentions"]):
            nm = p["names"].most_common(1)[0][0].replace('"', "'")
            f.write(
                f'"{raw}",{p["class"]},{p["di14"] or ""},{p["mentions"]},{p["amount"]:.2f},'
                f'{"|".join(sorted(p["years"]))},"{nm}",{p["mfr"].most_common(1)[0][0]}\n'
            )
    with open(os.path.join(args.out, "distinct_ncts.csv"), "w") as f:
        f.write("nct,rows,device_rows,amount\n")
        for k, v in sorted(nct_stats.items()):
            f.write(f"{k},{v['rows']},{v['device_rows']},{v['amount']:.2f}\n")
    pd.DataFrame({"amount": amounts_dev}).to_parquet(os.path.join(args.out, "device_amounts.parquet"))
    print("done", json.dumps(S["record_id"]))


if __name__ == "__main__":
    main()
