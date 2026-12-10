"""Query the entity index: exact identifier first, then label match, then popularity; typo-tolerant.

    from hub.search.search import Searcher
    Searcher("hub.sqlite").search("dentl implnt", kind=None, limit=10)

Ranking (lower = better):
  tier 0  exact identifier: product code ``DZI``, ``K033394``, ``P840001``, ``PMID 123``, ``CVE-…``, ``CWE-…``
  tier 1  title or an alias (e.g. the everyday name of a product code) equals / starts with the query
  tier 2  other full-text matches
  single records (one 510(k), one GUDID brand) drop one tier, so a category or company that matches
  as well comes first; a fallback match on any word (instead of all words) drops one more.
  inside a tier: bm25 (title weighted 10, aliases 3, context 1) minus 0.6 x log(1 + popularity).
Typos: tokens that are not in the index vocabulary are replaced by the closest indexed term
(difflib ratio >= 0.75, same first letter); the result says which correction was applied.
Every token is a prefix query (``impl`` matches ``implant``).
"""

from __future__ import annotations

import difflib
import re
import sqlite3
import threading
from dataclasses import asdict, dataclass
from functools import lru_cache
from pathlib import Path

from hub.search.build_index import KIND_LABEL

LEAF_KINDS = {"clearance", "device"}

_TOKEN = re.compile(r"[A-Za-z0-9]+")
_ID_PATTERNS = [
    (re.compile(r"^[A-Za-z]{3}$"), "product_code"),
    (re.compile(r"^(K|DEN|P|N|H)\d{5,6}$", re.I), "clearance"),
    (re.compile(r"^(PMID\s*)?\d{6,9}$", re.I), "paper"),
    (re.compile(r"^CVE-\d{4}-\d{4,}$", re.I), "cve"),
    (re.compile(r"^CWE-\d+$", re.I), "cwe"),
    (re.compile(r"^NCT\d{8}$", re.I), "study"),
    (re.compile(r"^ICS(MA|A)-\d{2}-\d{3}-\d{2}[A-Z]?$", re.I), "advisory"),
]


@dataclass
class Hit:
    kind: str
    kind_label: str
    key: str
    title: str
    context: str
    code: str
    url: str
    tier: int
    score: float


