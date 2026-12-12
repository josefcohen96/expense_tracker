"""נטו: the wealth page (Yosef only — AuthMiddleware enforces services/access.py).

Renders the shell; every number is fetched by the page script from /api/wealth.
No engine import here, so the page costs no pandas until the API is called.
"""
from __future__ import annotations

import sqlite3

from fastapi import APIRouter, Depends, Request
from fastapi.responses import HTMLResponse

from ..db import get_db_conn
from ..templating import templates

router = APIRouter(tags=["wealth"])


@router.get("/wealth", response_class=HTMLResponse)
async def wealth_page(request: Request, db_conn: sqlite3.Connection = Depends(get_db_conn)) -> HTMLResponse:
    has_portfolios = db_conn.execute("SELECT 1 FROM wealth_portfolios LIMIT 1").fetchone() is not None
    # No USD/ILS cached yet: the page keeps the dollar view off until a price refresh.
    has_fx = db_conn.execute("SELECT 1 FROM wealth_prices WHERE ticker = 'USDILS=X' LIMIT 1").fetchone() is not None
    return templates.TemplateResponse(request, "pages/wealth.html", {
        "request": request,
        "has_portfolios": has_portfolios,
        "client_data": {"has_portfolios": has_portfolios, "has_fx": has_fx},
    })
