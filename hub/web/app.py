"""Medical Device Hub web app: a search box and one page per FDA product code ("Wikipedia page").

    HUB_DATA=$DRKG_ROOT/hub/latest uvicorn --factory hub.web.app:create_app --host 127.0.0.1 --port 8090
    (from a laptop: ssh -L 8090:localhost:8090 hofstra-vm, then http://localhost:8090)

Pages read the precomputed build (hub.sqlite); only entity pages for the new sources and the "run this
query" links touch SPARQL. JSON twins: /api/search, /api/code/{code}, /api/templates.
"""

from __future__ import annotations

import re
import time
from pathlib import Path
from urllib.parse import quote, urlencode

from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.responses import HTMLResponse, JSONResponse, PlainTextResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates

from hub import config
from hub.details import CYBER_MIN_CONFIDENCE
from hub.queries import catalog
from hub.web import charts
from hub.web.data import SOURCES, HubData

HERE = Path(__file__).resolve().parent

# category-page sections -> the verified template that reproduces them
SECTION_TEMPLATES = {
    "facts": "product_code_overview",
    "mdr": "mdr_by_year",
    "problems": "top_device_problems",
    "recalls": "recalls_for_code",
    "clearances": "clearances_for_code",
    "pma": "pma_originals_for_code",
    "devices": "devices_for_code",
    "papers": "papers_for_code",
    "canada": "ca_top_problems",
    "payments": "op_payments_for_code",
    "cyber": "cyber_advisories_for_code",
    "table": "hub_code_years",
}


