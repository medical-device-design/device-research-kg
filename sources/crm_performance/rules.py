"""Where the reviewed rule files live: adjudications.csv, source_anomalies.csv, label_corrections.csv.

They sit next to this module. The tests point ``CRM_RULES_DIR`` at the synthetic fixture's own rules
(tests/crm_performance/fixtures/edition_2026_1/rules), because the fixture's pages are not the report's.
"""

from __future__ import annotations

import os
from pathlib import Path

HERE = Path(__file__).resolve().parent


def path(name: str) -> Path:
    return Path(os.environ.get("CRM_RULES_DIR") or HERE) / name
