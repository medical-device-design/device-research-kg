"""Plug the new sources into the table via their ``out/<run-id>/category_year.csv`` exports.

Contract for a source export (written to the shared notes for Sessions 2-4):
* columns ``product_code`` (3 uppercase letters) and ``year`` (int), then any measures;
* every (code, year) the source COVERS is present, zeros included; a code/year that is absent is
  treated as NOT COVERED (missing), never as zero;
* an optional text column ``coverage`` is copied into the build manifest, not into the table.

Which file: ``$DRKG_ROOT/<key>/latest`` (the last run that passed validation, set by run.sh) ->
``out/<run-id>/category_year.csv``. If no validated run exists yet, the newest
``out/*/category_year.csv`` is used and the build manifest marks it ``validated: false``.
"""

from __future__ import annotations

import re
from pathlib import Path

import pandas as pd

from common.manifest import sha256_file
from hub import config
from hub.category_year.table import Group, Measure

_CODE = re.compile(r"^[A-Z]{3}$")


def locate(key: str, root: Path | None = None) -> tuple[Path | None, bool]:
    """Return (csv path or None, validated?)."""
    src = (root or config.DRKG_ROOT) / key
    latest = src / "latest"
    if latest.exists():
        run_id = latest.resolve().name
        p = src / "out" / run_id / "category_year.csv"
        if p.exists():
            return p, True
    cands = sorted((src / "out").glob("*/category_year.csv"), key=lambda p: p.stat().st_mtime)
    return (cands[-1], False) if cands else (None, False)


def read_export(path: Path, key: str) -> tuple[pd.DataFrame, dict]:
    """Read one export, prefix its measure columns, report rows it had to drop."""
    prefix = config.SOURCE_PREFIX[key]
    df = pd.read_csv(path, dtype={"product_code": str}, keep_default_na=True)
    missing = {"product_code", "year"} - set(df.columns)
    if missing:
        raise ValueError(f"{path}: missing required columns {sorted(missing)}")
    info = {"path": str(path), "sha256": sha256_file(path), "rows_in": int(len(df))}
    if "coverage" in df.columns:
        info["coverage"] = sorted(df["coverage"].dropna().astype(str).unique().tolist())[:5]
        df = df.drop(columns="coverage")
    df["product_code"] = df["product_code"].astype(str).str.strip().str.upper()
    df["year"] = pd.to_numeric(df["year"], errors="coerce")
    bad = ~df["product_code"].str.match(_CODE) | df["year"].isna()
    info["rows_dropped_bad_key"] = int(bad.sum())
    df = df[~bad].copy()
    df["year"] = df["year"].astype("int64")
    for c in df.columns:
        if df[c].dtype == bool or set(df[c].dropna().astype(str).unique()) <= {"True", "False"}:
            if c not in ("product_code", "year") and df[c].notna().any():
                df[c] = df[c].astype(str).map({"True": 1, "False": 0})
    ren = {c: f"{prefix}_{c}" for c in df.columns if c not in ("product_code", "year")}
    df = df.rename(columns=ren)
    info["codes"] = int(df["product_code"].nunique())
    info["years"] = [int(df["year"].min()), int(df["year"].max())] if len(df) else None
    return df, info


def source_group(key: str, root: Path | None = None) -> tuple[Group | None, dict]:
    path, validated = locate(key, root)
    if path is None:
        return None, {"key": key, "status": "no export yet"}
    df, info = read_export(path, key)
    info.update(key=key, validated=validated, status="ok")
    title = config.SOURCE_TITLE[key]
    measures = [
        Measure(
            c,
            config.SOURCE_PREFIX[key],
            c,
            title,
            f"Column `{c.split('_', 1)[1]}` of {key}/category_year.csv",
            # a blank in a covered row means "undefined" (e.g. share or max with no CVEs, no top problem)
            blank_ok=bool(df[c].isna().any()),
        )
        for c in df.columns
        if c not in ("product_code", "year")
    ]
    years = tuple(info["years"]) if info["years"] else (0, 0)
    g = Group(config.SOURCE_PREFIX[key], title, years, set(df["product_code"]), df, measures)
    return g, info
