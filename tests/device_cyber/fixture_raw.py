"""Tiny synthetic raw folder for device_cyber tests (no network). Shapes follow the real sources:
CISA CSAF 2.0, NVD API 2.0 `cve` objects (cache wrapper), MITRE CWE XML (zipped), CISA KEV, FRINK TSVs."""

from __future__ import annotations

import json
import zipfile
from pathlib import Path


def _adv(aid, title, date, vendor, products, vulns, revisions=None):
    leaves = []
    for pid, pname, ver in products:
        leaves.append(
            {
                "category": "product_name",
                "name": pname,
                "branches": [
                    {
                        "category": "product_version_range",
                        "name": ver,
                        "product": {"name": f"{vendor} {pname}: {ver}", "product_id": pid},
                    }
                ],
            }
        )
    return {
        "document": {
            "category": "csaf_security_advisory",
            "csaf_version": "2.0",
            "title": title,
            "notes": [{"category": "summary", "title": "Risk evaluation", "text": "Could allow access."}],
            "references": [
                {
                    "category": "self",
                    "url": f"https://www.cisa.gov/news-events/ics-medical-advisories/{aid.lower()}",
                }
            ],
            "tracking": {
                "id": aid,
                "initial_release_date": date + "T06:00:00.000000Z",
                "current_release_date": date + "T06:00:00.000000Z",
                "version": "1",
                "revision_history": revisions
                or [{"date": date + "T06:00:00.000000Z", "number": "1", "summary": "Initial Publication"}],
            },
        },
        "product_tree": {"branches": [{"category": "vendor", "name": vendor, "branches": leaves}]},
        "vulnerabilities": vulns,
    }


# real CVSS 3.1 vectors for the fixture scores (validate recomputes the score from the vector)
VECTORS = {
    9.8: "CVSS:3.1/AV:N/AC:L/PR:N/UI:N/S:U/C:H/I:H/A:H",
    9.1: "CVSS:3.1/AV:N/AC:L/PR:N/UI:N/S:U/C:H/I:H/A:N",
    5.3: "CVSS:3.1/AV:N/AC:L/PR:N/UI:N/S:U/C:L/I:N/A:N",
}


def _vuln(cve, cwe, cwe_name, score, pids, rems):
    return {
        "cve": cve,
        "cwe": {"id": cwe, "name": cwe_name},
        "notes": [{"category": "summary", "title": "Vulnerability Summary", "text": f"Summary of {cve}."}],
        "product_status": {"known_affected": pids},
        "scores": [
            {
                "cvss_v3": {
                    "baseScore": score,
                    "baseSeverity": "CRITICAL" if score >= 9 else "HIGH" if score >= 7 else "MEDIUM",
                    "vectorString": VECTORS[score],
                    "version": "3.1",
                },
                "products": pids,
            }
        ],
        "remediations": [
            {"category": c, "details": d, "product_ids": pids, **({"url": u} if u else {})}
            for c, d, u in rems
        ],
    }


ADVISORIES = {
    "2024/icsma-24-001-01.json": _adv(
        "ICSMA-24-001-01",
        "Acme Infusion Pump",
        "2024-01-02",
        "Acme Medical",
        [
            ("CSAFPID-0001", "Acme Infusion Pump 9000", "<=2.1"),
            ("CSAFPID-0002", "Acme Gateway", "vers:all/*"),
        ],
        [
            _vuln(
                "CVE-2024-0001",
                "CWE-798",
                "Use of Hard-coded Credentials",
                9.8,
                ["CSAFPID-0001"],
                [
                    ("vendor_fix", "Update to version 2.2.", "https://acme.example.org/fix"),
                    ("mitigation", "Contact support@acme-medical.com for help.", None),
                ],
            ),
            _vuln(
                "CVE-2024-0002",
                "CWE-319",
                "Cleartext Transmission of Sensitive Information",
                5.3,
                ["CSAFPID-0002"],
                [("mitigation", "Isolate the network.", None)],
            ),
        ],
        revisions=[
            {"date": "2024-01-02T06:00:00Z", "number": "1", "summary": "Initial Publication"},
            {"date": "2024-03-01T06:00:00Z", "number": "2", "summary": "Update A"},
        ],
    ),
    "2025/icsma-25-010-01.json": _adv(
        "ICSMA-25-010-01",
        "Phillips Monitor",
        "2025-01-10",
        "Phillips",  # typo in the source -> curated alias to Philips
        [("CSAFPID-0001", "IntelliWatch Monitor", "1.0")],
        [
            _vuln(
                "CVE-2024-0001",  # same CVE again (shared node)
                "CWE-798",
                "Use of Hard-coded Credentials",
                9.1,
                ["CSAFPID-0001"],
                [("mitigation", "Restrict access.", None)],
            )
        ],
    ),
}

