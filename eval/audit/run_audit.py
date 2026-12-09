"""Independent audit of open_payments, device_cyber and hc_incidents against their live public sources.

    python -I eval/audit/run_audit.py --all            # everything, then the report
    python -I eval/audit/run_audit.py --op --report    # one source + report
    python -I eval/audit/run_audit.py --report         # rebuild the report from saved results

Run on the team VM (needs Fuseki :3040 and the run folders under $DRKG_ROOT). Results go to
``--work-dir`` (default ``$DRKG_ROOT/tmp/independent-audit-work``); the report to
``eval/reports/independent_audit.{md,json}``. Public API responses are cached in the work dir; pass
``--refresh`` to query everything live again. The audit imports nothing from ``sources/`` or ``common/``.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:  # python -I does not add the script folder
    sys.path.insert(0, str(HERE))

import json  # noqa: E402

from auditlib import DEFAULT_SEED, default_work_dir, loaded_runs, log  # noqa: E402

REPO = HERE.parent.parent


def _stamp(work_dir: str, result: str, before: dict) -> None:
    """Record which builds were loaded at the start and end of a run; warn when they differ."""
    after = loaded_runs()
    p = Path(work_dir) / "results" / f"{result}.json"
    if not p.exists():
        return
    d = json.loads(p.read_text())
    d["graph_load"] = {"before": before, "after": after, "changed_during_run": before != after}
    p.write_text(json.dumps(d, indent=1, default=str))
    if before != after:
        log(f"WARNING: a :3040 dataset was reloaded during the {result} run: {before} -> {after}")


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--all", action="store_true", help="every source, the claims check and the report")
    ap.add_argument("--op", action="store_true", help="open_payments vs live CMS API + GUDID")
    ap.add_argument("--cyber", action="store_true", help="device_cyber vs live NVD, KEV and CSAF")
    ap.add_argument("--hc", action="store_true", help="hc_incidents vs a fresh Health Canada extract")
    ap.add_argument("--claims", action="store_true", help="README / EDA / benchmark numbers vs the graphs")
    ap.add_argument("--report", action="store_true", help="write eval/reports/independent_audit.{md,json}")
    ap.add_argument("--work-dir", default=str(default_work_dir()))
    ap.add_argument("--endpoint-base", default="http://localhost:3040")
    ap.add_argument("--seed", type=int, default=DEFAULT_SEED)
    ap.add_argument("--refresh", action="store_true", help="ignore cached API responses")
    ap.add_argument(
        "--skip-privacy-scan", action="store_true", help="open_payments: skip the heavy value scan"
    )
    ap.add_argument("--op-privacy-only", action="store_true", help="open_payments: only the value scan")
    ap.add_argument("--nvd-limit", type=int, default=0, help="audit only the first N CVEs (0 = all)")
    a = ap.parse_args(argv)
    if not any((a.all, a.op, a.cyber, a.hc, a.claims, a.report)):
        ap.error("choose --all or at least one of --op --cyber --hc --claims --report")
    common = ["--work-dir", a.work_dir, "--endpoint-base", a.endpoint_base, "--seed", str(a.seed)]
    if a.refresh:
        common.append("--refresh")
    if a.all or a.op:
        import op_audit

        log("== open_payments")
        extra = (["--skip-privacy-scan"] if a.skip_privacy_scan else []) + (
            ["--privacy-only"] if a.op_privacy_only else []
        )
        before = loaded_runs()
        op_audit.main(common + extra)
        _stamp(a.work_dir, "open_payments_privacy" if a.op_privacy_only else "open_payments", before)
    if a.all or a.cyber:
        import cyber_audit

        log("== device_cyber")
        before = loaded_runs()
        cyber_audit.main(common + ["--nvd-limit", str(a.nvd_limit)])
        _stamp(a.work_dir, "device_cyber", before)
    if a.all or a.hc:
        import hc_audit

        log("== hc_incidents")
        before = loaded_runs()
        hc_audit.main(common)
        _stamp(a.work_dir, "hc_incidents", before)
    if a.all or a.claims:
        import claims_audit

        log("== claims")
        before = loaded_runs()
        claims_audit.main(["--work-dir", a.work_dir, "--endpoint-base", a.endpoint_base, "--repo", str(REPO)])
        _stamp(a.work_dir, "claims", before)
    if a.all or a.report:
        import report

        log("== report")
        report.main(["--work-dir", a.work_dir, "--out-dir", str(REPO / "eval" / "reports")])
    return 0


if __name__ == "__main__":
    sys.exit(main())
