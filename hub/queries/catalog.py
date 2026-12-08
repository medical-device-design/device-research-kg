"""Verified SPARQL templates (Door 3, also used by the web pages and the MCP server).

Each ``hub/queries/<id>.rq`` starts with a header of ``# key: value`` lines:

    # title: FDA adverse-event reports per year for a device category
    # description: plain-English explanation (what it answers, caveats)
    # audience: research, troubleshooting, design, student      (any of these)
    # endpoint: frink | legacy | local:<dataset>
    # param: code product_code DZE                            (name, type, example; repeatable)
    # expect: columns=year,reports,note?; min_rows=1          (checked on the example; `?` = OPTIONAL, may be unbound)

Placeholders ``{{name}}`` are replaced by the validated value (strings are escaped, numbers checked);
``{{name_iri}}`` gives the IRI form for identifier types (product code -> FDA product-code IRI ...).
Nothing user-typed reaches a query unvalidated, and every filled query passes ``assert_read_only``.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path

from common import iri
from common.sparql import assert_read_only, ensure_limit

DIR = Path(__file__).resolve().parent
_PH = re.compile(r"\{\{(\w+)\}\}")

TYPES = {
    "product_code": re.compile(r"^[A-Za-z]{3}$"),
    "year": re.compile(r"^(19|20)\d{2}$"),
    "int": re.compile(r"^\d{1,4}$"),
    "k_number": re.compile(r"^(K|DEN)\d{6}$", re.I),
    "pma_number": re.compile(r"^[PNH]\d{5,6}$", re.I),
    "pmid": re.compile(r"^\d{1,9}$"),
    "di": re.compile(r"^\d{14}$"),
    "cve": re.compile(r"^CVE-\d{4}-\d{4,}$", re.I),
    "cwe": re.compile(r"^CWE-\d+$", re.I),
    "nct": re.compile(r"^NCT\d{8}$", re.I),
    "text": re.compile(r"^[^\n\r]{2,100}$"),
}


class ParamError(ValueError):
    pass


@dataclass
class Param:
    name: str
    type: str
    example: str


@dataclass
class Template:
    id: str
    title: str
    description: str
    audience: list[str]
    endpoint: str
    params: list[Param]
    expect: dict
    body: str
    path: Path
    extra: dict = field(default_factory=dict)

    def as_dict(self) -> dict:
        return {
            "id": self.id,
            "title": self.title,
            "description": self.description,
            "audience": self.audience,
            "endpoint": self.endpoint,
            "params": [{"name": p.name, "type": p.type, "example": p.example} for p in self.params],
            "returns": [c.rstrip("?") for c in self.expect.get("columns", [])],
        }

    def example_params(self) -> dict:
        return {p.name: p.example for p in self.params}

    def fill(self, params: dict | None = None, limit: int = 1000) -> str:
        params = dict(params or {})
        values = {}
        for p in self.params:
            raw = params.get(p.name)
            if raw is None or str(raw).strip() == "":
                raise ParamError(f"missing parameter {p.name!r} ({p.type}, e.g. {p.example})")
            values.update(_render(p, str(raw).strip()))
        unknown = set(params) - {p.name for p in self.params}
        if unknown:
            raise ParamError(f"unknown parameter(s) {sorted(unknown)} for template {self.id}")

        def sub(m):
            if m.group(1) not in values:
                raise ParamError(f"template {self.id} uses undeclared placeholder {m.group(1)}")
            return values[m.group(1)]

        q = _PH.sub(sub, self.body)
        assert_read_only(q)
        return ensure_limit(q, limit)


def _escape(s: str) -> str:
    return s.replace("\\", "\\\\").replace('"', '\\"')


def _render(p: Param, v: str) -> dict:
    pat = TYPES.get(p.type)
    if pat is None:
        raise ParamError(f"unknown parameter type {p.type}")
    if not pat.match(v):
        raise ParamError(f"{p.name}={v!r} is not a valid {p.type} (e.g. {p.example})")
    out = {p.name: _escape(v)}
    if p.type == "product_code":
        out[p.name] = v.upper()
        out[p.name + "_iri"] = f"<{iri.ref_product_code(v)}>"
        out[p.name + "_lc"] = v.lower()
    elif p.type == "k_number":
        out[p.name] = v.upper()
        out[p.name + "_iri"] = f"<{iri.ref_k510(v)}>"
    elif p.type in ("cve", "cwe", "nct"):
        out[p.name] = v.upper()
        if p.type == "nct":
            out[p.name + "_iri"] = f"<{iri.ref_study(v)}>"
    elif p.type == "pmid":
        out[p.name + "_iri"] = f"<{iri.ref_pubmed_url(v)}>"
    elif p.type == "text":
        out[p.name + "_lc"] = _escape(v.lower())
    return out


def parse(path: Path) -> Template:
    head, body_lines, params, meta = True, [], [], {}
    for line in path.read_text(encoding="utf-8").splitlines():
        m = re.match(r"^#\s*(\w+):\s*(.*)$", line) if head else None
        if m:
            k, v = m.group(1).lower(), m.group(2).strip()
            if k == "param":
                name, typ, example = (v.split(None, 2) + ["", ""])[:3]
                params.append(Param(name, typ, example))
            else:
                meta[k] = (meta.get(k, "") + " " + v).strip() if k == "description" else v
            continue
        if head and line.startswith("#"):
            continue
        head = False
        body_lines.append(line)
    expect = {}
    for part in meta.get("expect", "").split(";"):
        if "=" in part:
            k, v = part.split("=", 1)
            expect[k.strip()] = [c.strip() for c in v.split(",")] if k.strip() == "columns" else v.strip()
    for req in ("title", "description", "endpoint"):
        if req not in meta:
            raise ValueError(f"{path.name}: missing '# {req}:' header")
    return Template(
        id=path.stem,
        title=meta["title"],
        description=meta["description"],
        audience=[a.strip() for a in meta.get("audience", "").split(",") if a.strip()],
        endpoint=meta["endpoint"],
        params=params,
        expect=expect,
        body="\n".join(body_lines).strip() + "\n",
        path=path,
    )


@lru_cache(maxsize=1)
def load_all(directory: str = str(DIR)) -> dict[str, Template]:
    return {p.stem: parse(p) for p in sorted(Path(directory).glob("*.rq"))}


def get(template_id: str) -> Template:
    t = load_all().get(template_id)
    if t is None:
        raise KeyError(f"unknown template {template_id!r}; call list_templates()")
    return t
