"""Build the blind human-review sheet for hc_incidents (ladder step 5).

Writes
  eval/review/hc_incidents.csv      what reviewers fill in (no system answer shown)
  eval/review/hc_incidents_key.csv  the blind key: system status / confidence per item, plus
                                    device_rows (raw INCIDENT_DEVICE rows carrying the HC code) and
                                    stratum_pairs (how many pairs the item was sampled from), used by the
                                    scorer for incident-row-weighted precision

Items (seed 20261208):
  L001-L100  product-code link candidates: 80 accepted + 20 rejected, shuffled. Question: do the Health Canada
             device group and the FDA product code describe the same kind of device?
  I001-I050  incidents: check the graph's summary against Health Canada's online Medical Device Incident
             search (https://hpr-rps.hres.ca/mdi_landing.php) - same receipt date, severity and device?

Usage: python eval/review/hc_incidents_sheet.py --extract <raw>/extract --links <out>/pref_code_links.csv
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from sources.hc_incidents.extract import parse_code_table, read_all, resolved_id  # noqa: E402

SEED = 20261208
SEARCH = "https://hpr-rps.hres.ca/mdi_landing.php"


def build(extract: Path, links_csv: Path, out_dir: Path, n_acc: int = 80, n_rej: int = 20, n_inc: int = 50):
    links = pd.read_csv(links_csv, dtype=str, keep_default_na=False)
    cand = links[links["fda_code"] != ""]
    D = read_all(extract)
    rows_per_code = D["INCIDENT_DEVICE"]["PREF_NAME_CODE"].value_counts()
    n_acc_pairs = int((cand["linked"] == "True").sum())
    n_rej_pairs = int((cand["linked"] != "True").sum())
    acc = cand[cand["linked"] == "True"].sample(n_acc, random_state=SEED)
    rej = cand[cand["linked"] != "True"].sample(
        min(n_rej, (cand["linked"] != "True").sum()), random_state=SEED
    )
    items = pd.concat([acc, rej]).sample(frac=1, random_state=SEED).reset_index(drop=True)
    sheet, key = [], []
    for i, r in enumerate(items.itertuples(index=False), 1):
        iid = f"L{i:03d}"
        sheet.append(
            {
                "item_id": iid,
                "check_type": "product_code_link",
                "hc_code": r.pref_code,
                "hc_name": r.hc_desc,
                "fda_code": r.fda_code,
                "fda_name": r.fda_label,
                "fda_specialty": r.fda_specialty,
                "question": "Same kind of device? (yes / no / unsure)",
                "incident_id": "",
                "receipt_date": "",
                "severity": "",
                "incident_type": "",
                "devices": "",
                "manufacturers": "",
                "device_problems": "",
                "how_to_check": "Compare names; FDA classification database "
                f"https://www.accessdata.fda.gov/scripts/cdrh/cfdocs/cfPCD/classification.cfm?ID={r.fda_code}",
                "verdict": "",
                "reviewer": "",
                "notes": "",
            }
        )
        key.append(
            {
                "item_id": iid,
                "system_status": "accepted" if r.linked == "True" else "rejected",
                "confidence": r.confidence,
                "match_class": r.match_class,
                "rule": r.rule,
                "device_rows": int(rows_per_code.get(r.pref_code, 0)),
                "stratum_pairs": n_acc_pairs if r.linked == "True" else n_rej_pairs,
            }
        )

    inc = D["INCIDENT"].sample(n_inc, random_state=SEED)
    dev, comp, asg = D["INCIDENT_DEVICE"], D["INCIDENT_COMPANY"], D["INCIDENT_PATIENT_DEVICE_CODE"]
    codes = parse_code_table(D["PATIENT_DEVICE_CODE_TABLE"])
    rid = resolved_id(codes)
    lab = dict(zip(codes["id"], codes["desc_e"], strict=True))
    typ = dict(zip(codes["id"], codes["type"], strict=True))
    for j, r in enumerate(inc.itertuples(index=False), 1):
        d = dev[dev["INCIDENT_ID"] == r.INCIDENT_ID]
        c = comp[(comp["INCIDENT_ID"] == r.INCIDENT_ID) & comp["ROLE_E"].str.contains("MANUFACTURER")]
        a = asg[asg["INCIDENT_ID"] == r.INCIDENT_ID]["PATIENT_DEV_CD"]
        probs = sorted({lab.get(rid.get(x) or x, x) for x in a if typ.get(x) == "Medical Device Problem"})
        iid = f"I{j:03d}"
        sheet.append(
            {
                "item_id": iid,
                "check_type": "incident",
                "hc_code": "; ".join(sorted(set(d["PREF_NAME_CODE"]))),
                "hc_name": "",
                "fda_code": "",
                "fda_name": "",
                "fda_specialty": "",
                "question": "Does the online record match receipt date, severity, device and problems? (yes / no / unsure / not found)",
                "incident_id": r.INCIDENT_ID,
                "receipt_date": r.RECEIPT_DT,
                "severity": r.HAZARD_SEVERITY_CODE_E,
                "incident_type": r.INCIDENT_TYPE_E,
                "devices": "; ".join(sorted(set(d["TRADE_NAME"]))),
                "manufacturers": "; ".join(sorted(set(c["COMPANY_NAME"]))),
                "device_problems": "; ".join(probs[:5]),
                "how_to_check": f"{SEARCH}: search by trade name / device and the receipt date range",
                "verdict": "",
                "reviewer": "",
                "notes": "",
            }
        )
        key.append(
            {
                "item_id": iid,
                "system_status": "incident",
                "confidence": "",
                "match_class": "",
                "rule": "",
                "device_rows": len(d),
                "stratum_pairs": len(D["INCIDENT"]),
            }
        )
    out_dir.mkdir(parents=True, exist_ok=True)
    pd.DataFrame(sheet).to_csv(out_dir / "hc_incidents.csv", index=False)
    pd.DataFrame(key).to_csv(out_dir / "hc_incidents_key.csv", index=False)
    return len(sheet)


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--extract", type=Path, required=True)
    ap.add_argument("--links", type=Path, required=True)
    ap.add_argument("--out-dir", type=Path, default=Path(__file__).resolve().parent)
    a = ap.parse_args()
    print(build(a.extract, a.links, a.out_dir), "items written")
