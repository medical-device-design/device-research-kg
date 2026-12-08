# Search index (`hub/search/`)

`build_index.py` adds an SQLite **FTS5** table `entities` to `hub.sqlite`; `search.py` queries it (used by the
web app, the MCP tool `find_entity` and the benchmark).

| Kind | From | Count (2026-12-08) |
|---|---|---|
| product_code | FRINK classification + product codes | 7,393 |
| device | GUDID brand × company per product code (not all 5 M DIs) | ~454 k |
| company | GUDID companies + recalling firms + 510(k) applicants + new-source companies, merged by normalised name | ~40 k |
| clearance | 510(k) / De Novo / PMA numbers | ~176 k |
| paper | every in-vitro PubMed title (:3031) | 68,845 |
| study, institution, imdrf, cve, cwe, advisory | labelled instances in the :3040 source datasets | as loaded |

Ranking: (0) exact identifier — product code, K/DEN/P number, PMID, CVE, CWE, NCT; (1) title equals / starts
with the query; (2) other matches by bm25 (title ×10, aliases ×3, context ×1) minus 0.6·log(1+popularity)
(popularity = MDR reports + 20×510(k)s + 50×recalls for codes; device identifiers for brands/companies).
Every token is a prefix query. Typos: a token not in the vocabulary (or a rare spelling with a ≥50× more
common neighbour) is replaced by the closest indexed term (difflib ≥ 0.75, same first letter); the result
reports the correction. If nothing matches, short tokens are corrected too, then any-word (OR) matching.
