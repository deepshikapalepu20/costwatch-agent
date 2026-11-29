"""Back end for the CostWatch Control Center page.

The browser only ever talks to this application. In live mode it fetches data
from Prometheus, Alertmanager and Grafana on the browser's behalf. In snapshot
mode it serves saved snapshot data and screenshots while keeping local incident
reports and test investigations working.
"""
import datetime as dt
import json
import os
import re
import time
from concurrent.futures import ThreadPoolExecutor

import requests
from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import FileResponse, Response

from . import config

router = APIRouter(prefix="/api", tags=["dashboard"])

REPORT_EXTENSIONS = (".json", ".md", ".txt")
IMAGE_EXTENSIONS = (".png", ".jpg", ".jpeg", ".svg", ".webp")
UPPERCASE_WORDS = {"dfd", "iam", "ci", "cd", "aws", "ai"}
UPSTREAM_ERRORS = (requests.RequestException, RuntimeError, ValueError, KeyError)

_RE_ACCESS_KEY = re.compile(r"\b(?:AKIA|ASIA)[0-9A-Z]{16}\b")
_RE_EMAIL = re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b")
_RE_ACCOUNT_ID = re.compile(r"(?<!\d)\d{12}(?!\d)")
_RE_BEARER = re.compile(r"(?i)(Bearer\s+)[A-Za-z0-9._~+/-]{20,}=*")
_RE_PREFIXED_TOKEN = re.compile(
    r"\b(?:gsk_[A-Za-z0-9_-]{16,}|gh[pousr]_[A-Za-z0-9]{16,}|glpat-[A-Za-z0-9_-]{16,}"
    r"|xox[a-zA-Z]-[A-Za-z0-9-]{16,}|sk-[A-Za-z0-9_-]{16,}|eyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,})\b"
)
_RE_LONG_TOKEN = re.compile(
    r"(?<![A-Za-z0-9/._-])(?=[A-Za-z0-9_-]*[A-Za-z])(?=[A-Za-z0-9_-]*\d)[A-Za-z0-9_-]{32,}=*(?![A-Za-z0-9/._-])"
)


# ---------------------------------------------------------------- helpers
def redact_text(text):
    """Redact AWS account IDs, emails, access keys and token-like strings."""
    if not isinstance(text, str):
        return text
    text = _RE_ACCESS_KEY.sub("[REDACTED]", text)
    text = _RE_EMAIL.sub("[REDACTED]", text)
    text = _RE_BEARER.sub(r"\1[REDACTED]", text)
    text = _RE_PREFIXED_TOKEN.sub("[REDACTED]", text)
    text = _RE_LONG_TOKEN.sub("[REDACTED]", text)
    text = _RE_ACCOUNT_ID.sub("[REDACTED]", text)
    return text


def redact_value(value):
    """Recursively redact sensitive strings inside JSON-compatible structures."""
    if isinstance(value, str):
        return redact_text(value)
    if isinstance(value, list):
        return [redact_value(item) for item in value]
    if isinstance(value, dict):
        return {k: redact_value(v) for k, v in value.items()}
    return value


def _public(request, configured, port):
    """Address the browser should use for a tool."""
    if configured:
        return configured.rstrip("/")
    return f"{request.url.scheme}://{request.url.hostname}:{port}"


def _links(request):
    jenkins = _public(request, config.JENKINS_PUBLIC_URL, config.JENKINS_PORT)
    return {
        "prometheus": _public(request, config.PROMETHEUS_PUBLIC_URL, config.PROMETHEUS_PORT),
        "alertmanager": _public(request, config.ALERTMANAGER_PUBLIC_URL, config.ALERTMANAGER_PORT),
        "grafana": _public(request, config.GRAFANA_PUBLIC_URL, config.GRAFANA_PORT),
        "jenkins": jenkins,
        "jenkins_artifacts": f"{jenkins}/job/{config.JENKINS_JOB_NAME}/lastSuccessfulBuild/artifact/",
        "api_docs": "/docs",
        "metrics": "/metrics",
        "jenkins_configured": bool(config.JENKINS_PUBLIC_URL),
    }


def _grafana_panels(request):
    path = config.GRAFANA_PANELS_FILE
    if not os.path.isfile(path):
        return []
    try:
        with open(path, encoding="utf-8") as f:
            panels = json.load(f)
    except (OSError, ValueError):
        return []
    host = request.url.hostname
    out = []
    for p in panels if isinstance(panels, list) else []:
        if isinstance(p, dict) and p.get("url"):
            out.append({
                "title": p.get("title", "Grafana panel"),
                "height": int(p.get("height", 260)),
                "url": p["url"].replace("{host}", host),
            })
    return out


