"""A tiny but complete hub build (table + details + FTS index) for search / web / MCP tests."""

from __future__ import annotations

from pathlib import Path

import pandas as pd
import pytest

FIX = Path(__file__).parent / "fixtures"


def _frames():
    return {
        "product_codes": pd.DataFrame(
            {
                "code": ["DZE", "LZG", "QKQ"],
                "name": [
                    "Implant, Endosseous, Root-Form",
                    "Pump, Infusion, Insulin",
                    "Digital Pathology Software",
                ],
                "device_class": ["2", "2", "2"],
                "review_panel": ["DE", "HO", "PA"],
                "specialty": ["Dental", "General Hospital", "Pathology"],
                "regulation": ["872.3640", "880.5725", "864.3700"],
                "regulation_title": ["Endosseous dental implant", "Infusion pump", "Whole slide imaging"],
                "implant": ["true", "false", "false"],
                "life_sustaining": ["false", "false", "false"],
                "submission_type": ["1", "1", "1"],
            }
        ),
        "tplc_codes": pd.DataFrame({"code": ["DZE", "LZG"]}),
        "mdr": pd.DataFrame(
            {
                "code": ["DZE", "DZE", "LZG"],
                "year": [2023, 2024, 2024],
                "reports": [100, 120, 900],
                "deaths": [0, 1, 7],
                "injuries": [10, 12, 80],
                "malfunctions": [90, 107, 813],
                "other": [0, 0, 0],
            }
        ),
        "k510": pd.DataFrame({"code": ["DZE", "QKQ"], "year": [2024, 2024], "n": [2, 1], "denovo": [0, 1]}),
        "pma": pd.DataFrame(columns=["code", "year", "originals", "supplements"]),
        "recalls": pd.DataFrame({"code": ["DZE"], "year": [2024], "n": [1], "class1": [0]}),
        "papers": pd.DataFrame({"code": ["DZE"], "year": [2020], "level": ["strong"], "n": [1]}),
    }


