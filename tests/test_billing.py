from datetime import date

from costwatch import billing, config


class _FakeCostExplorer:
    def __init__(self):
        self.calls = 0

    def get_cost_and_usage(self, **kwargs):
        self.calls += 1
        return {
            "ResultsByTime": [
                {
                    "TimePeriod": {"Start": "2026-11-28"},
                    "Groups": [
                        {
                            "Keys": ["Amazon EC2"],
                            "Metrics": {"UnblendedCost": {"Amount": "2.3456"}},
                        }
                    ],
                }
            ]
        }


class _FakeSession:
    def __init__(self, ce):
        self._ce = ce

    def client(self, service_name, region_name=None):
        assert service_name == "ce"
        return self._ce


def test_fetch_aws_costs_uses_cache_within_ttl(monkeypatch):
    billing.clear_aws_cache()
    ce = _FakeCostExplorer()
    monkeypatch.setattr(billing, "get_aws_session", lambda: _FakeSession(ce))
    monkeypatch.setattr(config, "AWS_COST_CACHE_SECONDS", 21600)

    first = billing.fetch_aws_costs(date(2026, 11, 20), date(2026, 11, 29))
    second = billing.fetch_aws_costs(date(2026, 11, 20), date(2026, 11, 29))

    assert ce.calls == 1
    assert first == second
    assert first[0]["service"] == "Amazon EC2"
    assert first[0]["usd"] == 2.3456

    # Mutating returned copy must not corrupt cached entry
    first[0]["usd"] = 999.0
    third = billing.fetch_aws_costs(date(2026, 11, 20), date(2026, 11, 29))
    assert third[0]["usd"] == 2.3456
    assert ce.calls == 1


def test_fetch_aws_costs_refreshes_when_ttl_expired_or_cleared(monkeypatch):
    billing.clear_aws_cache()
    ce = _FakeCostExplorer()
    monkeypatch.setattr(billing, "get_aws_session", lambda: _FakeSession(ce))
    monkeypatch.setattr(config, "AWS_COST_CACHE_SECONDS", 60)

    now = [1000.0]
    monkeypatch.setattr(billing.time, "monotonic", lambda: now[0])

    billing.fetch_aws_costs(date(2026, 11, 20), date(2026, 11, 29))
    assert ce.calls == 1

    now[0] = 1030.0
    billing.fetch_aws_costs(date(2026, 11, 20), date(2026, 11, 29))
    assert ce.calls == 1

    now[0] = 1061.0
    billing.fetch_aws_costs(date(2026, 11, 20), date(2026, 11, 29))
    assert ce.calls == 2

    billing.clear_aws_cache()
    billing.fetch_aws_costs(date(2026, 11, 20), date(2026, 11, 29))
    assert ce.calls == 3


def test_fetch_aws_costs_bypasses_cache_when_ttl_zero(monkeypatch):
    billing.clear_aws_cache()
    ce = _FakeCostExplorer()
    monkeypatch.setattr(billing, "get_aws_session", lambda: _FakeSession(ce))
    monkeypatch.setattr(config, "AWS_COST_CACHE_SECONDS", 0)

    billing.fetch_aws_costs(date(2026, 11, 20), date(2026, 11, 29))
    billing.fetch_aws_costs(date(2026, 11, 20), date(2026, 11, 29))
    assert ce.calls == 2
