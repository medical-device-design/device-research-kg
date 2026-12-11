"""Assemble the product code x year table from per-measure frames (pure pandas; no network).

Zero vs missing (handoff rule, spec §4):
* a cell is ``0`` only when the source covers that product code in that year and saw nothing;
* a cell is ``<NA>`` (empty in CSV, null in Parquet, absent in RDF) when the source does not cover it
  (year outside the source's window, or the code is not linked by that source).
Every measure group has a boolean ``cov_<group>`` column saying which of the two applies.

A third case exists for measures that are not counts (a ratio, a maximum, a top-N label): in a covered year
with nothing to measure, the value is **undefined**, not 0. Such measures carry ``blank_ok`` and keep the
source's blank (empty in CSV, null in Parquet, no RDF triple) instead of being filled with 0.
"""

from __future__ import annotations

from dataclasses import dataclass, field

import pandas as pd

from hub.category_year import fda

FIRST_YEAR = 1976
LAST_YEAR = fda.PARTIAL_YEAR
KEYS = ["product_code", "year"]


@dataclass
class Measure:
    """One column: where it comes from and what it means (rendered into README + RDF)."""

    column: str
    group: str  # coverage group -> cov_<group>
    label: str
    source: str
    description: str
    query: str = ""  # SPARQL constant name in hub.category_year.fda, if any
    blank_ok: bool = False  # covered cells may be blank: value undefined there (ratio, maximum, label)


@dataclass
class Group:
    """A coverage group: the measures that share one window and one code set."""

    name: str
    label: str
    years: tuple[int, int]
    codes: set[str] | None  # None = every product code in the table
    frame: pd.DataFrame  # columns: product_code, year, <measure columns>
    measures: list[Measure] = field(default_factory=list)


FDA_MEASURES = [
    Measure(
        "fda_mdr_reports",
        "mdr",
        "FDA adverse-event (MDR) reports",
        "FRINK TPLC/MDRStatistic",
        "MDR reports received by FDA for this product code in this year (openFDA device/event, "
        "aggregated by FDA TPLC). Passive surveillance: not a failure rate, causation not established.",
        "Q_MDR",
    ),
    Measure(
        "fda_mdr_deaths",
        "mdr",
        "MDR reports: death",
        "FRINK TPLC/MDRStatistic",
        "MDR reports with event type death.",
        "Q_MDR",
    ),
    Measure(
        "fda_mdr_injuries",
        "mdr",
        "MDR reports: injury",
        "FRINK TPLC/MDRStatistic",
        "MDR reports with event type injury.",
        "Q_MDR",
    ),
    Measure(
        "fda_mdr_malfunctions",
        "mdr",
        "MDR reports: malfunction",
        "FRINK TPLC/MDRStatistic",
        "MDR reports with event type malfunction.",
        "Q_MDR",
    ),
    Measure(
        "fda_mdr_other",
        "mdr",
        "MDR reports: other/unknown",
        "FRINK TPLC/MDRStatistic",
        "MDR reports with another or no event type.",
        "Q_MDR",
    ),
    Measure(
        "fda_510k_decisions",
        "k510",
        "510(k)/De Novo decisions",
        "FRINK K510Record",
        "510(k) and De Novo records with a decision date in this year (all decision codes).",
        "Q_K510",
    ),
    Measure(
        "fda_denovo_decisions",
        "k510",
        "De Novo decisions",
        "FRINK K510Record",
        "Subset of the above whose number starts with DEN.",
        "Q_K510",
    ),
    Measure(
        "fda_pma_originals",
        "pma",
        "PMA original decisions",
        "FRINK PMARecord",
        "Original PMA applications decided in this year.",
        "Q_PMA",
    ),
    Measure(
        "fda_pma_supplements",
        "pma",
        "PMA supplement decisions",
        "FRINK PMARecord",
        "PMA supplements decided in this year (design, labeling, manufacturing changes...).",
        "Q_PMA",
    ),
    Measure(
        "fda_recalls",
        "recall",
        "FDA recalls",
        "FRINK RecallRecord",
        "Recall records (one per recalled product) initiated in this year.",
        "Q_RECALL",
    ),
    Measure(
        "fda_recalls_class1",
        "recall",
        "FDA Class I recalls",
        "FRINK RecallRecord",
        "Recall records classified Class I (reasonable probability of serious harm or death).",
        "Q_RECALL",
    ),
]
PAPER_MEASURES = [
    Measure(
        "papers_candidate_strong",
        "papers",
        "Papers (candidate link, strong)",
        "legacy :3031 pmx",
        "In-vitro PubMed papers published this year whose abstract names this product code's device "
        "(text match, level 'strong'). CANDIDATE links, not verified; only the 68,845-paper in-vitro slice.",
        "Q_PAPER_CANDIDATES",
    ),
    Measure(
        "papers_candidate_weak",
        "papers",
        "Papers (candidate link, weak)",
        "legacy :3031 pmx",
        "As above, level 'weak' (partial name coverage). Treat as leads, not facts.",
        "Q_PAPER_CANDIDATES",
    ),
]


