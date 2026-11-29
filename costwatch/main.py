import logging
import os
import threading
import time
import uuid
from datetime import datetime, timezone
from contextlib import asynccontextmanager
from collections import defaultdict
from datetime import date

from . import billing
 
from fastapi import BackgroundTasks, FastAPI, HTTPException, Request
from fastapi.responses import RedirectResponse, Response
from fastapi.staticfiles import StaticFiles
from prometheus_client import CONTENT_TYPE_LATEST, generate_latest

from . import config, dashboard, investigator, metrics
 
log = logging.getLogger("costwatch")
 
 
def _poll_loop():
    while True:
        try:
            metrics.refresh()
        except Exception:
            log.exception("Cost refresh failed")
        time.sleep(config.POLL_INTERVAL)
 
 
@asynccontextmanager
async def lifespan(app):
    threading.Thread(target=_poll_loop, daemon=True).start()
    yield
 
 
app = FastAPI(title="CostWatch Agent", lifespan=lifespan)

# ---- Front end: JSON endpoints under /api and the page under /ui ----
app.include_router(dashboard.router)


@app.get("/dashboard", include_in_schema=False)
def dashboard_redirect():
    return RedirectResponse("/ui/")
 
 
@app.get("/")
def home():
    return {
        "service": "CostWatch Agent",
        "endpoints": {
            "/alert": "POST - Alertmanager webhook",
            "/reports": "GET  - list incident reports",
            "/health": "GET  - health check",
            "/metrics": "GET  - Prometheus metrics",
        },
    }
 
 
@app.get("/health")
def health():
    return {"status": "healthy"}
 
 
@app.post("/alert")
async def alert(request: Request, background: BackgroundTasks):
    payload = await request.json()
    background.add_task(investigator.run, payload)
    return {"status": "accepted", "alerts": len(payload.get("alerts", []))}
 
 
@app.get("/reports")
def list_reports():
    if not os.path.isdir(config.REPORT_DIR):
        return []
    return sorted(os.listdir(config.REPORT_DIR), reverse=True)
 
 
@app.get("/reports/{name}")
def get_report(name: str):
    path = os.path.join(config.REPORT_DIR, os.path.basename(name))
    if not os.path.isfile(path):
        raise HTTPException(status_code=404, detail="Report not found")
    with open(path, encoding="utf-8") as f:
        return {"name": name, "content": f.read()}
 
 
@app.get("/metrics")
def prometheus_metrics():
    return Response(generate_latest(), media_type=CONTENT_TYPE_LATEST)

def get_filtered_billing(start_date=None, end_date=None):
    """Retrieve billing records using the configured source."""
    if start_date and end_date and start_date > end_date:
        raise HTTPException(
            status_code=400,
            detail="start_date cannot be later than end_date",
        )

    try:
        return billing.get_billing_costs(start_date, end_date)
    except (ValueError, FileNotFoundError) as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@app.get("/billing/daily")
def daily_billing(
    start_date: date | None = None,
    end_date: date | None = None,
):
    """Return daily costs grouped by date and source."""

    records = get_filtered_billing(start_date, end_date)
    totals = defaultdict(float)

    for record in records:
        key = (record["date"], record["source"])
        totals[key] += record["usd"]

    result = [
        {
            "date": day,
            "source": source,
            "cost_usd": round(cost, 4),
        }
        for (day, source), cost in sorted(totals.items())
    ]

    return {
        "source_mode": config.COST_SOURCE,
        "total_records": len(result),
        "daily_costs": result,
    }


@app.get("/billing/monthly")
def monthly_billing(
    start_date: date | None = None,
    end_date: date | None = None,
):
    """Return monthly costs grouped by month and source."""

    records = get_filtered_billing(start_date, end_date)
    totals = defaultdict(float)

    for record in records:
        month = record["date"][:7]
        key = (month, record["source"])
        totals[key] += record["usd"]

    result = [
        {
            "month": month,
            "source": source,
            "cost_usd": round(cost, 4),
        }
        for (month, source), cost in sorted(totals.items())
    ]

    return {
        "source_mode": config.COST_SOURCE,
        "total_months": len(result),
        "monthly_costs": result,
    }


@app.get("/billing/services")
def service_billing(
    start_date: date | None = None,
    end_date: date | None = None,
):
    """Return costs grouped by service and source."""

    records = get_filtered_billing(start_date, end_date)
    totals = defaultdict(float)

    for record in records:
        key = (record["service"], record["source"])
        totals[key] += record["usd"]

    result = [
        {
            "service": service,
            "source": source,
            "cost_usd": round(cost, 4),
        }
        for (service, source), cost in sorted(totals.items())
    ]

    return {
        "source_mode": config.COST_SOURCE,
        "total_services": len(result),
        "service_costs": result,
    }


# Mounted last so that it never shadows an API route
if os.path.isdir(config.FRONTEND_DIR):
    app.mount("/ui", StaticFiles(directory=config.FRONTEND_DIR, html=True), name="ui")


