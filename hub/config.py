"""Hub paths and endpoints (spec §6, §9). Everything can be overridden with environment variables so
tests and laptops can point the hub at fixtures or an SSH tunnel.

* ``DRKG_ROOT``       data root (VM: /srv/medical-device-kg/work/device-research-kg)
* ``HUB_DATA``        the hub build to serve (default ``$DRKG_ROOT/hub/latest``)
* ``HUB_FRINK``       FRINK medical-device-kg endpoint
* ``HUB_LEGACY``      legacy local store (:3031 /mdkg-integrated)
* ``HUB_LOCAL``       test Fuseki pattern with ``{dataset}`` (:3040)
"""

from __future__ import annotations

import os
from pathlib import Path

from common import sparql

DRKG_ROOT = Path(os.environ.get("DRKG_ROOT", "/srv/medical-device-kg/work/device-research-kg"))
HUB_ROOT = Path(os.environ.get("HUB_ROOT", str(DRKG_ROOT / "hub")))
FRINK = os.environ.get("HUB_FRINK", sparql.FRINK_MDKG)
LEGACY = os.environ.get("HUB_LEGACY", sparql.LEGACY_3031)
LOCAL = os.environ.get("HUB_LOCAL", sparql.LOCAL_3040)

# The new sources (spec §2) and the prefix their columns get in the hub table.
SOURCE_PREFIX = {
    "hc_incidents": "ca",
    "open_payments": "op",
    "device_cyber": "cyber",
    "crm_performance": "crm",
}
SOURCE_TITLE = {
    "hc_incidents": "Health Canada Medical Device Incidents",
    "open_payments": "CMS Open Payments (research payments)",
    "device_cyber": "CISA ICS medical advisories + NVD",
    "crm_performance": "Abbott CRM Product Performance Reports",
}

# Sources whose data is not CC0. Their columns in the hub are counts derived from that data, so the hub's
# void.ttl states the restriction instead of CC0 when such a column is present (a PI decision, not hidden).
NON_CC0_SOURCES = {
    "hc_incidents": "Health Canada Medical Devices System incident extract, used under Health Canada's terms of "
    "use (reference the data; not CC0)",
    "crm_performance": "facts (numbers, model numbers, dates) from the Abbott CRM Product Performance Report, "
    "(c) Abbott, each cited to edition and page; not CC0 (pending PI decision)",
}

# Named endpoints the MCP server and templates may use. ``local:<dataset>`` = :3040 dataset.
LOCAL_DATASETS = ("hub", "open_payments", "hc_incidents", "device_cyber", "crm_performance")


def endpoint_url(name: str) -> str:
    """``frink`` | ``legacy`` | ``local:<dataset>`` -> URL. Anything else is refused."""
    if name == "frink":
        return FRINK
    if name == "legacy":
        return LEGACY
    if name.startswith("local:"):
        ds = name.split(":", 1)[1]
        if ds not in LOCAL_DATASETS:
            raise ValueError(f"unknown :3040 dataset {ds!r}; choose one of {', '.join(LOCAL_DATASETS)}")
        return LOCAL.format(dataset=ds)
    raise ValueError(f"unknown endpoint {name!r}; use frink, legacy or local:<dataset>")


ENDPOINT_NAMES = ("frink", "legacy", *(f"local:{d}" for d in LOCAL_DATASETS))


def hub_data_dir() -> Path:
    """The build the web app / MCP server read (``hub/latest`` -> ``hub/out/<run-id>``)."""
    return Path(os.environ.get("HUB_DATA", str(HUB_ROOT / "latest")))


def redact(value):
    """Remove e-mail addresses from text shown or stored by the hub (FDA recall text carries contact
    addresses). Non-strings pass through."""
    from common.rdfio import EMAIL_RE

    if isinstance(value, str) and "@" in value:
        return EMAIL_RE.sub("[e-mail removed]", value)
    return value


def redact_rows(rows: list[dict]) -> list[dict]:
    return [{k: redact(v) for k, v in r.items()} for r in rows]