def _image_list(folder, url_prefix):
    if not os.path.isdir(folder):
        return []
    return [
        {"file": n, "title": _diagram_title(n), "url": f"{url_prefix}/{n}"}
        for n in sorted(os.listdir(folder)) if n.lower().endswith(IMAGE_EXTENSIONS)
    ]


def _grafana_images():
    folder = config.GRAFANA_IMAGES_DIR
    if not os.path.isdir(folder):
        return []
    try:
        frontend_abs = os.path.abspath(config.FRONTEND_DIR)
        folder_abs = os.path.abspath(folder)
        if os.path.commonpath([frontend_abs, folder_abs]) == frontend_abs:
            rel = os.path.relpath(folder_abs, frontend_abs).replace("\\", "/")
            prefix = "/ui" if rel == "." else f"/ui/{rel}"
        else:
            prefix = "/api/grafana-images"
    except ValueError:
        prefix = "/api/grafana-images"
    return _image_list(folder, prefix)


def _prom_query(expr):
    r = requests.get(
        f"{config.PROMETHEUS_URL}/api/v1/query",
        params={"query": expr},
        timeout=config.UPSTREAM_TIMEOUT,
    )
    r.raise_for_status()
    body = r.json()
    if body.get("status") != "success":
        raise RuntimeError(body.get("error", "Prometheus query failed"))
    return body["data"]["result"]


def _first_result(*expressions):
    for expr in expressions:
        result = _prom_query(expr)
        if result:
            return result
    return []


def _probe(name, base, path, link):
    started = time.time()
    try:
        ok = requests.get(base + path, timeout=2).status_code < 400
    except requests.RequestException:
        ok = False
    return {
        "name": name,
        "ok": ok,
        "deployed": True,
        "latency_ms": round((time.time() - started) * 1000),
        "link": link,
    }


def _diagram_title(filename):
    stem = filename.rsplit(".", 1)[0].replace("_", " ").replace("-", " ")
    return " ".join(w.upper() if w.lower() in UPPERCASE_WORDS else w.capitalize() for w in stem.split())


def _load_snapshot():
    path = config.SNAPSHOT_FILE
    if not os.path.isfile(path):
        return None, f"Snapshot file not found: {path}"
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, ValueError) as exc:
        return None, f"Invalid snapshot file ({path}): {exc}"
    if not isinstance(data, dict):
        return None, f"Invalid snapshot file ({path}): expected JSON object"
    return data, None


def _empty_costs():
    return {
        "baseline_usd": config.BASELINE_USD,
        "threshold_usd": config.BASELINE_USD * config.ALERT_MULTIPLIER,
        "multiplier": config.ALERT_MULTIPLIER,
        "daily": [],
        "services": [],
    }


def _live_status(request):
    links = _links(request)
    probes = [
        ("Prometheus", config.PROMETHEUS_URL, "/-/healthy", links["prometheus"]),
        ("Alertmanager", config.ALERTMANAGER_URL, "/-/healthy", links["alertmanager"]),
        ("Grafana", config.GRAFANA_URL, "/api/health", links["grafana"]),
    ]
    with ThreadPoolExecutor(max_workers=len(probes)) as pool:
        results = list(pool.map(lambda p: _probe(*p), probes))
    return [{"name": "CostWatch API", "ok": True, "deployed": True, "latency_ms": 0, "link": "/docs"}] + results


def _live_costs():
    empty = _empty_costs()
    try:
        # Hybrid metrics first, then the original AWS-only metrics
        daily_raw = _first_result("costwatch_daily_cost_usd", "aws_cost_latest_day_usd")
        service_raw = _first_result("costwatch_service_cost_usd", "aws_cost_service_usd")
        baseline_raw = _prom_query("aws_cost_baseline_usd")
    except UPSTREAM_ERRORS as exc:
        return {**empty, "error": f"Prometheus is not reachable: {exc}"}

    baseline = float(baseline_raw[0]["value"][1]) if baseline_raw else config.BASELINE_USD
    threshold = baseline * config.ALERT_MULTIPLIER
    daily = []
    for item in daily_raw:
        usd = float(item["value"][1])
        daily.append({
            "source": item["metric"].get("source", config.COST_SOURCE),
            "usd": usd,
            "status": "anomaly" if usd > threshold else "normal",
        })
    services = [{
        "source": item["metric"].get("source", config.COST_SOURCE),
        "service": item["metric"].get("service", "unknown"),
        "usd": float(item["value"][1]),
    } for item in service_raw]
    services.sort(key=lambda s: s["usd"], reverse=True)
    return {
        "baseline_usd": baseline,
        "threshold_usd": threshold,
        "multiplier": config.ALERT_MULTIPLIER,
        "daily": daily,
        "services": services,
        "error": None,
    }


