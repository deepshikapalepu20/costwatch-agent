import json

from costwatch import billing, config, investigator, llm


def test_investigator_skips_resolved_alerts(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "REPORT_DIR", str(tmp_path))
    called = []
    monkeypatch.setattr(llm, "ask", lambda prompt: called.append(prompt) or "analysis")

    results = investigator.run({
        "alerts": [
            {
                "status": "resolved",
                "labels": {"alertname": "BillingCostAboveBaseline"},
                "annotations": {"summary": "Resolved"},
            }
        ]
    })

    assert results == []
    assert called == []
    assert list(tmp_path.iterdir()) == []


def test_investigator_langgraph_gathers_source_labeled_costs_and_saves_report(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "REPORT_DIR", str(tmp_path))
    monkeypatch.setattr(config, "COST_SOURCE", "hybrid")
    monkeypatch.setattr(config, "BASELINE_USD", 1.0)
    monkeypatch.setattr(config, "ALERT_MULTIPLIER", 1.5)

    sample_rows = [
        {"date": "2026-11-28", "service": "Amazon EC2", "usd": 3.0, "source": "demo"},
        {"date": "2026-11-28", "service": "Amazon RDS", "usd": 1.48, "source": "demo"},
        {"date": "2026-11-28", "service": "AWS Glue", "usd": 0.0, "source": "aws"},
    ]
    monkeypatch.setattr(billing, "get_billing_costs", lambda: sample_rows)

    prompts = []

    def fake_ask(prompt):
        prompts.append(prompt)
        return "Grounded root cause: Amazon EC2 ($3.00) in synthetic demo data."

    monkeypatch.setattr(llm, "ask", fake_ask)

    results = investigator.run({
        "alerts": [
            {
                "status": "firing",
                "labels": {"alertname": "BillingCostAboveBaseline", "severity": "warning"},
                "annotations": {"summary": "Daily cost above baseline"},
            }
        ]
    })

    assert len(results) == 1
    assert len(prompts) == 1
    prompt = prompts[0]
    assert "Amazon EC2" in prompt
    assert "Synthetic sample dataset" in prompt
    assert "4.48" in prompt
    assert '"aws"' in prompt

    report_files = list(tmp_path.glob("incident_*.json"))
    assert len(report_files) == 1
    saved = json.loads(report_files[0].read_text(encoding="utf-8"))
    assert saved["cost_context"]["sources"]["demo"]["is_synthetic"] is True
    assert saved["cost_context"]["sources"]["demo"]["latest_daily_usd"] == 4.48
    assert saved["cost_context"]["sources"]["aws"]["is_synthetic"] is False
    assert "Grounded root cause" in saved["investigation"]


def test_investigator_handles_billing_error_gracefully(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "REPORT_DIR", str(tmp_path))
    monkeypatch.setattr(billing, "get_billing_costs", lambda: (_ for _ in ()).throw(RuntimeError("AWS offline")))
    monkeypatch.setattr(llm, "ask", lambda prompt: "Fallback analysis")

    results = investigator.run({
        "alerts": [{"status": "firing", "labels": {"alertname": "ManualTest"}, "annotations": {}}]
    })

    assert len(results) == 1
    assert results[0]["cost_context"]["billing_error"] == "AWS offline"
    assert results[0]["investigation"] == "Fallback analysis"