NVD = {
    "CVE-2024-0001": {
        "id": "CVE-2024-0001",
        "published": "2024-01-05T10:00:00.000",
        "lastModified": "2024-02-01T10:00:00.000",
        "vulnStatus": "Analyzed",
        "descriptions": [{"lang": "en", "value": "Hard-coded password in Acme pump."}],
        # as NVD does: the same CWE from two sources, and a retired CWE category (a <Grouping> in CWE 5.0)
        "weaknesses": [
            {"source": "nvd@nist.gov", "description": [{"lang": "en", "value": "CWE-259"}]},
            {
                "source": "cna@acme.example.org",
                "description": [{"lang": "en", "value": "CWE-259"}, {"lang": "en", "value": "CWE-255"}],
            },
        ],  # fmt: skip
        "metrics": {"cvssMetricV31": [{"cvssData": {"baseScore": 9.8}}]},
        "references": [{"url": "https://acme.example.org/advisory", "tags": ["Vendor Advisory"]}],
        "configurations": [
            {
                "nodes": [
                    {
                        "cpeMatch": [
                            {
                                "vulnerable": True,
                                "criteria": "cpe:2.3:o:acme:infusion_pump_9000_firmware:*:*:*:*:*:*:*:*",
                                "versionEndIncluding": "2.1",
                                "matchCriteriaId": "AAAA-1",
                            }
                        ]
                    }
                ]
            }
        ],
    },
    "CVE-2024-0002": {"_not_found": True, "id": "CVE-2024-0002"},
}


# An advisory scored the way CSAF 2.1 / older CISA advisories may be: v4.0 and v2.0 next to v3.1
# (CVE-2026-0101), and a CVE with v4.0 + v2.0 only (CVE-2026-0102, so no v3 maximum). v2.0 scores are
# the v2-guide values of their vectors (validate recomputes them); v4.0 scores are not recomputed (cvss.py).
def _scored(cve, scores, pids):
    v = _vuln(
        cve, "CWE-798", "Use of Hard-coded Credentials", 9.8, pids, [("mitigation", "Restrict access.", None)]
    )
    v["scores"] = [{key: dict(c), "products": pids} for key, c in scores]
    return v


