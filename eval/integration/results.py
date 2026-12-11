"""Uniform check results: every check returns a ``Check`` with pass/fail, counts, evidence and the
"what passing tells us / what it does not" text the report needs (advisor feedback item 3)."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field

PASS, FAIL, WARN, SKIP = "pass", "fail", "warn", "skip"


@dataclass
class Check:
    id: str
    title: str
    status: str
    counts: dict = field(default_factory=dict)
    evidence: list = field(default_factory=list)
    tells_us: str = ""
    does_not_tell_us: str = ""
    notes: list = field(default_factory=list)
    defects: list = field(default_factory=list)  # [{"source": key, "summary": ..., "evidence": [...]}]
    seconds: float | None = None

    @property
    def ok(self) -> bool:
        return self.status in (PASS, WARN, SKIP)

    def to_dict(self) -> dict:
        return asdict(self)


def status_of(failed: bool, warn: bool = False) -> str:
    return FAIL if failed else (WARN if warn else PASS)