def _details():
    return {
        "recalls": pd.DataFrame(
            {
                "product_code": ["DZE"],
                "number": ["Z-0001-2024"],
                "date": ["2024-03-01"],
                "cls": ["Class II"],
                "firm": ["Nobel Biocare"],
                "reason": ["Mislabeled implant diameter"],
                "status": ["Ongoing"],
                "url": ["https://example.org/recall"],
            }
        ),
        "clearances": pd.DataFrame(
            {
                "product_code": ["DZE", "QKQ"],
                "number": ["K240001", "DEN200080"],
                "date": ["2024-05-01", "2024-02-01"],
                "device": ["Acme Dental Implant System", "Slide Viewer"],
                "applicant": ["Nobel Biocare AB", "Path Co"],
                "decision": ["Substantially Equivalent", "Granted"],
                "type": ["Traditional", "De Novo"],
            }
        ),
        "pmas": pd.DataFrame(columns=["product_code", "number", "date", "trade", "generic", "applicant"]),
        "devices": pd.DataFrame(
            {
                "product_code": ["DZE", "DZE", "LZG"],
                "brand": ["NobelActive", "Straumann BLX", "Omnipod 5"],
                "company": ["Nobel Biocare AB", "Institut Straumann AG", "Insulet Corporation"],
                "n": ["900", "800", "40"],
            }
        ),
        "problems": pd.DataFrame(
            {
                "product_code": ["DZE", "DZE"],
                "kind": ["device problem", "patient outcome"],
                "label": ["Failure to Osseointegrate", "Pain"],
                "n": ["500", "40"],
            }
        ),
        "papers": pd.DataFrame(
            {
                "product_code": ["DZE"],
                "pmid": ["25581979"],
                "title": ["Titanium dental implant surfaces in vitro"],
                "issued": ["2020-01-01"],
                "level": ["strong"],
                "matched": ["dental implant"],
                "where": ["abstract"],
            }
        ),
        "paper_titles": pd.DataFrame(
            {
                "pmid": ["25581979", "11111111"],
                "title": ["Titanium dental implant surfaces in vitro", "Cell culture plastics"],
                "issued": ["2020-01-01", "2019-01-01"],
            }
        ),
        "source_entities": pd.DataFrame(
            {
                "s": [
                    "https://bmedesign.org/device-cyber-kg/id/vulnerability/CVE-2019-10964",
                    "https://bmedesign.org/device-cyber-kg/id/advisory/ICSMA-19-178-01",
                    "https://bmedesign.org/open-payments-kg/id/study/nct/nct04580160",
                ],
                "type": [
                    "https://bmedesign.org/device-cyber-kg/ns/Vulnerability",
                    "https://bmedesign.org/device-cyber-kg/ns/Advisory",
                    "https://bmedesign.org/open-payments-kg/ns/Study",
                ],
                "label": [
                    "CVE-2019-10964: insulin pump improper access control",
                    "ICSMA-19-178-01: Medtronic MiniMed insulin pumps",
                    "Implant stability registry",
                ],
                "alias": ["CVE-2019-10964", "ICSMA-19-178-01", "NCT04580160"],
                "dataset": ["device_cyber", "device_cyber", "open_payments"],
            }
        ),
        "cyber_links": pd.DataFrame(
            {
                "pc": ["https://bmedesign.org/medical-device-kg/id/product-code/lzg"] * 2,
                "product": ["https://bmedesign.org/device-cyber-kg/id/product/medtronic/minimed_508"] * 2,
                "product_name": ["Medtronic MiniMed 508"] * 2,
                "vendor": ["Medtronic"] * 2,
                "confidence": ["0.5", "0.5"],
                "method": ["brand-overlap", "brand-in-product"],
                "status": ["unreviewed"] * 2,
                "advisory": ["https://bmedesign.org/device-cyber-kg/id/advisory/ICSMA-19-178-01"] * 2,
                "advisory_id": ["ICSMA-19-178-01"] * 2,
                "advisory_title": ["ICSMA-19-178-01: Medtronic MiniMed insulin pumps"] * 2,
                "year": ["2019"] * 2,
            }
        ),
        "cyber_cves": pd.DataFrame(
            {
                "advisory": ["https://bmedesign.org/device-cyber-kg/id/advisory/ICSMA-19-178-01"],
                "cve": ["CVE-2019-10964"],
                "vuln": ["https://bmedesign.org/device-cyber-kg/id/vulnerability/CVE-2019-10964"],
                "severity": ["HIGH"],
                "max_cvss": ["7.1"],
                "kev": ["0"],
                "vendor_fix": ["0"],
            }
        ),
        "op_studies": pd.DataFrame(
            {
                "code": ["DZE"],
                "study": ["https://bmedesign.org/open-payments-kg/id/study/nct/nct04580160"],
                "name": ["Implant stability registry"],
                "nct": ["NCT04580160"],
                "payments": ["12"],
                "usd": ["45000.5"],
                "first": ["2022"],
                "last": ["2024"],
            }
        ),
        "op_manufacturers": pd.DataFrame(
            {
                "code": ["DZE"],
                "mfr": ["https://bmedesign.org/open-payments-kg/id/manufacturer/1"],
                "name": ["Nobel Biocare USA"],
                "payments": ["12"],
                "usd": ["45000.5"],
            }
        ),
        "op_products": pd.DataFrame(
            {
                "code": ["DZE"],
                "product": ["https://bmedesign.org/open-payments-kg/id/product/di/1"],
                "name": ["NobelActive implant"],
                "payments": ["12"],
                "usd": ["45000.5"],
            }
        ),
    }


@pytest.fixture
def details_frames() -> dict:
    return _details()


@pytest.fixture(scope="session")
def hub_dir(tmp_path_factory) -> Path:
    from hub import details
    from hub.category_year import build as cy
    from hub.search import build_index

    root = tmp_path_factory.mktemp("drkg")
    f = _frames()
    df, groups, info = cy.assemble(f, root)
    dim = cy.product_dimension(f["product_codes"], df, {"DZE", "LZG"})
    out = root / "hub" / "out" / "r1"
    cy.write_outputs(df, groups, info, dim, out, "r1", rdf_out=False)
    details.write_sqlite(out / "hub.sqlite", details.tidy(_details()), df, dim)
    build_index.build(out / "hub.sqlite")
    return out
