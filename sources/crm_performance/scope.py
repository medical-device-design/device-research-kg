"""Which editions are parsed into the graph (the fetcher downloads every edition it finds).

Decided from the EDA (eda/EDA.md §2): see DECISIONS.md D1.
"""

from __future__ import annotations

FIRST_IN_SCOPE = (2017, 2)


def in_scope(year: int, number: int) -> bool:
    return (int(year), int(number)) >= FIRST_IN_SCOPE