def _live_alerts():
    out = {"prometheus": [], "alertmanager": [], "errors": {}}
    try:
        r = requests.get(f"{config.PROMETHEUS_URL}/api/v1/alerts", timeout=config.UPSTREAM_TIMEOUT)
        r.raise_for_status()
        for a in r.json()["data"]["alerts"]:
            labels = a.get("labels", {})
            out["prometheus"].append({
                "name": labels.get("alertname", "unknown"),
                "state": a.get("state", ""),
                "severity": labels.get("severity", ""),
                "source": labels.get("source", ""),
                "summary": a.get("annotations", {}).get("summary", ""),
                "active_at": a.get("activeAt"),
            })
        out["prometheus"].sort(key=lambda a: a["state"] != "firing")
    except UPSTREAM_ERRORS as exc:
        out["errors"]["prometheus"] = str(exc)
    try:
        r = requests.get(f"{config.ALERTMANAGER_URL}/api/v2/alerts", timeout=config.UPSTREAM_TIMEOUT)
        r.raise_for_status()
        for a in r.json():
            labels = a.get("labels", {})
            out["alertmanager"].append({
                "name": labels.get("alertname", "unknown"),
                "state": a.get("status", {}).get("state", ""),
                "severity": labels.get("severity", ""),
                "summary": a.get("annotations", {}).get("summary", ""),
                "started_at": a.get("startsAt"),
            })
    except UPSTREAM_ERRORS as exc:
        out["errors"]["alertmanager"] = str(exc)
    return out


def _read_local_report(path, name):
    with open(path, encoding="utf-8") as f:
        text = f.read()
    parsed = None
    if name.lower().endswith(".json"):
        try:
            parsed = json.loads(text)
        except ValueError:
            parsed = None
    return {"name": name, "content": text, "parsed": parsed}


def _local_incident_entries(include_content=False):
    folder = config.REPORT_DIR
    if not os.path.isdir(folder):
        return []
    items = []
    for name in os.listdir(folder):
        path = os.path.join(folder, name)
        if os.path.isfile(path) and name.lower().endswith(REPORT_EXTENSIONS):
            info = os.stat(path)
            entry = {
                "name": name,
                "modified": dt.datetime.fromtimestamp(info.st_mtime, dt.timezone.utc).isoformat(),
                "size": info.st_size,
            }
            if include_content:
                detail = _read_local_report(path, name)
                entry["content"] = detail["content"]
                entry["parsed"] = detail["parsed"]
            items.append(entry)
    return items


def _snapshot_incident_entries():
    snapshot, err = _load_snapshot()
    if err or not snapshot:
        return []
    entries = []
    for item in snapshot.get("incidents", []):
        if not isinstance(item, dict):
            continue
        raw_name = item.get("name", "")
        safe = os.path.basename(raw_name)
        if not safe or safe != raw_name or not safe.lower().endswith(REPORT_EXTENSIONS):
            continue
        content = item.get("content", "")
        if not isinstance(content, str):
            content = json.dumps(content, indent=2)
        parsed = item.get("parsed")
        if parsed is None and safe.lower().endswith(".json") and content:
            try:
                parsed = json.loads(content)
            except ValueError:
                parsed = None
        entries.append({
            "name": safe,
            "modified": item.get("modified", ""),
            "size": int(item.get("size", len(content.encode("utf-8")))),
            "content": content,
            "parsed": parsed,
        })
    return entries


# ---------------------------------------------------------------- endpoints
@router.get("/config")
def get_config(request: Request):
    is_snapshot = config.DASHBOARD_DATA_MODE == "snapshot"
    captured_at = None
    cost_source = config.COST_SOURCE
    baseline_usd = config.BASELINE_USD
    alert_multiplier = config.ALERT_MULTIPLIER
    if is_snapshot:
        snapshot, _ = _load_snapshot()
        if snapshot:
            captured_at = snapshot.get("captured_at")
            snap_cfg = snapshot.get("config")
            if isinstance(snap_cfg, dict):
                cost_source = snap_cfg.get("cost_source", cost_source)
                baseline_usd = float(snap_cfg.get("baseline_usd", baseline_usd))
                alert_multiplier = float(snap_cfg.get("alert_multiplier", alert_multiplier))
    return {
        "data_mode": config.DASHBOARD_DATA_MODE,
        "captured_at": captured_at,
        "cost_source": cost_source,
        "baseline_usd": baseline_usd,
        "alert_multiplier": alert_multiplier,
        "refresh_seconds": config.DASHBOARD_REFRESH_SECONDS,
        "links": _links(request),
        "grafana_panels": [] if is_snapshot else _grafana_panels(request),
        "grafana_images": _grafana_images() if is_snapshot else [],
    }


