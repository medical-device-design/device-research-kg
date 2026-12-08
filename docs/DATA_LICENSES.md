# Data licences (per source)

The repository contains code only. Data produced by the pipelines stays on the VM
(`/srv/medical-device-kg/work/device-research-kg/`) and is **not** uploaded to lakeFS or FRINK
until the PI approves.

| Key | Source | Terms | Graph licence we intend | Publish to FRINK? |
|---|---|---|---|---|
| `open_payments` | CMS Open Payments (research payments, PY2021–2025) | US federal public data (public domain) | CC0 | After PI approval |
| `hc_incidents` | Health Canada Medical Device Incident extract | Health Canada terms ask users to "appropriately reference" the source; redistribution of a derived graph not yet cleared | Attribution required; **local testing only** | **No** — hold until Raham / PI approve |
| `device_cyber` | CISA ICS medical advisories (CSAF), NVD CVE API | US federal public data (public domain) | CC0 | After PI approval |
| `device_cyber` | MITRE CWE catalog | Free use with attribution to MITRE | CC0 for our triples + CWE attribution in `void.ttl` | After PI approval |
| `device-hub` | Summaries computed from the above + existing FDA/PubMed KG | Inherits the most restrictive input (HC attribution) | Mixed | After PI approval |

Existing graphs we only **reference** (never copy): medical-device-kg (FRINK, CC0), clinical-trials-kg,
pubmed-kg.