V4 = {
    "version": "4.0",
    "baseScore": 9.3,
    "baseSeverity": "CRITICAL",
    "vectorString": "CVSS:4.0/AV:N/AC:L/AT:N/PR:N/UI:N/VC:H/VI:H/VA:H/SC:N/SI:N/SA:N",
}
V2 = {"version": "2.0", "baseScore": 7.5, "vectorString": "AV:N/AC:L/Au:N/C:P/I:P/A:P"}
V31 = {"version": "3.1", "baseScore": 9.1, "baseSeverity": "CRITICAL", "vectorString": VECTORS[9.1]}
EXTRA_ADVISORY = {
    "2026/icsma-26-050-01.json": _adv(
        "ICSMA-26-050-01",
        "Acme Infusion Pump (multi-version CVSS)",
        "2026-02-19",
        "Acme Medical",
        [("CSAFPID-0001", "Acme Infusion Pump 9000", "<=3.0")],
        [
            _scored("CVE-2026-0101", [("cvss_v3", V31), ("cvss_v4", V4), ("cvss_v2", V2)], ["CSAFPID-0001"]),
            _scored(
                "CVE-2026-0102",
                [
                    (
                        "cvss_v4",
                        {
                            "version": "4.0",
                            "baseScore": 8.7,
                            "baseSeverity": "HIGH",
                            "vectorString": "CVSS:4.0/AV:N/AC:L/AT:N/PR:N/UI:N/VC:H/VI:H/VA:N/SC:N/SI:N/SA:N",
                        },
                    ),
                    (
                        "cvss_v2",
                        {"version": "2.0", "baseScore": 6.5, "vectorString": "(AV:N/AC:L/Au:S/C:P/I:P/A:P)"},
                    ),
                ],
                ["CSAFPID-0001"],
            ),
        ],
    )
}
EXTRA_NVD = {
    cve: {"id": cve, "published": "2026-02-19T10:00:00.000", "lastModified": "2026-02-20T10:00:00.000",
          "vulnStatus": "Analyzed", "descriptions": [{"lang": "en", "value": f"{cve} in Acme pump."}],
          "weaknesses": [{"source": "nvd@nist.gov", "description": [{"lang": "en", "value": "CWE-798"}]}],
          "metrics": {"cvssMetricV31": [{"cvssData": {"baseScore": 9.1}}]}}
    for cve in ("CVE-2026-0101", "CVE-2026-0102")
}  # fmt: skip

CWE_XML = """<?xml version="1.0" encoding="UTF-8"?>
<Weakness_Catalog xmlns="http://cwe.mitre.org/cwe-8" Name="CWE" Version="9.9" Date="2026-01-01">
 <Weaknesses>
  <Weakness ID="284" Name="Improper Access Control" Abstraction="Pillar" Status="Incomplete">
   <Description>Access is not restricted.</Description>
  </Weakness>
  <Weakness ID="1391" Name="Use of Weak Credentials" Abstraction="Class" Status="Incomplete">
   <Description>Weak credentials.</Description>
   <Related_Weaknesses><Related_Weakness Nature="ChildOf" CWE_ID="284" View_ID="1000" Ordinal="Primary"/></Related_Weaknesses>
  </Weakness>
  <Weakness ID="798" Name="Use of Hard-coded Credentials" Abstraction="Base" Status="Draft">
   <Description>Hard-coded credentials.</Description>
   <Related_Weaknesses><Related_Weakness Nature="ChildOf" CWE_ID="1391" View_ID="1000" Ordinal="Primary"/></Related_Weaknesses>
   <Potential_Mitigations><Mitigation><Phase>Architecture and Design</Phase><Description>Store credentials outside the code.</Description></Mitigation></Potential_Mitigations>
  </Weakness>
  <Weakness ID="259" Name="Use of Hard-coded Password" Abstraction="Variant" Status="Draft">
   <Description>Hard-coded password.</Description>
   <Related_Weaknesses><Related_Weakness Nature="ChildOf" CWE_ID="798" View_ID="1000" Ordinal="Primary"/></Related_Weaknesses>
  </Weakness>
  <Weakness ID="319" Name="Cleartext Transmission of Sensitive Information" Abstraction="Base" Status="Draft">
   <Description>Cleartext.</Description>
   <Related_Weaknesses><Related_Weakness Nature="ChildOf" CWE_ID="284" View_ID="1000" Ordinal="Primary"/></Related_Weaknesses>
  </Weakness>
 </Weaknesses>
 <Groupings>
  <Grouping ID="255" Name="Credentials Management Errors" Status="Draft">
   <Summary>Weaknesses in this category are related to the management of credentials.</Summary>
   <Relationships><Has_Member CWE_ID="259" View_ID="699"/></Relationships>
  </Grouping>
 </Groupings>
</Weakness_Catalog>
"""

