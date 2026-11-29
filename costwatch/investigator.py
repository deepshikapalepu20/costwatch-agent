import json
import logging
import os
import uuid
from collections import defaultdict
from datetime import datetime, timezone
from typing import Any, TypedDict

from langgraph.graph import END, StateGraph

from . import billing, config, llm

log = logging.getLogger("costwatch.investigator")


class InvestigationState(TypedDict):
    alert: dict[str, Any]
    cost_context: dict[str, Any]
    analysis: str
    report_path: str
    incident_report: dict[str, Any]


def _summarize_costs(records):
    """Group billing records by source with latest day totals and service breakdowns."""
    by_source = defaultdict(list)
    for rec in records:
        by_source[rec.get("source", "unknown")].append(rec)

    sources = {}
    for source, rows in sorted(by_source.items()):
        latest_date = max(r["date"] for r in rows)
        latest_rows = [r for r in rows if r["date"] == latest_date]
        daily_total = round(sum(float(r["usd"]) for r in latest_rows), 4)

        svc_totals = defaultdict(float)
        for r in latest_rows:
            svc_totals[r["service"]] += float(r["usd"])
        top_services = [
            {"service": svc, "usd": round(cost, 4)}
            for svc, cost in sorted(svc_totals.items(), key=lambda x: x[1], reverse=True)
        ]

        day_totals = defaultdict(float)
        for r in rows:
            day_totals[r["date"]] += float(r["usd"])
        recent_days = [
            {"date": d, "usd": round(c, 4)}
            for d, c in sorted(day_totals.items())[-7:]
        ]

        sources[source] = {
            "is_synthetic": source == "demo",
            "note": "Synthetic sample dataset (not real AWS spend)" if source == "demo" else "Actual AWS Cost Explorer data",
            "latest_date": latest_date,
            "latest_daily_usd": daily_total,
            "top_services": top_services,
            "recent_days": recent_days,
        }
    return sources


def _gather(state: InvestigationState) -> dict[str, Any]:
    """Gather actual billing metrics labelled by source."""
    threshold = round(config.BASELINE_USD * config.ALERT_MULTIPLIER, 4)
    context: dict[str, Any] = {
        "cost_source_mode": config.COST_SOURCE,
        "baseline_usd": config.BASELINE_USD,
        "alert_multiplier": config.ALERT_MULTIPLIER,
        "threshold_usd": threshold,
        "sources": {},
    }
    try:
        records = billing.get_billing_costs()
        context["sources"] = _summarize_costs(records)
    except Exception as exc:
        log.warning("Could not gather billing data for investigation: %s", exc)
        context["billing_error"] = str(exc)
    return {"cost_context": context}


def _analyze(state: InvestigationState) -> dict[str, Any]:
    """Analyze the alert using grounded billing data via llm.ask."""
    alert = state["alert"]
    labels = alert.get("labels", {})
    annotations = alert.get("annotations", {})
    cost_context = state["cost_context"]

    prompt = (
        "You are a cloud infrastructure cost investigation agent.\n\n"
        "Investigate the following alert using ONLY the confirmed evidence below.\n"
        "When data has source 'demo' or is_synthetic=true, explicitly note that it is synthetic demo data.\n\n"
        f"Alert status: {alert.get('status', 'firing')}\n"
        f"Alert labels:\n{json.dumps(labels, indent=2)}\n\n"
        f"Alert annotations:\n{json.dumps(annotations, indent=2)}\n\n"
        f"Billing context (grouped by source):\n{json.dumps(cost_context, indent=2)}\n\n"
        "Provide:\n"
        "1. Possible root cause grounded in the observed service spend.\n"
        "2. Potential cloud cost impact.\n"
        "3. Recommended investigation steps.\n"
        "4. Suggested cost optimization actions.\n"
        "5. Risks associated with the recommendations.\n\n"
        "Clearly distinguish confirmed evidence from assumptions."
    )
    analysis = llm.ask(prompt)
    return {"analysis": analysis}


def _report(state: InvestigationState) -> dict[str, Any]:
    """Persist the structured incident report JSON to REPORT_DIR."""
    alert = state["alert"]
    labels = alert.get("labels", {})
    annotations = alert.get("annotations", {})

    investigation = {
        "alert": labels,
        "status": alert.get("status", "firing"),
        "summary": annotations.get("summary", ""),
        "cost_context": state["cost_context"],
        "investigation": state["analysis"],
        "generated_at": datetime.now(timezone.utc).isoformat(),
    }

    os.makedirs(config.REPORT_DIR, exist_ok=True)
    timestamp = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
    filename = f"incident_{timestamp}_{uuid.uuid4().hex[:8]}.json"
    report_path = os.path.join(config.REPORT_DIR, filename)

    with open(report_path, "w", encoding="utf-8") as file:
        json.dump(investigation, file, indent=2)

    log.info("Incident report saved: %s", report_path)
    return {"report_path": report_path, "incident_report": investigation}


def _build_graph():
    graph = StateGraph(InvestigationState)
    graph.add_node("gather", _gather)
    graph.add_node("analyze", _analyze)
    graph.add_node("report", _report)
    graph.set_entry_point("gather")
    graph.add_edge("gather", "analyze")
    graph.add_edge("analyze", "report")
    graph.add_edge("report", END)
    return graph.compile()


_WORKFLOW = _build_graph()


def run(payload):
    """Investigate incoming firing Alertmanager alerts via LangGraph (Gather -> Analyze -> Report)."""
    alerts = payload.get("alerts", [])
    if not alerts:
        log.warning("No alerts received for investigation.")
        return []

    results = []
    for index, alert in enumerate(alerts, start=1):
        if str(alert.get("status", "")).lower() == "resolved":
            log.info("Skipping resolved alert %d (%s)", index, alert.get("labels", {}).get("alertname", "unknown"))
            continue

        log.info("Starting LangGraph investigation for alert %d", index)
        final_state = _WORKFLOW.invoke({
            "alert": alert,
            "cost_context": {},
            "analysis": "",
            "report_path": "",
            "incident_report": {},
        })
        results.append(final_state["incident_report"])
        log.info("Investigation completed for alert %d", index)

    return results