class Searcher:
    def __init__(self, db: str | Path):
        self.db = str(db)
        self._local = threading.local()

    @property
    def con(self) -> sqlite3.Connection:
        c = getattr(self._local, "con", None)
        if c is None:
            c = sqlite3.connect(f"file:{self.db}?mode=ro", uri=True, check_same_thread=False)
            self._local.con = c
        return c

    # -- typo handling ------------------------------------------------------------------------
    @lru_cache(maxsize=4096)  # noqa: B019 - one Searcher per process
    def _known(self, term: str, last: bool = True) -> bool:
        row = self.con.execute("SELECT 1 FROM entity_terms WHERE term = ? LIMIT 1", (term,)).fetchone()
        if row:
            return True
        return bool(
            self.con.execute(
                "SELECT 1 FROM entity_terms WHERE substr(term,1,2) = ? AND term >= ? AND term < ? LIMIT 1",
                (term[:2], term, term + "￿"),
            ).fetchone()
        )

    @lru_cache(maxsize=4096)  # noqa: B019
    def _correct(self, term: str) -> str | None:
        rows = self.con.execute(
            "SELECT term, doc FROM entity_terms WHERE substr(term,1,1) = ? AND length(term) BETWEEN ? AND ?",
            (term[:1], max(3, len(term) - 2), len(term) + 2),
        ).fetchall()
        cands = {t: d for t, d in rows if t != term}
        best = difflib.get_close_matches(term, list(cands), n=5, cutoff=0.75)
        if not best:
            return None
        # prefer the closest, then the most common
        best.sort(key=lambda t: (-round(difflib.SequenceMatcher(None, term, t).ratio(), 2), -cands[t]))
        return best[0]

    def _fix(self, tokens: list[str], min_len: int) -> list[str]:
        out = []
        for i, t in enumerate(tokens):
            if len(t) < min_len or t.isdigit():
                out.append(t)
            elif not self._known(t, last=i == len(tokens) - 1):
                out.append(self._correct(t) or t)
            # a rare spelling that exists in the data (typo in a brand name), or - on the retry after no
            # all-word match - a 3-letter token that is also a product code ("insulin pmp")
            elif self._docs(t) < 3 or (min_len <= 3 and len(t) <= 3):
                c = self._correct(t)
                out.append(c if c and c != t and self._docs(c) >= 50 * max(1, self._docs(t)) else t)
            else:
                out.append(t)
        return out

    @lru_cache(maxsize=4096)  # noqa: B019
    def _docs(self, term: str) -> int:
        row = self.con.execute("SELECT doc FROM entity_terms WHERE term = ?", (term,)).fetchone()
        return int(row[0]) if row else 0

    def _fts_query(self, tokens: list[str], any_word: bool = False) -> str:
        return (" OR " if any_word else " ").join(f'"{t}"*' for t in tokens)

    # -- main ------------------------------------------------------------------------------
    def search(self, text: str, kind: str | None = None, limit: int = 10) -> dict:
        q = (text or "").strip()
        if not q:
            return {"query": q, "hits": [], "corrected": None}
        hits: dict[tuple[str, str], Hit] = {}
        kinds = [kind] if kind else None

        # tier 0: identifiers
        for pat, k in _ID_PATTERNS:
            if pat.match(q) and (kinds is None or k in kinds):
                key = re.sub(r"^PMID\s*", "", q, flags=re.I)
                key = key.upper() if k != "paper" else key
                for h in self._by_key(key.upper(), k):
                    hits.setdefault((h.kind, h.key), h)

        tokens = [t.lower() for t in _TOKEN.findall(q)]
        corrected = None
        if tokens:
            fixed = self._fix(tokens, min_len=4)
            found = self._match(fixed, q, kinds, max(limit * 3, 60))
            if not found:  # retry: correct short tokens too, then fall back to any-word (OR) matching
                fixed = self._fix(tokens, min_len=3)
                found = self._match(fixed, q, kinds, max(limit * 3, 60)) or self._match(
                    fixed, q, kinds, limit * 3, any_word=True
                )
            if fixed != tokens:
                corrected = " ".join(fixed)
            for h in found:
                hits.setdefault((h.kind, h.key), h)
        ordered = sorted(hits.values(), key=lambda h: (h.tier, h.score))[:limit]
        return {"query": q, "corrected": corrected, "hits": [asdict(h) for h in ordered]}

    def _match(self, tokens: list[str], raw: str, kinds, limit: int, any_word: bool = False) -> list[Hit]:
        where = "entities MATCH ?"
        args: list = [self._fts_query(tokens, any_word)]
        if kinds:
            where += f" AND kind IN ({','.join('?' * len(kinds))})"
            args += kinds
        sql = (
            "SELECT kind, key, title, aliases, context, code, url, popularity, "
            "bm25(entities, 10.0, 3.0, 1.0) - 0.6 * popularity AS score FROM entities "
            f"WHERE {where} ORDER BY score LIMIT ?"
        )
        rows = self.con.execute(sql, [*args, limit]).fetchall()
        low = raw.lower().strip()
        out = []
        for kind, key, title, aliases, context, code, url, _pop, score in rows:
            t = (title or "").lower()
            names = [t, t.split(" — ", 1)[-1], *(a.strip() for a in (aliases or "").lower().split(" | "))]
            tier = 1 if any(n and (n == low or n.startswith(low)) for n in names) else 2
            # single records (one 510(k), one brand) rank below a category / company that matches as well
            tier += 1 if kind in LEAF_KINDS else 0
            tier += 1 if any_word else 0
            out.append(
                Hit(kind, KIND_LABEL.get(kind, kind), key, title, context, code, url, tier, float(score))
            )
        return out

    def _by_key(self, key: str, kind: str) -> list[Hit]:
        """Exact identifier lookup through the keyed side table (FTS payload columns are not indexed)."""
        base = "SELECT e.kind, e.key, e.title, e.context, e.code, e.url FROM entities e WHERE e.rowid IN "
        if kind in ("cve", "cwe", "study", "advisory"):  # new-source keys are IRIs ending in the identifier
            sql = base + "(SELECT id FROM entity_ids WHERE kind = ? AND key LIKE ?) LIMIT 3"
            args: tuple = (kind, f"%/{key}")
        else:
            sql = base + "(SELECT id FROM entity_ids WHERE key = ? AND kind = ?) LIMIT 3"
            args = (key, kind)
        rows = self.con.execute(sql, args).fetchall()
        return [Hit(k, KIND_LABEL.get(k, k), ky, t, c, cd, u, 0, -1e9) for k, ky, t, c, cd, u in rows]