FRINK = {
    "product_codes.tsv": "code\tlabel\tdevice_class\nFRN\tPump, Infusion\t2\nMHX\tMonitor, Physiological, Patient\t2\nFPA\tSet, Administration, Intravascular\t2\nNSX\t\t\n",
    "companies.tsv": "company\tlabeler\tn\n"
    "ACME MEDICAL, INC.\thttps://bmedesign.org/medical-device-kg/id/labeler/123456789\t5\n"
    "Acme Medical-Dental\thttps://bmedesign.org/medical-device-kg/id/labeler/987654321\t2\n"
    "Philips Medical Systems\thttps://bmedesign.org/medical-device-kg/id/labeler/111111111\t3\n",
    "brands.tsv": "company\tbrand\tcode\tn\n"
    "ACME MEDICAL, INC.\tAcme Infusion Pump 9000\tFRN\t2\n"
    "ACME MEDICAL, INC.\tAcme IV Set\tFPA\t3\n"
    "Philips Medical Systems\tIntelliWatch\tMHX\t3\n",
    "brand_totals.tsv": "company\tbrand\tn\n"
    "ACME MEDICAL, INC.\tAcme Infusion Pump 9000\t2\n"
    "ACME MEDICAL, INC.\tAcme IV Set\t3\n"
    "Philips Medical Systems\tIntelliWatch\t3\n",
    "devices.tsv": "company\tbrand\tdevice\tdi\tcodes\n"
    "ACME MEDICAL, INC.\tAcme Infusion Pump 9000\thttps://bmedesign.org/medical-device-kg/id/udi/00000000-0000-0000-0000-000000000001\thttps://bmedesign.org/medical-device-kg/id/udi-identifier/gs1/00012345678905\tFRN\n"
    "ACME MEDICAL, INC.\tAcme Infusion Pump 9000\thttps://bmedesign.org/medical-device-kg/id/udi/00000000-0000-0000-0000-000000000002\thttps://bmedesign.org/medical-device-kg/id/udi-identifier/gs1/00012345678912\tFRN\n",
    "meta.json": json.dumps({"endpoint": "fixture", "retrieved_at": "2026-12-08T00:00:00Z"}),
}

KEV = {
    "catalogVersion": "fixture",
    "vulnerabilities": [{"cveID": "CVE-2024-0001", "dateAdded": "2024-06-01"}, {"cveID": "CVE-1999-0001"}],
}


def write_raw(root: Path, commit: str = "c0ffee", multi_cvss: bool = False) -> Path:
    """multi_cvss=True adds EXTRA_ADVISORY (CVSS v2.0 / v4.0 scores) and its NVD records."""
    root.mkdir(parents=True, exist_ok=True)
    files = {}
    advisories = {**ADVISORIES, **(EXTRA_ADVISORY if multi_cvss else {})}
    for rel, doc in advisories.items():
        p = root / "csaf" / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps(doc))
        files["csaf_files/OT/white/" + rel] = "blob-" + rel
    (root / "csaf_index.json").write_text(
        json.dumps({"commit": commit, "files": files, "retrieved_at": "2026-12-08T00:00:00.000"})
    )
    (root / "nvd").mkdir(exist_ok=True)
    for cve, rec in {**NVD, **(EXTRA_NVD if multi_cvss else {})}.items():
        (root / "nvd" / f"{cve}.json").write_text(
            json.dumps({"fetched_at": "2026-12-08T00:00:00.000", "cve": rec})
        )
    (root / "cwe").mkdir(exist_ok=True)
    with zipfile.ZipFile(root / "cwe" / "cwec_latest.xml.zip", "w") as z:
        z.writestr("cwec_v9.9.xml", CWE_XML)
    (root / "kev").mkdir(exist_ok=True)
    (root / "kev" / "known_exploited_vulnerabilities.json").write_text(json.dumps(KEV))
    (root / "frink").mkdir(exist_ok=True)
    for name, text in FRINK.items():
        (root / "frink" / name).write_text(text)
    return root
