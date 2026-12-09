"""Fetch the Health Canada Medical Device Incident extract (+ the FDA product-code list from FRINK).

full   : download extract.zip, unpack, snapshot FDA product codes from FRINK.
update : HEAD the zip first; if Last-Modified and ETag equal the committed cursor -> exit 3 (nothing
         new). Otherwise download; if the extract folder date and sha256 are unchanged -> exit 3.
         The extract is a full snapshot, so a changed extract triggers a complete rebuild (D21).

Cursor: {"url", "last_modified", "etag", "extract_folder_date", "sha256"}.
Writes <raw-dir>/fetch_info.json (used by transform for provenance timestamps).
"""

from __future__ import annotations

import json
import os
import re
import shutil
import sys
import zipfile
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common_args import EXIT_NOTHING_NEW, EXIT_OK, parse_args  # noqa: E402

from common.http import download, make_session  # noqa: E402
from common.manifest import Manifest, read_cursor, write_json_atomic, write_pending_cursor  # noqa: E402
from common.sparql import FRINK_MDKG  # noqa: E402

URL = os.environ.get("HC_MDI_URL", "https://hpr-rps.hres.ca/files/extract.zip")
# Overridable so the update-path tests can serve both downloads from a local server (checks/update_path.py)
FRINK_URL = os.environ.get("HC_FRINK_URL", FRINK_MDKG)
EXPECTED = {
    "INCIDENT.dsv",
    "INCIDENT_DEVICE.dsv",
    "INCIDENT_COMPANY.dsv",
    "INCIDENT_PATIENT_DEVICE_CODE.dsv",
    "PATIENT_DEVICE_CODE_TABLE.dsv",
    "PREF_NAME_CODE_TABLE.dsv",
}
FOLDER_RX = re.compile(r"^(\d{4}-\d{2}-\d{2}) extract/?$")
FDA_CODES_QUERY = """PREFIX ex: <https://bmedesign.org/medical-device-kg/ns/>
PREFIX rdfs: <http://www.w3.org/2000/01/rdf-schema#>
PREFIX skos: <http://www.w3.org/2004/02/skos/core#>
SELECT ?pc ?code ?label ?spec ?reg ?cls (GROUP_CONCAT(DISTINCT ?alt; separator=" || ") AS ?alts) WHERE {
  ?pc a ex:ProductCode ; ex:productCode ?code .
  OPTIONAL { ?pc rdfs:label ?label } OPTIONAL { ?pc ex:medicalSpecialtyDescription ?spec }
  OPTIONAL { ?pc ex:hasRegulationNumber ?reg } OPTIONAL { ?pc ex:deviceClass ?cls }
  OPTIONAL { ?pc skos:altLabel ?alt }
} GROUP BY ?pc ?code ?label ?spec ?reg ?cls"""


def safe_unzip(zip_path: Path, dest: Path) -> str:
    """Unpack only the expected flat files from the single '<date> extract/' folder. Returns the date."""
    dest.mkdir(parents=True, exist_ok=True)
    folder_date = None
    with zipfile.ZipFile(zip_path) as z:
        for info in z.infolist():
            name = info.filename
            if info.is_dir():
                m = FOLDER_RX.match(name)
                if m:
                    folder_date = m.group(1)
                continue
            parent, _, base = name.rpartition("/")
            m = FOLDER_RX.match(parent + "/")
            if not m or "/" in base or base.startswith(".") or ".." in name:
                raise ValueError(f"unexpected member in extract.zip: {name!r}")
            folder_date = folder_date or m.group(1)
            if not (base.endswith(".dsv") or base.endswith(".pdf")):
                raise ValueError(f"unexpected file type in extract.zip: {name!r}")
            with z.open(info) as src, open(dest / base, "wb") as out:
                shutil.copyfileobj(src, out)
    missing = EXPECTED - {p.name for p in dest.iterdir()}
    if missing:
        raise ValueError(f"extract.zip lacks {sorted(missing)}")
    if not folder_date:
        raise ValueError("could not find the '<YYYY-MM-DD> extract/' folder in extract.zip")
    return folder_date


def fetch_fda_codes(dest: Path) -> int:
    """Snapshot FDA product codes (label, specialty, regulation) from FRINK as SPARQL TSV."""
    s = make_session(min_interval=2.5, timeout=300)
    r = s.post(FRINK_URL, data={"query": FDA_CODES_QUERY}, headers={"Accept": "text/tab-separated-values"})
    r.raise_for_status()
    # FRINK sends TSV without a charset, so requests would fall back to ISO-8859-1 and garble
    # non-ASCII labels; SPARQL results are UTF-8 by spec.
    text = r.content.decode("utf-8")
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_text(text, encoding="utf-8")
    return text.count("\n") - 1


def main() -> int:
    a = parse_args(__doc__)
    m = Manifest(a.run_dir, source="hc_incidents", mode=a.mode)
    before = read_cursor(a.source_dir) if a.mode == "update" else None
    session = make_session(min_interval=1.0, timeout=600)
    head = session.head(URL, allow_redirects=True)
    head.raise_for_status()
    lm, etag = head.headers.get("Last-Modified"), head.headers.get("ETag")
    if before and lm and etag and before.get("last_modified") == lm and before.get("etag") == etag:
        print(f"hc_incidents: unchanged (Last-Modified {lm}, ETag {etag})")
        m.set_cursor(before=before, after=before)
        m.step("fetch", "nothing_new", reason="headers unchanged")
        m.save()
        return EXIT_NOTHING_NEW

    retrieved_at = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    zip_path = a.raw_dir / "extract.zip"
    info = download(session, URL, zip_path)
    sha = m.add_input(zip_path, url=URL, last_modified=lm, etag=etag)["sha256"]
    folder_date = safe_unzip(zip_path, a.raw_dir / "extract")
    if before and before.get("sha256") == sha and before.get("extract_folder_date") == folder_date:
        print("hc_incidents: same extract content despite new headers")
        m.set_cursor(before=before, after=before)
        m.step("fetch", "nothing_new", reason="sha256 unchanged")
        m.save()
        return EXIT_NOTHING_NEW
    for f in sorted((a.raw_dir / "extract").iterdir()):
        m.add_input(f, url=f"{URL}#{f.name}")

    fda_path = a.raw_dir / "frink" / "product_codes.tsv"
    n_fda = fetch_fda_codes(fda_path)
    m.add_input(fda_path, url=FRINK_URL, rows=n_fda)

    cursor = {
        "url": URL,
        "last_modified": lm,
        "etag": etag,
        "extract_folder_date": folder_date,
        "sha256": sha,
    }
    write_json_atomic(
        a.raw_dir / "fetch_info.json",
        {
            **cursor,
            "retrieved_at": retrieved_at,
            "fda_codes": n_fda,
            "download": {k: str(v) for k, v in info.items()},
        },
    )
    m.set_count("fda_product_codes", n_fda)
    m.set_cursor(before=before or {}, after=cursor)
    write_pending_cursor(a.source_dir, cursor)
    m.step("fetch", "ok", extract_folder_date=folder_date)
    m.save()
    print(json.dumps(cursor))
    return EXIT_OK


if __name__ == "__main__":
    sys.exit(main())