def fda_groups(mdr, tplc_codes, k510, pma, recalls, papers) -> tuple[list[Group], dict]:
    """Turn the raw FDA frames (from ``fda.fetch_*``) into coverage groups. Returns (groups, dropped)."""
    dropped = {}
    m, dropped["mdr"] = fda.in_window(mdr, "mdr")
    m = m.rename(
        columns={
            "code": "product_code",
            "reports": "fda_mdr_reports",
            "deaths": "fda_mdr_deaths",
            "injuries": "fda_mdr_injuries",
            "malfunctions": "fda_mdr_malfunctions",
            "other": "fda_mdr_other",
        }
    )
    k, dropped["k510"] = fda.in_window(k510, "k510")
    k = k.rename(
        columns={"code": "product_code", "n": "fda_510k_decisions", "denovo": "fda_denovo_decisions"}
    )
    p, dropped["pma"] = fda.in_window(pma, "pma")
    p = p.rename(
        columns={
            "code": "product_code",
            "originals": "fda_pma_originals",
            "supplements": "fda_pma_supplements",
        }
    )
    r, dropped["recall"] = fda.in_window(recalls, "recall")
    r = r.rename(columns={"code": "product_code", "n": "fda_recalls", "class1": "fda_recalls_class1"})

    pp = papers.copy()
    pp["year"] = pd.to_numeric(pp["year"], errors="coerce")
    dropped["papers_no_year"] = int(pp["year"].isna().sum())
    pp = pp.dropna(subset=["year"])
    pp["year"] = pp["year"].astype("int64")
    pw = (
        pp.pivot_table(index=["code", "year"], columns="level", values="n", aggfunc="sum", fill_value=0)
        .reindex(columns=["strong", "weak"], fill_value=0)
        .reset_index()
        .rename(
            columns={
                "code": "product_code",
                "strong": "papers_candidate_strong",
                "weak": "papers_candidate_weak",
            }
        )
    )
    pw.columns.name = None
    pyears = (
        (max(FIRST_YEAR, int(pw["year"].min())), min(LAST_YEAR, int(pw["year"].max())))
        if len(pw)
        else (LAST_YEAR, LAST_YEAR)
    )

    def ms(group):
        return [x for x in FDA_MEASURES + PAPER_MEASURES if x.group == group]

    groups = [
        # MDR: openFDA device/event covers every product code, so a code with no TPLC record had no
        # reports (observed zero) -- codes=None. A 0 may also mean the code did not exist yet.
        Group("mdr", "FDA MDR statistics (TPLC)", fda.COVERAGE["mdr"], None, m, ms("mdr")),
        Group("k510", "FDA 510(k)/De Novo", fda.COVERAGE["k510"], None, k, ms("k510")),
        Group("pma", "FDA PMA", fda.COVERAGE["pma"], None, p, ms("pma")),
        Group("recall", "FDA recalls", fda.COVERAGE["recall"], None, r, ms("recall")),
        Group("papers", "In-vitro PubMed candidates (:3031)", pyears, None, pw, ms("papers")),
    ]
    dropped["tplc_codes"] = len(tplc_codes)
    return groups, dropped


def assemble(codes: list[str], groups: list[Group], first_year: int = FIRST_YEAR, last_year: int = LAST_YEAR):
    """Full grid codes x years; per group: covered cells get value-or-0, uncovered cells <NA>.

    ``blank_ok`` measures keep blanks in covered cells (never 0): a share with no CVEs, a maximum of nothing,
    a top problem when there was none."""
    all_codes = sorted(set(codes) | {c for g in groups if g.codes for c in g.codes})
    grid = pd.MultiIndex.from_product([all_codes, range(first_year, last_year + 1)], names=KEYS)
    out = pd.DataFrame(index=grid)
    years = out.index.get_level_values("year")
    code_idx = out.index.get_level_values("product_code")
    for g in groups:
        cols = [m.column for m in g.measures]
        blank_ok = {m.column for m in g.measures if m.blank_ok}
        f = g.frame.copy()
        f["product_code"] = f["product_code"].astype(str).str.strip().str.upper()
        # min_count=1: a key whose values are all blank stays blank (plain sum() turns it into 0, or "0")
        f = (
            f.groupby(KEYS)[cols].sum(min_count=1)
            if len(f)
            else pd.DataFrame(columns=cols, index=out.index[:0])
        )
        covered = (years >= g.years[0]) & (years <= g.years[1])
        if g.codes is not None:
            covered &= code_idx.isin(sorted(g.codes))
        out[f"cov_{g.name}"] = covered
        aligned = f.reindex(out.index)
        for c in cols:
            vals = aligned[c] if c in aligned else pd.Series(index=out.index, dtype="float64")
            if pd.api.types.is_numeric_dtype(vals) or vals.isna().all():
                col = pd.to_numeric(vals, errors="coerce")
                if c not in blank_ok:
                    col = col.fillna(0)
                if (col.dropna() % 1 == 0).all():
                    col = col.astype("Int64")
                out[c] = col.where(covered, pd.NA)
            else:  # text columns (e.g. top problem labels) stay empty when uncovered
                out[c] = vals.astype("string").where(covered, pd.NA)
    out["partial_year"] = years == fda.PARTIAL_YEAR
    return out.reset_index()


def measures_of(groups: list[Group]) -> list[Measure]:
    return [m for g in groups for m in g.measures]
