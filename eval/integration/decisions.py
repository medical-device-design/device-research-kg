"""Curated source decisions the integration suite reads as DATA from the sources themselves, so its
independent answers follow each source's current rule instead of a copy of it that goes stale:

* ``CYBER_MIN_CONFIDENCE``: device_cyber's ``category_year`` cut-off
  (``sources/device_cyber/transform.py CATEGORY_YEAR_MIN_CONFIDENCE``; 0.25 until device_cyber D28, then 0.50).
  The hub keeps its own copy equal (``hub/details.py CYBER_MIN_CONFIDENCE``, tested there). The value is read
  from the module's source text with ``ast`` instead of importing it: importing transform.py puts
  ``sources/device_cyber`` first on ``sys.path`` and loads its CSAF / FRINK modules as side effects.
* ``FAULT_LABELS``: hc_incidents' device-fault labels in precedence order (``sources/hc_incidents/fault.py
  PRECEDENCE``, D25). New labels (for example a ``falsified_device`` label) are picked up from there: the
  oracle, the hub recount and the questions build their columns and hub predicates from this tuple.

The rule itself (how a cut-off or the precedence is applied) is re-implemented in ``oracle``; only these
values are shared.
"""

from __future__ import annotations

import ast
from decimal import Decimal
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
CYBER_TRANSFORM = REPO / "sources" / "device_cyber" / "transform.py"


def module_constant(path: Path, name: str):
    """Value of a top-level ``NAME = <literal or Decimal("...")>`` assignment in a Python file."""
    tree = ast.parse(Path(path).read_text(encoding="utf-8"))
    for node in tree.body:
        targets = (
            node.targets
            if isinstance(node, ast.Assign)
            else [node.target]
            if isinstance(node, ast.AnnAssign) and node.value is not None
            else []
        )
        if not any(isinstance(t, ast.Name) and t.id == name for t in targets):
            continue
        v = node.value
        if isinstance(v, ast.Call) and getattr(v.func, "id", "") == "Decimal" and len(v.args) == 1:
            return Decimal(str(ast.literal_eval(v.args[0])))
        return ast.literal_eval(v)
    raise LookupError(f"{name} not found in {path}")


def cyber_min_confidence(transform: Path = CYBER_TRANSFORM) -> Decimal:
    """device_cyber's category_year cut-off as written in ``transform.py`` (no copy kept here)."""
    return Decimal(str(module_constant(transform, "CATEGORY_YEAR_MIN_CONFIDENCE")))


CYBER_MIN_CONFIDENCE: Decimal = cyber_min_confidence()


def cyber_link_counts(confidence: Decimal, status: str, cutoff: Decimal | None = None) -> bool:
    """device_cyber's category_year rule (D16, D28): a rejected link never counts; an accepted one always
    does; any other counts when its score reaches the cut-off (default: the source's, ``CYBER_MIN_CONFIDENCE``)."""
    status = (status or "unreviewed").strip().lower()
    if status == "rejected":
        return False
    return status == "accepted" or confidence >= (CYBER_MIN_CONFIDENCE if cutoff is None else cutoff)


def _fault_labels() -> tuple[str, ...]:
    from sources.hc_incidents import fault  # plain module: csv + pandas, no side effects

    return tuple(fault.PRECEDENCE)


FAULT_LABELS: tuple[str, ...] = _fault_labels()


def camel(label: str) -> str:
    """``known_inherent_risk`` -> ``KnownInherentRisk`` (hub column -> RDF predicate local name part)."""
    return "".join(w[:1].upper() + w[1:] for w in label.split("_"))