def create_app(data_dir: str | Path | None = None) -> FastAPI:
    data = HubData(data_dir or config.hub_data_dir())
    app = FastAPI(title="Medical Device Hub", docs_url="/api/docs", redoc_url=None)
    app.state.data = data
    app.mount("/static", StaticFiles(directory=HERE / "static"), name="static")
    tpl = Jinja2Templates(directory=HERE / "templates")
    tpl.env.filters["num"] = (
        lambda v: "—" if v is None else (f"{v:,.0f}" if float(v).is_integer() else f"{v:,.2f}")
    )
    css_version = int(
        (HERE / "static" / "style.css").stat().st_mtime
    )  # new CSS after a deploy, not a stale cache
    tpl.env.globals.update(
        run_id=data.run_id,
        SOURCES=SOURCES,
        quote=quote,
        css_version=css_version,
        CYBER_MIN_CONFIDENCE=CYBER_MIN_CONFIDENCE,
    )

    @app.middleware("http")
    async def timing(request: Request, call_next):
        t0 = time.perf_counter()
        resp = await call_next(request)
        resp.headers["Server-Timing"] = f"app;dur={(time.perf_counter() - t0) * 1000:.1f}"
        return resp

    def sparql_link(section: str, code: str) -> str | None:
        tid = SECTION_TEMPLATES.get(section)
        return f"/sparql/{tid}?{urlencode({'code': code})}" if tid else None

    tpl.env.globals["sparql_link"] = sparql_link

    @app.get("/", response_class=HTMLResponse)
    def home(request: Request):
        examples = [
            "dental implant",
            "insulin pump",
            "DZE",
            "pacemaker",
            "Medtronic",
            "K033394",
            "hip prosthesis",
        ]
        return tpl.TemplateResponse(request, "home.html", {"examples": examples})

    @app.get("/search", response_class=HTMLResponse)
    def search(request: Request, q: str = "", kind: str | None = None):
        res = data.search.search(q, kind=kind, limit=25)
        hits = res["hits"]
        # Google-like "go": one exact identifier (product code, CVE, CWE, advisory, NCT, 510(k)) opens its page
        exact = [h for h in hits if h["tier"] == 0]
        if len(exact) == 1 and not kind and exact[0]["kind"] != "paper":
            return RedirectResponse(exact[0]["url"], status_code=302)
        return tpl.TemplateResponse(request, "search.html", {"q": q, "res": res, "kind": kind})

    @app.get("/api/search")
    def api_search(q: str, kind: str | None = None, limit: int = Query(10, le=50)):
        return data.search.search(q, kind=kind, limit=limit)

    @app.get("/code/{code}", response_class=HTMLResponse)
    def code_page(request: Request, code: str):
        c = data.category(code)
        if c is None:
            raise HTTPException(404, f"No FDA product code {code.upper()} in the hub")
        ch = {
            "mdr": charts.bar_chart(
                c["mdr"]["series"], "FDA adverse-event reports per year", first_year=1992
            ),
            "recalls": charts.bar_chart(c["recalls"]["series"], "FDA recalls per year", first_year=2002),
            "clearances": charts.bar_chart(c["clearances"]["series"], "510(k)/De Novo decisions per year"),
            "papers": charts.bar_chart(
                c["papers"]["series"], "Candidate papers (strong) per year", first_year=1990
            ),
        }
        if c["canada"]["covered"]:
            ch["canada"] = charts.bar_chart(
                c["canada"]["series"], "Health Canada incidents per year", first_year=1998
            )
        for k, label in (
            ("payments", "Research payments per year"),
            ("cyber", "Advisories per year (candidate)"),
        ):
            if c[k]["covered"]:
                ch[k] = charts.bar_chart(c[k]["series"], label, first_year=c[k]["first_year"])
        return tpl.TemplateResponse(request, "code.html", {"c": c, "charts": ch})

    @app.get("/api/code/{code}")
    def api_code(code: str):
        c = data.category(code)
        if c is None:
            raise HTTPException(404, "unknown product code")
        return JSONResponse(c)

    @app.get("/company/{key}", response_class=HTMLResponse)
    def company_page(request: Request, key: str):
        co = data.company(key)
        if co is None:
            raise HTTPException(404, "unknown company")
        return tpl.TemplateResponse(request, "company.html", {"co": co})

    @app.get("/device", response_class=HTMLResponse)
    def device_page(request: Request, key: str):
        d = data.device(key)
        if d is None:
            raise HTTPException(404, "unknown device")
        return tpl.TemplateResponse(request, "device.html", {"d": d})

    @app.get("/paper/{pmid}", response_class=HTMLResponse)
    def paper_page(request: Request, pmid: str):
        p = data.paper(pmid)
        if p is None:
            raise HTTPException(404, "paper not in the in-vitro slice")
        return tpl.TemplateResponse(request, "paper.html", {"p": p})

    from hub.web.sources import CYBER, SourceViews

    views = SourceViews(data)

    def source_page(request: Request, iri: str, missing: str):
        try:
            v = views.view(iri)
        except Exception as e:  # :3040 down: say so instead of a 500
            raise HTTPException(
                503, f"the test SPARQL endpoint (:3040) did not answer: {type(e).__name__}"
            ) from e
        if v is None:
            raise HTTPException(404, missing)
        return tpl.TemplateResponse(request, "source_entity.html", {"v": v, "iri": iri})

    @app.get("/cve/{cve_id}", response_class=HTMLResponse)
    def cve_page(request: Request, cve_id: str):
        cve = cve_id.strip().upper()
        if not re.fullmatch(r"CVE-\d{4}-\d{4,}", cve):
            raise HTTPException(400, "a CVE id looks like CVE-2019-10964")
        return source_page(
            request, f"{CYBER}id/vulnerability/{cve}", f"{cve} is not in the medical-device advisories"
        )

    @app.get("/cwe/{cwe_id}", response_class=HTMLResponse)
    def cwe_page(request: Request, cwe_id: str):
        cwe = cwe_id.strip().upper()
        if not re.fullmatch(r"CWE-\d+", cwe):
            raise HTTPException(400, "a CWE id looks like CWE-798")
        return source_page(
            request, f"{CYBER}id/weakness/{cwe}", f"{cwe} is not named by any medical-device advisory"
        )

    @app.get("/advisory/{advisory_id}", response_class=HTMLResponse)
    def advisory_page(request: Request, advisory_id: str):
        aid = advisory_id.strip().upper()
        if not re.fullmatch(r"ICS(MA|A)-\d{2}-\d{3}-\d{2}[A-Z]?", aid):
            raise HTTPException(400, "an advisory id looks like ICSMA-16-279-01")
        return source_page(
            request, f"{CYBER}id/advisory/{aid}", f"{aid} is not in the medical-device advisories"
        )

    @app.get("/entity", response_class=HTMLResponse)
    def entity_page(request: Request, iri: str):
        if iri.startswith(
            ("https://bmedesign.org/device-cyber-kg/", "https://bmedesign.org/open-payments-kg/")
        ):
            try:
                v = views.view(iri)
            except Exception:
                v = None
            if v is not None:
                return tpl.TemplateResponse(request, "source_entity.html", {"v": v, "iri": iri})
        e = data.entity_by_iri(iri)
        if e is None:
            raise HTTPException(404, "unknown entity")
        from hub.web.describe import describe

        props, err = describe(e["iri"], e["dataset"])
        return tpl.TemplateResponse(request, "entity.html", {"e": e, "props": props, "err": err})

    @app.get("/sparql/{template_id}")
    def sparql_page(request: Request, template_id: str):
        plain = template_id.endswith(".rq")
        try:
            t = catalog.get(template_id.removesuffix(".rq"))
            q = t.fill(dict(request.query_params))
        except (KeyError, catalog.ParamError) as e:
            raise HTTPException(400, str(e)) from e
        if plain:
            return PlainTextResponse(q)
        run = f"{config.FRINK}?{urlencode({'query': q})}" if t.endpoint == "frink" else None
        return tpl.TemplateResponse(request, "sparql.html", {"t": t, "q": q, "run": run})

    @app.get("/queries", response_class=HTMLResponse)
    def queries_page(request: Request):
        ts = [t.as_dict() | {"example": t.example_params()} for t in catalog.load_all().values()]
        return tpl.TemplateResponse(request, "queries.html", {"templates": ts, "urlencode": urlencode})

    @app.get("/api/templates")
    def api_templates():
        return [t.as_dict() for t in catalog.load_all().values()]

    @app.get("/about", response_class=HTMLResponse)
    def about(request: Request):
        return tpl.TemplateResponse(request, "about.html", {"meta": data.meta, "cov": data.coverage_notes()})

    @app.get("/healthz")
    def healthz():
        return {"ok": True, "run_id": data.run_id}

    return app
