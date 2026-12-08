# Hub web app (`hub/web/`) — Door 1

A Google-like search box and one page per FDA product code ("the Wikipedia page for a device category"),
plus pages for devices, companies, papers and new-source entities (CVEs, studies, IMDRF codes …).

## Open it
On the VM it runs on `127.0.0.1:8090` (`hub/web/serve.sh start|stop|restart|status`, log `$DRKG_ROOT/hub/web.log`).
From a laptop:

    ssh -N -L 8090:localhost:8090 hofstra-vm

then open <http://localhost:8090>. Try `dental implant`, `DZE`, `insulin pump`, `Medtronic`, `K033394`.

## Pages
| URL | What |
|---|---|
| `/` , `/search?q=…&kind=…` | search (an exact product code jumps straight to its page) |
| `/code/<CODE>` | category page: what it is (class, regulation, panel), key numbers, FDA adverse events per year + top failure modes + patient outcomes, recalls with reasons + root causes / corrective actions, 510(k)/De Novo/PMA, devices & companies (GUDID), Canadian incidents (deaths, injuries, top IMDRF problems, investigation conclusions), cybersecurity advisories + fixes, Open Payments research funding, candidate papers (link type + level badge), sources & coverage |
| `/company/<key>`, `/device?key=…`, `/paper/<pmid>`, `/cve/<id>`, `/entity?iri=…` | entity pages |
| `/sparql/<template>?…` | "Copy the SPARQL" for every section (+ "Run on FRINK" for FDA queries); `…/<template>.rq` = plain text |
| `/queries`, `/about` | query catalog; coverage and caveats |
| `/api/search`, `/api/code/<CODE>`, `/api/templates`, `/api/docs` | JSON |

## How it stays fast
Pages read the precomputed build (`hub.sqlite`: product code × year table + detail lists + FTS index),
so a category page is a handful of indexed SQLite reads: 5–75 ms on the VM vs 15–47 s for the equivalent
aggregate SPARQL on Fuseki. Only `/entity` (one small live query on :3040) touches SPARQL at page time.

## Accessibility
One `<h1>` per page, a section heading for every block, skip link, visible focus, labelled search inputs,
`lang="en"`, AA contrast in light and dark mode. Charts are inline SVG with `role="img"` + an `aria-label`
summary, a tooltip per bar and a "as a table" view; uncovered years are drawn as dotted ticks (not as 0).
No raw IRIs are shown; every number names its source and links to its query.
