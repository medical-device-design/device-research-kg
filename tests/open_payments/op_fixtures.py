"""Synthetic Open Payments fixtures (no network, no real people).

The CSV has the real 252-column CMS header shape: personal columns are present and filled with obviously
fake values so the tests can prove they never reach the graph.
"""

from __future__ import annotations

import csv
import importlib.util
import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
SRC = ROOT / "sources" / "open_payments"
FAKE_NPI = "1999999991"
FAKE_PI_NPI = "1888888881"
FAKE_LAST = "Zzfakelastname"
FAKE_PI_FIRST = "Zzpifirst"
# D24: a study name that names its own PI ('Last, First'); the graph must say '[investigator]' instead
STUDY_WITH_PI = f"Study B (PI: {FAKE_LAST}, {FAKE_PI_FIRST})"
STUDY_REDACTED = "Study B (PI: [investigator])"
# D24: title + initial (the form the second independent check found) and the surname alone -> '[PI]'
STUDY_INITIAL = f"Registry (Dr. Z. {FAKE_LAST}), {FAKE_LAST.upper()} site"
STUDY_INITIAL_REDACTED = "Registry ([investigator]), [PI] site"


def load_module(name: str):
    """Import sources/open_payments/<name>.py under a unique module name (other sources have iri.py too)."""
    spec = importlib.util.spec_from_file_location(f"op_{name}", SRC / f"{name}.py")
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod  # dataclasses look the module up while the class is created
    spec.loader.exec_module(mod)
    return mod


