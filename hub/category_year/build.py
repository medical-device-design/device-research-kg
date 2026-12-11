"""Build the product code x year table.

    python -m hub.category_year.build --out-dir <dir> [--raw-dir <dir>] [--run-id <id>] [--no-rdf]

Steps: FDA aggregates from FRINK + paper candidates from :3031 (each saved as CSV in ``--raw-dir`` so a
build can be re-assembled offline with ``--from-raw``) -> new-source exports -> full grid with coverage
flags -> ``category_year.parquet`` + ``.csv`` + ``product_codes.csv`` + RDF summary (``hub-*.nt``,
``ontology.ttl``) + ``category_year.json`` (columns, coverage, inputs, counts).
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import pandas as pd

from common.manifest import new_run_id, utc_now_iso, write_json_atomic
from common.sparql import SparqlClient
from hub import config
from hub.category_year import fda, rdf, sources, table

RAW_FILES = {
    "product_codes": fda.fetch_product_codes,
    "mdr": fda.fetch_mdr,
    "k510": fda.fetch_k510,
    "pma": fda.fetch_pma,
    "recalls": fda.fetch_recalls,
}


def fetch_raw(raw_dir: Path, frink: SparqlClient, legacy: SparqlClient) -> dict[str, pd.DataFrame]:
    raw_dir.mkdir(parents=True, exist_ok=True)
    frames = {name: fn(frink) for name, fn in RAW_FILES.items()}
    frames["tplc_codes"] = pd.DataFrame({"code": sorted(fda.fetch_tplc_codes(frink))})
    frames["papers"] = fda.fetch_paper_candidates(legacy)
    for name, df in frames.items():
        df.to_csv(raw_dir / f"{name}.csv", index=False)
    return frames


def load_raw(raw_dir: Path) -> dict[str, pd.DataFrame]:
    names = [*RAW_FILES, "tplc_codes", "papers"]
    out = {}
    for n in names:
        dtype = str if n == "product_codes" else {"code": str}
        out[n] = pd.read_csv(raw_dir / f"{n}.csv", dtype=dtype, keep_default_na=False, na_values=[""])
    return out


def assemble(frames: dict[str, pd.DataFrame], root: Path | None = None) -> tuple[pd.DataFrame, list, dict]:
    groups, dropped = table.fda_groups(
        frames["mdr"],
        set(frames["tplc_codes"]["code"]),
        frames["k510"],
        frames["pma"],
        frames["recalls"],
        frames["papers"],
    )
    src_info = []
    for key in config.SOURCE_PREFIX:
        g, info = sources.source_group(key, root)
        src_info.append(info)
        if g is not None:
            groups.append(g)
    codes = sorted(frames["product_codes"]["code"].astype(str).str.upper())
    df = table.assemble(codes, groups)
    return df, groups, {"dropped_out_of_window": dropped, "sources": src_info}


def product_dimension(pc: pd.DataFrame, df: pd.DataFrame, tplc_codes: set[str]) -> pd.DataFrame:
    d = pc.copy()
    d["in_fda_product_codes"] = True
    extra = sorted(set(df["product_code"]) - set(d["code"]))
    if extra:
        d = pd.concat([d, pd.DataFrame({"code": extra, "in_fda_product_codes": False})], ignore_index=True)
    d["has_tplc"] = d["code"].isin(tplc_codes)
    return d.rename(columns={"code": "product_code"}).sort_values("product_code").reset_index(drop=True)


def column_doc(groups) -> list[dict]:
    return [
        {
            "column": m.column,
            "group": g.name,
            "group_label": g.label,
            "coverage_flag": f"cov_{g.name}",
            "label": m.label,
            "source": m.source,
            "description": m.description,
            "blank_when_covered": m.blank_ok,
            "coverage_years": list(g.years),
            "codes": "all product codes" if g.codes is None else f"{len(g.codes)} linked codes",
        }
        for g in groups
        for m in g.measures
    ]


def build_inputs(info: dict) -> list[str]:
    """What this build read, for the build node's core:sourceDataset (one entry per input)."""
    out = [f"medical-device-kg on FRINK ({config.FRINK})", f"legacy PubMed candidates ({config.LEGACY})"]
    for s in info.get("sources", []):
        if s.get("status") != "ok":
            continue
        run = Path(s["path"]).parent.name
        out.append(f"{s['key']} run {run}" + ("" if s.get("validated") else " (not validated)"))
    return out


def write_outputs(df, groups, info, dim, out_dir: Path, run_id: str, rdf_out: bool = True) -> dict:
    out_dir.mkdir(parents=True, exist_ok=True)
    df.to_parquet(out_dir / "category_year.parquet", index=False)
    df.to_csv(out_dir / "category_year.csv", index=False)
    dim.to_csv(out_dir / "product_codes.csv", index=False)
    dim.to_parquet(out_dir / "product_codes.parquet", index=False)
    summary = {
        "run_id": run_id,
        "built_at": utc_now_iso(),
        "rows": int(len(df)),
        "product_codes": int(df["product_code"].nunique()),
        "years": [int(df["year"].min()), int(df["year"].max())],
        "columns": column_doc(groups),
        **info,
    }
    if rdf_out:
        summary["rdf"] = rdf.write_graph(df, groups, out_dir, run_id, summary["built_at"], build_inputs(info))
    write_json_atomic(out_dir / "category_year.json", summary)
    return summary


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m hub.category_year.build")
    ap.add_argument("--out-dir", type=Path, required=True)
    ap.add_argument("--raw-dir", type=Path)
    ap.add_argument("--run-id", default=None)
    ap.add_argument("--from-raw", action="store_true", help="re-assemble from CSVs in --raw-dir (no network)")
    ap.add_argument("--no-rdf", action="store_true")
    a = ap.parse_args(argv)
    run_id = a.run_id or new_run_id()
    raw_dir = a.raw_dir or (a.out_dir / "raw")
    if a.from_raw:
        frames = load_raw(raw_dir)
    else:
        frames = fetch_raw(
            raw_dir, SparqlClient(config.FRINK, timeout=300), SparqlClient(config.LEGACY, timeout=600)
        )
    df, groups, info = assemble(frames)
    dim = product_dimension(frames["product_codes"], df, set(frames["tplc_codes"]["code"]))
    summary = write_outputs(df, groups, info, dim, a.out_dir, run_id, rdf_out=not a.no_rdf)
    print(json.dumps({k: summary[k] for k in ("rows", "product_codes", "years", "sources")}, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
