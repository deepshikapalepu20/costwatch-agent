import json

import requests
from fastapi.testclient import TestClient

from costwatch import config, dashboard
from costwatch.main import app

client = TestClient(app)


class FakeResponse:
    def __init__(self, payload, status=200):
        self._payload = payload
        self.status_code = status

    def json(self):
        return self._payload

    def raise_for_status(self):
        if self.status_code >= 400:
            raise requests.HTTPError(str(self.status_code))


def _vector(*items):
    return FakeResponse({"status": "success", "data": {"result": list(items)}})


def fake_get(url, params=None, timeout=None):
    if "/api/v1/query" in url:
        q = params["query"]
        if q == "costwatch_daily_cost_usd":
            return _vector({"metric": {"source": "demo"}, "value": [0, "5.7085"]},
                           {"metric": {"source": "aws"}, "value": [0, "0"]})
        if q == "costwatch_service_cost_usd":
            return _vector({"metric": {"source": "demo", "service": "EC2"}, "value": [0, "3.0002"]},
                           {"metric": {"source": "demo", "service": "RDS"}, "value": [0, "1.4824"]})
        if q == "aws_cost_baseline_usd":
            return _vector({"metric": {}, "value": [0, "1"]})
        return _vector()
    if url.endswith("/api/v1/alerts"):
        return FakeResponse({"data": {"alerts": [{
            "labels": {"alertname": "BillingCostAboveBaseline", "severity": "warning", "source": "demo"},
            "annotations": {"summary": "Daily demo cost is above the baseline"},
            "state": "firing", "activeAt": "2026-11-20T10:00:00Z"}]}})
    if url.endswith("/api/v2/alerts"):
        return FakeResponse([{"labels": {"alertname": "BillingCostAboveBaseline", "severity": "warning"},
                              "annotations": {}, "status": {"state": "active"},
                              "startsAt": "2026-11-20T10:00:00Z"}])
    return FakeResponse({}, 200)


def raise_connection_error(*args, **kwargs):
    raise requests.ConnectionError("connection refused")


def _sample_snapshot():
    return {
        "schema_version": 1,
        "captured_at": "2026-11-28T10:15:00Z",
        "config": {"cost_source": "demo", "baseline_usd": 1.0, "alert_multiplier": 1.5},
        "status": [{"name": "CostWatch API", "ok": True, "deployed": True, "latency_ms": 0, "link": "/docs"}],
        "costs": {
            "baseline_usd": 1.0,
            "threshold_usd": 1.5,
            "multiplier": 1.5,
            "daily": [{"source": "demo", "usd": 5.71, "status": "anomaly"}],
            "services": [{"source": "demo", "service": "Amazon EC2", "usd": 3.0}],
            "error": None,
        },
        "alerts": {
            "prometheus": [{"name": "BillingCostAboveBaseline", "state": "firing", "severity": "warning",
                            "source": "demo", "summary": "Above threshold", "active_at": "2026-11-28T10:10:00Z"}],
            "alertmanager": [{"name": "BillingCostAboveBaseline", "state": "active", "severity": "warning",
                              "summary": "Above threshold", "started_at": "2026-11-28T10:11:00Z"}],
            "errors": {},
        },
        "incidents": [
            {
                "name": "snap-only.json",
                "modified": "2026-11-28T09:00:00+00:00",
                "size": 30,
                "content": json.dumps({"summary": "From snapshot"}),
                "parsed": {"summary": "From snapshot"},
            },
            {
                "name": "shared.json",
                "modified": "2026-11-28T09:30:00+00:00",
                "size": 30,
                "content": json.dumps({"summary": "Snapshot version"}),
                "parsed": {"summary": "Snapshot version"},
            },
        ],
    }


# ---------------------------------------------------------------- live mode
def test_config_contains_links_and_settings(monkeypatch):
    monkeypatch.setattr(config, "DASHBOARD_DATA_MODE", "live")
    body = client.get("/api/config").json()
    assert body["data_mode"] == "live"
    assert body["captured_at"] is None
    assert body["links"]["grafana"].startswith("http")
    assert body["refresh_seconds"] == config.DASHBOARD_REFRESH_SECONDS
    assert "grafana_panels" in body
    assert body["grafana_images"] == []


def test_costs_marks_demo_as_anomaly_and_aws_as_normal(monkeypatch):
    monkeypatch.setattr(config, "DASHBOARD_DATA_MODE", "live")
    monkeypatch.setattr("costwatch.dashboard.requests.get", fake_get)
    body = client.get("/api/costs").json()
    assert body["threshold_usd"] == 1.0 * config.ALERT_MULTIPLIER
    by_source = {d["source"]: d["status"] for d in body["daily"]}
    assert by_source == {"demo": "anomaly", "aws": "normal"}
    assert body["services"][0]["service"] == "EC2"


def test_costs_reports_error_when_prometheus_is_down(monkeypatch):
    monkeypatch.setattr(config, "DASHBOARD_DATA_MODE", "live")
    monkeypatch.setattr("costwatch.dashboard.requests.get", raise_connection_error)
    body = client.get("/api/costs").json()
    assert "not reachable" in body["error"]
    assert body["daily"] == []