def header() -> list[str]:
    cols = [
        "Change_Type",
        "Covered_Recipient_Type",
        "Noncovered_Recipient_Entity_Name",
        "Teaching_Hospital_CCN",
        "Teaching_Hospital_ID",
        "Teaching_Hospital_Name",
        "Covered_Recipient_Profile_ID",
        "Covered_Recipient_NPI",
        "Covered_Recipient_First_Name",
        "Covered_Recipient_Middle_Name",
        "Covered_Recipient_Last_Name",
        "Recipient_Primary_Business_Street_Address_Line1",
        "Recipient_City",
    ]
    for i in range(1, 6):
        cols += [
            f"Principal_Investigator_{i}_NPI",
            f"Principal_Investigator_{i}_First_Name",
            f"Principal_Investigator_{i}_Middle_Name",
            f"Principal_Investigator_{i}_Last_Name",
        ]
    cols += [
        "Submitting_Applicable_Manufacturer_or_Applicable_GPO_Name",
        "Applicable_Manufacturer_or_Applicable_GPO_Making_Payment_ID",
        "Applicable_Manufacturer_or_Applicable_GPO_Making_Payment_Name",
        "Applicable_Manufacturer_or_Applicable_GPO_Making_Payment_State",
        "Applicable_Manufacturer_or_Applicable_GPO_Making_Payment_Country",
        "Related_Product_Indicator",
    ]
    for i in range(1, 6):
        cols += [
            f"Covered_or_Noncovered_Indicator_{i}",
            f"Indicate_Drug_or_Biological_or_Device_or_Medical_Supply_{i}",
            f"Product_Category_or_Therapeutic_Area_{i}",
            f"Name_of_Drug_or_Biological_or_Device_or_Medical_Supply_{i}",
            f"Associated_Drug_or_Biological_NDC_{i}",
            f"Associated_Device_or_Medical_Supply_PDI_{i}",
        ]
    cols += [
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
    return cols


def row(
    rid: str,
    year: int,
    amount: str,
    slots: list[tuple],
    nct: str = "",
    study: str = "Study A",
    ccn: str = "",
    preclinical: str = "No",
    hospital_id: str = "99",
) -> dict:
    r = dict.fromkeys(header(), "")
    r.update(
        {
            "Change_Type": "NEW",
            "Covered_Recipient_Type": "Covered Recipient Teaching Hospital"
            if ccn
            else "Non-covered Recipient Entity",
            "Noncovered_Recipient_Entity_Name": f"{FAKE_LAST} MD PA",
            "Teaching_Hospital_CCN": ccn,
            "Teaching_Hospital_ID": hospital_id if ccn else "",
            "Teaching_Hospital_Name": "Test University Hospital" if ccn else "",
            "Covered_Recipient_NPI": FAKE_NPI,
            "Covered_Recipient_First_Name": "Zzfakefirst",
            "Covered_Recipient_Last_Name": FAKE_LAST,
            "Recipient_Primary_Business_Street_Address_Line1": "1 Fake St",
            "Principal_Investigator_1_NPI": FAKE_PI_NPI,
            "Principal_Investigator_1_First_Name": FAKE_PI_FIRST,
            "Principal_Investigator_1_Last_Name": FAKE_LAST,
            "Submitting_Applicable_Manufacturer_or_Applicable_GPO_Name": "Acme Devices Inc",
            "Applicable_Manufacturer_or_Applicable_GPO_Making_Payment_ID": "100000000001",
            "Applicable_Manufacturer_or_Applicable_GPO_Making_Payment_Name": "ACME DEVICES INC",
            "Applicable_Manufacturer_or_Applicable_GPO_Making_Payment_State": "MN",
            "Applicable_Manufacturer_or_Applicable_GPO_Making_Payment_Country": "United States",
            "Related_Product_Indicator": "Yes",
            "Total_Amount_of_Payment_USDollars": amount,
            "Date_of_Payment": f"03/15/{year}",
            "Form_of_Payment_or_Transfer_of_Value": "Cash or cash equivalent",
            "Preclinical_Research_Indicator": preclinical,
            "Delay_in_Publication_Indicator": "No",
            "Name_of_Study": study,
            "Dispute_Status_for_Publication": "No",
            "Record_ID": rid,
            "Program_Year": str(year),
            "Payment_Publication_Date": "06/30/2026",
            "ClinicalTrials_Gov_Identifier": nct,
            "Context_of_Research": "contact pi at fake.person@example.org",
        }
    )
    for i, (typ, name, pdi) in enumerate(slots, start=1):
        r[f"Covered_or_Noncovered_Indicator_{i}"] = "Covered"
        r[f"Indicate_Drug_or_Biological_or_Device_or_Medical_Supply_{i}"] = typ
        r[f"Product_Category_or_Therapeutic_Area_{i}"] = "Cardiology/Vascular  Diseases"
        r[f"Name_of_Drug_or_Biological_or_Device_or_Medical_Supply_{i}"] = name
        r[f"Associated_Device_or_Medical_Supply_PDI_{i}"] = pdi
    return r


GTIN_OK = "00643169845749"  # valid check digit
GTIN12 = "859019006417"  # GTIN-12 written without leading zeros; padded -> 00859019006417 (check below)
HIBCC = "M32803140060"
EXCEL = "8.02527E+11"


def rows_2023() -> list[dict]:
    return [
        row("1000000001", 2023, "1500.00", [("Device", "Pacer X", GTIN_OK)], nct="NCT01234567", ccn="330101"),
        row(
            "1000000002",
            2023,
            "250.50",
            [("Device", "Pacer X", GTIN_OK), ("Medical Supply", "Lead Y", EXCEL)],
            nct="nct01234567 ",
        ),
        row("1000000003", 2023, "99.99", [("Drug", "Pill Z", "")]),  # drug only: dropped
        row(
            "1000000004",
            2023,
            "10.00",
            [("Device", "Clinical Trial Product", "")],
            nct="CIMRD003369",
            preclinical="Yes",
        ),
    ]


def rows_2024() -> list[dict]:
    return [
        row(
            "1000000101",
            2024,
            "2000.00",
            [("Device", "Scanner Q", HIBCC), ("Device", "Pump R", GTIN12)],
            study=STUDY_WITH_PI,
        ),
        # same hospital, a new CMS hospital id for the new program year (all ids are kept)
        row(
            "1000000102",
            2024,
            "5.00",
            [("Device", "Bad Digit", "00643169845748")],
            ccn="330101",
            hospital_id="98",
            study=STUDY_INITIAL,
        ),
    ]


def write_csv(path: Path, rows: list[dict]) -> None:
    with open(path, "w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=header())
        w.writeheader()
        w.writerows(rows)


@pytest.fixture
def op_env(tmp_path, monkeypatch):
    """Fixture world: CSVs + profiles + metastore JSON + GUDID/CT resolution fixtures."""
    for k, v in build_world(tmp_path).items():
        monkeypatch.setenv(k, v)
    return tmp_path


def build_world(tmp_path: Path) -> dict[str, str]:
    """Write the fixture world under tmp_path; return the environment variables that point at it."""
    data = tmp_path / "upstream"
    data.mkdir()
    write_csv(data / "OP_DTL_RSRCH_PGYR2023_TEST.csv", rows_2023())
    write_csv(data / "OP_DTL_RSRCH_PGYR2024_TEST.csv", rows_2024())
    (data / "RPTG_ORG.csv").write_text(
        "AMGPO_Making_Payment_ID,AMGPO_Making_Payment_Name,AMGPO_Making_Payment_State,AMGPO_Making_Payment_Country,"
        "AMGPO_Making_Payment_Alternate_Name1,AMGPO_Making_Payment_Alternate_Name2,AMGPO_Making_Payment_Alternate_Name3,"
        "AMGPO_Making_Payment_Alternate_Name4,AMGPO_Making_Payment_Alternate_Name5\n"
        "100000000001,Acme Devices Inc.,MN,United States,ACME DEVICES INC,,,,\n"
    )
    (data / "TH.csv").write_text(
        "Teaching_Hospital_CCN,Teaching_Hospital_NAME,Teaching_Hospital_ADDRESS1,Teaching_Hospital_ADDRESS2,"
        "Teaching_Hospital_CITY,Teaching_Hospital_STATE,Teaching_Hospital_ZIP_CODE\n"
        "330101,TEST UNIVERSITY HOSPITAL,1 Hospital Way,,Hempstead,NY,11549\n"
    )

    def item(ident, title, fname, modified="2026-06-30"):
        return {
            "identifier": ident,
            "title": title,
            "modified": modified,
            "distribution": [{"downloadURL": f"file://{data / fname}"}],
        }

    meta = [
        item("id-2023", "2023 Research Payment Data", "OP_DTL_RSRCH_PGYR2023_TEST.csv"),
        item("id-2024", "2024 Research Payment Data", "OP_DTL_RSRCH_PGYR2024_TEST.csv"),
        item("id-2019", "2019 Research Payment Data", "OP_DTL_RSRCH_PGYR2023_TEST.csv"),  # < 2021: ignored
        item(
            "id-gen", "2023 General Payment Data", "OP_DTL_RSRCH_PGYR2023_TEST.csv"
        ),  # not research: ignored
        item("id-rpt", "Reporting entity profile information", "RPTG_ORG.csv"),
        item("id-th", "Teaching Hospital profile information", "TH.csv"),
    ]
    (tmp_path / "metastore.json").write_text(json.dumps(meta))
    mdkg = "https://bmedesign.org/medical-device-kg/id/"
    gudid = {
        GTIN_OK: {
            "checked_at": "2026-12-08T00:00:00Z",
            "hits": [
                {
                    "udi": f"{mdkg}udi-identifier/gs1/{GTIN_OK}",
                    "agency": "GS1",
                    "device": f"{mdkg}udi/dev-1",
                    "product_code": f"{mdkg}product-code/dxy",
                },
                {
                    "udi": f"{mdkg}udi-identifier/gs1/{GTIN_OK}",
                    "agency": "GS1",
                    "device": f"{mdkg}udi/dev-1",
                    "product_code": f"{mdkg}product-code/lwp",
                },
            ],
        },
        HIBCC: {
            "checked_at": "2026-12-08T00:00:00Z",
            "hits": [
                {
                    "udi": f"{mdkg}udi-identifier/hibcc/{HIBCC.lower()}",
                    "agency": "HIBCC",
                    "device": f"{mdkg}udi/dev-2",
                    "product_code": f"{mdkg}product-code/lln",
                },
                {  # a second GUDID device record sharing this DI (ex:hasIdentifier), another code
                    "udi": f"{mdkg}udi-identifier/hibcc/{HIBCC.lower()}",
                    "agency": "HIBCC",
                    "device": f"{mdkg}udi/dev-3",
                    "product_code": f"{mdkg}product-code/mqb",
                },
            ],
        },
    }
    (tmp_path / "gudid.json").write_text(json.dumps(gudid))
    frink: dict[str, list] = {}  # what FRINK says, for validate.py's independent re-check (no network)
    for v in gudid.values():
        for h in v["hits"]:
            frink.setdefault(h["udi"], []).append(h["product_code"])
    (tmp_path / "frink.json").write_text(json.dumps(frink))
    ct = {
        "NCT01234567": {
            "checked_at": "2026-12-08T00:00:00Z",
            "in_ct": True,
            "refs": [{"pmid": "12345678", "type": "RESULT"}, {"pmid": "23456789", "type": "BACKGROUND"}],
        }
    }
    (tmp_path / "ct.json").write_text(json.dumps(ct))
    # min_rows floors for the tiny fixture world; exact values are computed from its raw CSVs by validate.py
    exp = json.loads((SRC / "queries" / "expected.json").read_text())
    for e in exp.values():
        if isinstance(e, dict):
            e["min_rows"] = 0
    (tmp_path / "expected.json").write_text(json.dumps(exp))
    return {
        "OP_METASTORE": str(tmp_path / "metastore.json"),
        "OP_GUDID_FIXTURE": str(tmp_path / "gudid.json"),
        "OP_CT_FIXTURE": str(tmp_path / "ct.json"),
        "OP_VALIDATE_OFFLINE": "1",
        "OP_FRINK_FIXTURE": str(tmp_path / "frink.json"),
        "DRKG_JVM_ARGS": "-Xmx512m",
        "OP_MIN_RESOLUTION": "0.5",  # fixture: 2 of 3 usable PDIs are in the GUDID fixture
        "OP_MIN_MENTION_RESOLUTION": "0.5",
        "OP_MIN_PAYMENTS_WITH_CODE": "0.3",
        "OP_MIN_NCT_IN_CT": "0.5",
        "OP_EXPECTED": str(tmp_path / "expected.json"),
    }
