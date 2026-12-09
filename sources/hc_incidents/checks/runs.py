"""Which run is the latest one? (hardening report, check 4)

``run.sh`` names runs ``YYYYMMDDTHHMMSSZ`` and points ``<key>/latest`` at the last run that passed
validation. A hand-made folder such as ``runs/devtest`` sorts after every timestamp ("d" > "2"), so any
tool that takes ``sorted(os.listdir(runs))[-1]`` picks it. These helpers only accept real run ids.
"""

from __future__ import annotations

import os
import re
from pathlib import Path

RUN_ID = re.compile(r"^\d{8}T\d{6}Z$")


def run_ids(source_dir: str | os.PathLike, kind: str = "runs") -> list[str]:
    """Run ids under <source_dir>/<kind>/ in time order, ignoring anything that is not a run id."""
    d = Path(source_dir) / kind
    return sorted(p.name for p in d.iterdir() if p.is_dir() and RUN_ID.match(p.name)) if d.exists() else []


def latest_run_id(source_dir: str | os.PathLike) -> str | None:
    """The run ``latest`` points at (last validated run); else the newest run id that has an out/ folder."""
    link = Path(source_dir) / "latest"
    if link.is_symlink():
        name = Path(os.readlink(link)).name
        if RUN_ID.match(name):
            return name
    outs = set(run_ids(source_dir, "out"))
    cands = [r for r in run_ids(source_dir) if r in outs]
    return cands[-1] if cands else None