@router.get("/status")
def status(request: Request):
    if config.DASHBOARD_DATA_MODE == "snapshot":
        links = _links(request)
        return [
            {"name": "CostWatch API", "ok": True, "deployed": True, "latency_ms": 0, "link": "/docs"},
            {"name": "Prometheus", "ok": False, "deployed": False, "latency_ms": None, "link": links["prometheus"]},
            {"name": "Alertmanager", "ok": False, "deployed": False, "latency_ms": None, "link": links["alertmanager"]},
            {"name": "Grafana", "ok": False, "deployed": False, "latency_ms": None, "link": links["grafana"]},
        ]
    return _live_status(request)


@router.get("/costs")
def costs():
    if config.DASHBOARD_DATA_MODE == "snapshot":
        snapshot, err = _load_snapshot()
        empty = _empty_costs()
        if err:
            return {**empty, "error": err}
        data = snapshot.get("costs")
        if not isinstance(data, dict):
            return {**empty, "error": "Snapshot file does not contain cost data."}
        return {
            "baseline_usd": float(data.get("baseline_usd", empty["baseline_usd"])),
            "threshold_usd": float(data.get("threshold_usd", empty["threshold_usd"])),
            "multiplier": float(data.get("multiplier", empty["multiplier"])),
            "daily": data.get("daily", []),
            "services": data.get("services", []),
            "error": data.get("error"),
        }
    return _live_costs()


@router.get("/alerts")
def alerts():
    if config.DASHBOARD_DATA_MODE == "snapshot":
        snapshot, err = _load_snapshot()
        if err:
            return {"prometheus": [], "alertmanager": [], "errors": {"snapshot": err}}
        data = snapshot.get("alerts")
        if not isinstance(data, dict):
            return {"prometheus": [], "alertmanager": [], "errors": {"snapshot": "Snapshot file does not contain alert data."}}
        return {
            "prometheus": data.get("prometheus", []),
            "alertmanager": data.get("alertmanager", []),
            "errors": data.get("errors", {}),
        }
    return _live_alerts()


@router.get("/incidents")
def incidents():
    merged = {}
    if config.DASHBOARD_DATA_MODE == "snapshot":
        for item in _snapshot_incident_entries():
            merged[item["name"]] = {
                "name": item["name"],
                "modified": item["modified"],
                "size": item["size"],
            }
    for item in _local_incident_entries(include_content=False):
        merged[item["name"]] = item
    return sorted(merged.values(), key=lambda i: i["modified"], reverse=True)


@router.get("/incidents/{name}")
def incident(name: str):
    safe = os.path.basename(name)
    if safe != name or not safe.lower().endswith(REPORT_EXTENSIONS):
        raise HTTPException(status_code=404, detail="Report not found")
    path = os.path.join(config.REPORT_DIR, safe)
    if os.path.isfile(path):
        return _read_local_report(path, safe)
    if config.DASHBOARD_DATA_MODE == "snapshot":
        for item in _snapshot_incident_entries():
            if item["name"] == safe:
                return {"name": safe, "content": item["content"], "parsed": item["parsed"]}
    raise HTTPException(status_code=404, detail="Report not found")


@router.get("/diagrams")
def diagrams():
    return _image_list(os.path.join(config.FRONTEND_DIR, "assets", "diagrams"), "/ui/assets/diagrams")


@router.get("/grafana-images/{name}", include_in_schema=False)
def grafana_image_file(name: str):
    safe = os.path.basename(name)
    if safe != name or not safe.lower().endswith(IMAGE_EXTENSIONS):
        raise HTTPException(status_code=404, detail="Image not found")
    path = os.path.join(config.GRAFANA_IMAGES_DIR, safe)
    if not os.path.isfile(path):
        raise HTTPException(status_code=404, detail="Image not found")
    return FileResponse(path)


@router.get("/snapshot/export")
def export_snapshot(request: Request):
    if config.DASHBOARD_DATA_MODE != "live":
        raise HTTPException(status_code=400, detail="Snapshot export is only available in live mode")
    costs_data = _live_costs()
    if costs_data.get("error"):
        raise HTTPException(status_code=503, detail=costs_data["error"])
    alerts_data = _live_alerts()
    prom_err = alerts_data.get("errors", {}).get("prometheus")
    if prom_err:
        raise HTTPException(status_code=503, detail=f"Prometheus is not reachable: {prom_err}")

    local_reports = sorted(
        _local_incident_entries(include_content=True),
        key=lambda i: i["modified"],
        reverse=True,
    )
    payload = {
        "schema_version": 1,
        "captured_at": dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "config": {
            "cost_source": config.COST_SOURCE,
            "baseline_usd": config.BASELINE_USD,
            "alert_multiplier": config.ALERT_MULTIPLIER,
        },
        "status": _live_status(request),
        "costs": costs_data,
        "alerts": alerts_data,
        "incidents": local_reports,
    }
    redacted = redact_value(payload)
    return Response(
        content=json.dumps(redacted, indent=2),
        media_type="application/json",
        headers={"Content-Disposition": 'attachment; filename="costwatch-snapshot.json"'},
    )
