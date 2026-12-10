"""device_cyber D28: one cut-off for product -> product-code candidate links everywhere a count or list is
derived from them. The source's category_year (sources/device_cyber/transform.py CATEGORY_YEAR_MIN_CONFIDENCE)
is the reference; the hub's precomputed cyber_links, the hub query template and the source's competency
queries must filter the same way: score >= cut-off or accepted, and never rejected.

Passing tells us the hub pages, the question templates and category_year count the same set of links.
It does not tell us the cut-off is right (that is the review's job, D28) or that a rebuilt hub.sqlite exists."""

from __future__ import annotations

import re
from decimal import Decimal
from pathlib import Path

from hub import details

ROOT = Path(__file__).resolve().parents[2]
SRC = ROOT / "sources" / "device_cyber"
FILTER = re.compile(r'FILTER\(\(\?(\w+) >= ([0-9.]+) \|\| \?(\w+) = "accepted"\) && \?\3 != "rejected"')


def source_cutoff() -> Decimal:
    m = re.search(
        r'^CATEGORY_YEAR_MIN_CONFIDENCE = Decimal\("([0-9.]+)"\)', (SRC / "transform.py").read_text(), re.M
    )
    assert m, "transform.py must define CATEGORY_YEAR_MIN_CONFIDENCE as a Decimal literal"
    return Decimal(m.group(1))


def test_cutoff_is_050():
    assert source_cutoff() == Decimal("0.50")


def test_hub_cutoff_equals_the_source_cutoff():
    assert Decimal(str(details.CYBER_MIN_CONFIDENCE)) == source_cutoff()


def _filters(text: str) -> list[Decimal]:
    return [Decimal(m.group(2)) for m in FILTER.finditer(text)]


def test_every_link_filter_uses_the_cutoff_accepted_and_rejected():
    texts = {
        "hub/details.py Q_CYBER_LINKS": details.Q_CYBER_LINKS,
        "hub/queries/cyber_advisories_for_code.rq": (
            ROOT / "hub/queries/cyber_advisories_for_code.rq"
        ).read_text(),
        **{
            f"sources/device_cyber/queries/{n}": (SRC / "queries" / n).read_text()
            for n in (
                "q01_infusion_pump_vulns_and_fixes.rq",
                "q04_product_codes_cyber_and_recalls.rq",
                "q18_product_code_year.rq",
            )
        },  # fmt: skip
    }
    cut = source_cutoff()
    for name, text in texts.items():
        found = _filters(text)
        assert found and all(f == cut for f in found), f"{name}: {found} (expected {cut})"
        assert "0.25" not in text, f"{name} still mentions the old 0.25 cut-off"


def test_filter_pattern_rejects_the_old_form():
    # the check above must fail on the pre-D28 filter (fails on: old cut-off, no accepted clause)
    assert _filters('FILTER(?c >= 0.25 && ?st != "rejected")') == []
    assert _filters('FILTER((?c >= 0.25 || ?st = "accepted") && ?st != "rejected")') == [Decimal("0.25")]


def test_code_page_template_reads_the_constant():
    html = (ROOT / "hub/web/templates/code.html").read_text()
    assert "CYBER_MIN_CONFIDENCE" in html and "0.25" not in html


def _export_audit():
    import importlib.util
    import sys

    audit = ROOT / "eval" / "audit"
    sys.path.insert(0, str(audit))
    try:
        spec = importlib.util.spec_from_file_location("export_audit_cut", audit / "export_audit.py")
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        return mod
    finally:
        sys.path.remove(str(audit))


def test_export_audit_counts_the_same_links_as_category_year(tmp_path):
    """eval/audit/export_audit.py recomputes category_year from the graph; it must filter with the transform's
    cut-off, read from transform.py, not a copied literal (fails on: the pre-D28 0.25 literal)."""
    ea = _export_audit()
    assert ea.cyber_min_confidence() == source_cutoff()
    assert _filters(ea.cyber_query()) == [source_cutoff()]
    other = tmp_path / "transform.py"
    other.write_text('CATEGORY_YEAR_MIN_CONFIDENCE = Decimal("0.70")\n')
    assert _filters(ea.cyber_query(other)) == [Decimal("0.70")]  # follows the transform, whatever its value
