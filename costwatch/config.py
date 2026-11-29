
import os
from dotenv import load_dotenv

load_dotenv()

AWS_PROFILE   = os.getenv("AWS_PROFILE", "").strip()
AWS_REGION    = os.getenv("AWS_REGION", "us-east-1")
GROQ_API_KEY  = os.getenv("GROQ_API_KEY", "")
GROQ_MODEL    = os.getenv("GROQ_MODEL", "llama-3.3-70b-versatile")
OLLAMA_URL    = os.getenv("OLLAMA_URL", "http://localhost:11434")
OLLAMA_MODEL  = os.getenv("OLLAMA_MODEL", "qwen2.5:3b")
POLL_INTERVAL = int(os.getenv("POLL_INTERVAL_SECONDS", "21600"))
AWS_COST_CACHE_SECONDS = int(os.getenv("AWS_COST_CACHE_SECONDS", "21600"))
BASELINE_USD  = float(os.getenv("BASELINE_DAILY_USD", "1.00"))
LOOKBACK_DAYS = int(os.getenv("LOOKBACK_DAYS", "7"))
SIMULATE      = os.getenv("SIMULATE_ANOMALY", "false").lower() == "true"
REPORT_DIR    = os.getenv("REPORT_DIR", "reports")
# Billing data source: demo, aws, or hybrid ("mock" is accepted as an alias for "demo")
COST_SOURCE = os.getenv("COST_SOURCE", "demo").strip().lower()
if COST_SOURCE == "mock":
    COST_SOURCE = "demo"

if COST_SOURCE not in {"demo", "aws", "hybrid"}:
    raise ValueError(
        "COST_SOURCE must be one of: demo, aws, hybrid"
    )

# ---- Dashboard (front end) settings ----
DASHBOARD_DATA_MODE = os.getenv("DASHBOARD_DATA_MODE", "live").strip().lower()
if DASHBOARD_DATA_MODE not in {"live", "snapshot"}:
    raise ValueError("DASHBOARD_DATA_MODE must be one of: live, snapshot")

SNAPSHOT_FILE      = os.getenv("SNAPSHOT_FILE", "snapshots/snapshot.json")
GRAFANA_IMAGES_DIR = os.getenv("GRAFANA_IMAGES_DIR", "frontend/assets/grafana")
# Internal addresses: used by the API container to reach the other containers.
PROMETHEUS_URL   = os.getenv("PROMETHEUS_URL", "http://prometheus:9090")
ALERTMANAGER_URL = os.getenv("ALERTMANAGER_URL", "http://alertmanager:9093")
GRAFANA_URL      = os.getenv("GRAFANA_URL", "http://grafana:3000")

# Public addresses: used by the browser for links. Leave empty to build them
# from the address the page was opened on plus the port numbers below.
PROMETHEUS_PUBLIC_URL   = os.getenv("PROMETHEUS_PUBLIC_URL", "")
ALERTMANAGER_PUBLIC_URL = os.getenv("ALERTMANAGER_PUBLIC_URL", "")
GRAFANA_PUBLIC_URL      = os.getenv("GRAFANA_PUBLIC_URL", "")
JENKINS_PUBLIC_URL      = os.getenv("JENKINS_PUBLIC_URL", "")
PROMETHEUS_PORT   = os.getenv("PROMETHEUS_PORT", "9090")
ALERTMANAGER_PORT = os.getenv("ALERTMANAGER_PORT", "9093")
GRAFANA_PORT      = os.getenv("GRAFANA_PORT", "3000")
JENKINS_PORT      = os.getenv("JENKINS_PORT", "8080")
JENKINS_JOB_NAME  = os.getenv("JENKINS_JOB_NAME", "costwatch")

# Must match the multiplier used in prometheus/rules/cost_rules.yml
ALERT_MULTIPLIER          = float(os.getenv("ALERT_MULTIPLIER", "1.5"))
DASHBOARD_REFRESH_SECONDS = int(os.getenv("DASHBOARD_REFRESH_SECONDS", "15"))
UPSTREAM_TIMEOUT          = float(os.getenv("UPSTREAM_TIMEOUT_SECONDS", "3"))
GRAFANA_PANELS_FILE       = os.getenv("GRAFANA_PANELS_FILE", "config/grafana_panels.json")
FRONTEND_DIR              = os.getenv("FRONTEND_DIR", "frontend")