def test_alerts_from_prometheus_and_alertmanager(monkeypatch):
    monkeypatch.setattr(config, "DASHBOARD_DATA_MODE", "live")
    monkeypatch.setattr("costwatch.dashboard.requests.get", fake_get)
    body = client.get("/api/alerts").json()
    assert body["prometheus"][0]["state"] == "firing"
    assert body["alertmanager"][0]["state"] == "active"
    assert body["errors"] == {}


def test_status_lists_every_service(monkeypatch):
    monkeypatch.setattr(config, "DASHBOARD_DATA_MODE", "live")
    monkeypatch.setattr("costwatch.dashboard.requests.get", fake_get)
    names = [s["name"] for s in client.get("/api/status").json()]
    assert names == ["CostWatch API", "Prometheus", "Alertmanager", "Grafana"]


def test_incidents_list_and_read(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DASHBOARD_DATA_MODE", "live")
    monkeypatch.setattr(config, "REPORT_DIR", str(tmp_path))
    (tmp_path / "incident-1.json").write_text(json.dumps({"analysis": "EC2 spend rose"}))
    (tmp_path / "ignore.exe").write_text("x")
    listing = client.get("/api/incidents").json()
    assert [i["name"] for i in listing] == ["incident-1.json"]
    detail = client.get("/api/incidents/incident-1.json").json()
    assert detail["parsed"]["analysis"] == "EC2 spend rose"


def test_incident_rejects_bad_names(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "REPORT_DIR", str(tmp_path))
    assert client.get("/api/incidents/missing.json").status_code == 404
    assert client.get("/api/incidents/..%2Fsecret.json").status_code == 404
    assert client.get("/api/incidents/run.exe").status_code == 404


def test_page_is_served():
    r = client.get("/ui/")
    assert r.status_code == 200
    assert "CostWatch" in r.text


# ---------------------------------------------------------------- snapshot mode
def test_snapshot_config_and_grafana_images(tmp_path, monkeypatch):
    snap_file = tmp_path / "snapshot.json"
    snap_file.write_text(json.dumps(_sample_snapshot()), encoding="utf-8")
    img_dir = tmp_path / "grafana_imgs"
    img_dir.mkdir()
    (img_dir / "cost_panel.png").write_bytes(b"png")
    (img_dir / "README.txt").write_text("ignore")

    monkeypatch.setattr(config, "DASHBOARD_DATA_MODE", "snapshot")
    monkeypatch.setattr(config, "SNAPSHOT_FILE", str(snap_file))
    monkeypatch.setattr(config, "GRAFANA_IMAGES_DIR", str(img_dir))

    body = client.get("/api/config").json()
    assert body["data_mode"] == "snapshot"
    assert body["captured_at"] == "2026-11-28T10:15:00Z"
    assert body["grafana_panels"] == []
    assert [i["title"] for i in body["grafana_images"]] == ["Cost Panel"]
    img_res = client.get(body["grafana_images"][0]["url"])
    assert img_res.status_code == 200


def test_snapshot_status_marks_other_tools_not_deployed(monkeypatch):
    monkeypatch.setattr(config, "DASHBOARD_DATA_MODE", "snapshot")
    monkeypatch.setattr("costwatch.dashboard.requests.get", raise_connection_error)
    items = client.get("/api/status").json()
    by_name = {i["name"]: i for i in items}
    assert by_name["CostWatch API"]["ok"] is True
    assert by_name["CostWatch API"]["deployed"] is True
    for tool in ("Prometheus", "Alertmanager", "Grafana"):
        assert by_name[tool]["deployed"] is False
        assert by_name[tool]["ok"] is False


def test_snapshot_costs_and_alerts_return_saved_data(tmp_path, monkeypatch):
    snap_file = tmp_path / "snapshot.json"
    snap_file.write_text(json.dumps(_sample_snapshot()), encoding="utf-8")
    monkeypatch.setattr(config, "DASHBOARD_DATA_MODE", "snapshot")
    monkeypatch.setattr(config, "SNAPSHOT_FILE", str(snap_file))
    monkeypatch.setattr("costwatch.dashboard.requests.get", raise_connection_error)

    costs = client.get("/api/costs").json()
    assert costs["error"] is None
    assert costs["daily"][0]["usd"] == 5.71
    assert costs["services"][0]["service"] == "Amazon EC2"

    alerts = client.get("/api/alerts").json()
    assert alerts["errors"] == {}
    assert alerts["prometheus"][0]["state"] == "firing"
    assert alerts["alertmanager"][0]["state"] == "active"


def test_snapshot_missing_and_invalid_file_return_200_with_error(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DASHBOARD_DATA_MODE", "snapshot")
    monkeypatch.setattr(config, "SNAPSHOT_FILE", str(tmp_path / "missing.json"))

    r_costs = client.get("/api/costs")
    assert r_costs.status_code == 200
    assert "not found" in r_costs.json()["error"].lower()

    r_alerts = client.get("/api/alerts")
    assert r_alerts.status_code == 200
    assert "snapshot" in r_alerts.json()["errors"]

    bad_file = tmp_path / "bad.json"
    bad_file.write_text("{not valid json", encoding="utf-8")
    monkeypatch.setattr(config, "SNAPSHOT_FILE", str(bad_file))

    r_costs_bad = client.get("/api/costs")
    assert r_costs_bad.status_code == 200
    assert "invalid snapshot" in r_costs_bad.json()["error"].lower()

    r_alerts_bad = client.get("/api/alerts")
    assert r_alerts_bad.status_code == 200
    assert "invalid snapshot" in r_alerts_bad.json()["errors"]["snapshot"].lower()


def test_snapshot_incidents_merge_and_server_wins(tmp_path, monkeypatch):
    snap_file = tmp_path / "snapshot.json"
    snap_file.write_text(json.dumps(_sample_snapshot()), encoding="utf-8")
    report_dir = tmp_path / "reports"
    report_dir.mkdir()
    (report_dir / "shared.json").write_text(json.dumps({"summary": "Server version"}), encoding="utf-8")
    (report_dir / "server-only.json").write_text(json.dumps({"summary": "Only on server"}), encoding="utf-8")

    monkeypatch.setattr(config, "DASHBOARD_DATA_MODE", "snapshot")
    monkeypatch.setattr(config, "SNAPSHOT_FILE", str(snap_file))
    monkeypatch.setattr(config, "REPORT_DIR", str(report_dir))

    listing = client.get("/api/incidents").json()
    names = [i["name"] for i in listing]
    assert len(names) == len(set(names)) == 3
    assert set(names) == {"snap-only.json", "shared.json", "server-only.json"}

    shared = client.get("/api/incidents/shared.json").json()
    assert shared["parsed"]["summary"] == "Server version"
    snap_only = client.get("/api/incidents/snap-only.json").json()
    assert snap_only["parsed"]["summary"] == "From snapshot"
    assert client.get("/api/incidents/..%2Fsnap-only.json").status_code == 404


# ---------------------------------------------------------------- export & redaction
def test_redaction_strips_sensitive_values_and_keeps_timestamps():
    fake_ak = "AKIA" + "1234567890ABCDEF"
    fake_groq = "gsk_" + "AbCdEfGhIjKlMnOpQrStUvWxYz123456"
    fake_jwt = "eyJhbGci" + "OiJIUzI1NiJ9.abcdef1234567890.sig1234567890"
    fake_email = "alert-ops" + "@" + "example.com"
    fake_raw = "tok" + "9a8b7c6d5e4f3g2h1i0j9k8l7m6n5o4p"
    sample = {
        "captured_at": "2026-11-28T10:15:00Z",
        "filename": "incident_20261128_101500_abcdef12.json",
        "account": "Account 123456789012 had spend",
        "owner": fake_email,
        "key": fake_ak,
        "groq": fake_groq,
        "bearer": "Bearer " + fake_jwt,
        "raw_token": fake_raw,
    }
    redacted = dashboard.redact_value(sample)
    assert redacted["captured_at"] == "2026-11-28T10:15:00Z"
    assert redacted["filename"] == "incident_20261128_101500_abcdef12.json"
    assert "123456789012" not in redacted["account"]
    assert "example.com" not in redacted["owner"]
    assert "AKIA" not in redacted["key"]
    assert "gsk_" not in redacted["groq"]
    assert "eyJhbGci" not in redacted["bearer"]
    assert "tok9a8b" not in redacted["raw_token"]
    assert "[REDACTED]" in redacted["account"]


def test_export_snapshot_in_live_mode_redacts_and_downloads(tmp_path, monkeypatch):
    fake_ak = "AKIA" + "ABCDEFGHIJKLMNOP"
    fake_email = "user" + "@" + "example.org"
    report_dir = tmp_path / "reports"
    report_dir.mkdir()
    (report_dir / "incident-1.json").write_text(
        json.dumps({"owner": fake_email, "account": "999988887777", "key": fake_ak}),
        encoding="utf-8",
    )
    monkeypatch.setattr(config, "DASHBOARD_DATA_MODE", "live")
    monkeypatch.setattr(config, "REPORT_DIR", str(report_dir))
    monkeypatch.setattr("costwatch.dashboard.requests.get", fake_get)

    res = client.get("/api/snapshot/export")
    assert res.status_code == 200
    assert "costwatch-snapshot.json" in res.headers.get("content-disposition", "")
    text = res.text
    assert fake_email not in text
    assert "999988887777" not in text
    assert fake_ak not in text
    body = res.json()
    assert body["schema_version"] == 1
    assert body["costs"]["daily"][0]["usd"] == 5.7085
    assert body["incidents"][0]["name"] == "incident-1.json"


def test_export_snapshot_fails_cleanly_when_prometheus_down_or_in_snapshot_mode(monkeypatch):
    monkeypatch.setattr(config, "DASHBOARD_DATA_MODE", "live")
    monkeypatch.setattr("costwatch.dashboard.requests.get", raise_connection_error)
    assert client.get("/api/snapshot/export").status_code == 503

    monkeypatch.setattr(config, "DASHBOARD_DATA_MODE", "snapshot")
    assert client.get("/api/snapshot/export").status_code == 400
