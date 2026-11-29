
from collections import defaultdict

from prometheus_client import Gauge

from . import billing, config


# Existing metrics — preserved for compatibility with Grafana
# dashboards and Prometheus alert rules.
COST_LATEST = Gauge(
    "aws_cost_latest_day_usd",
    "Total actual AWS cost for the latest available day",
)

COST_BASELINE = Gauge(
    "aws_cost_baseline_usd",
    "Configured daily cost baseline",
)

COST_SERVICE = Gauge(
    "aws_cost_service_usd",
    "Latest-day actual AWS cost per service",
    ["service"],
)


# New source-aware billing metrics.
BILLING_DAILY = Gauge(
    "costwatch_daily_cost_usd",
    "Latest available daily cost grouped by source",
    ["source"],
)

BILLING_MONTHLY = Gauge(
    "costwatch_monthly_cost_usd",
    "Monthly billing cost grouped by source",
    ["month", "source"],
)

BILLING_SERVICE = Gauge(
    "costwatch_service_cost_usd",
    "Latest available daily service cost grouped by source",
    ["service", "source"],
)


def refresh():
    """Refresh billing metrics for Prometheus."""

    rows = billing.get_billing_costs()

    COST_BASELINE.set(config.BASELINE_USD)

    # Reset source-aware metrics before repopulating them.
    BILLING_DAILY.clear()
    BILLING_MONTHLY.clear()
    BILLING_SERVICE.clear()

    # Preserve the legacy AWS service metric.
    COST_SERVICE.clear()

    if not rows:
        COST_LATEST.set(0)
        return

    # Find the latest available date independently for each source.
    latest_dates = {}

    for record in rows:
        source = record["source"]
        record_date = record["date"]

        if (
            source not in latest_dates
            or record_date > latest_dates[source]
        ):
            latest_dates[source] = record_date

    # Calculate latest daily totals and latest service costs.
    daily_totals = defaultdict(float)
    service_totals = defaultdict(float)

    # Calculate monthly totals across the available records.
    monthly_totals = defaultdict(float)

    for record in rows:
        source = record["source"]
        service = record["service"]
        record_date = record["date"]
        cost = float(record["usd"])

        month = record_date[:7]

        monthly_totals[(month, source)] += cost

        if record_date == latest_dates[source]:
            daily_totals[source] += cost
            service_totals[(service, source)] += cost

    # Export latest daily totals by source.
    for source, cost in daily_totals.items():
        BILLING_DAILY.labels(source=source).set(cost)

    # Export monthly totals by month and source.
    for (month, source), cost in monthly_totals.items():
        BILLING_MONTHLY.labels(
            month=month,
            source=source,
        ).set(round(cost, 4))

    # Export latest service costs by source.
    for (service, source), cost in service_totals.items():
        BILLING_SERVICE.labels(
            service=service,
            source=source,
        ).set(cost)

    # Maintain legacy AWS-only metrics.
    aws_latest = latest_dates.get("aws")

    if aws_latest is None:
        COST_LATEST.set(0)
    else:
        aws_daily_total = daily_totals.get("aws", 0.0)
        COST_LATEST.set(aws_daily_total)

        for (service, source), cost in service_totals.items():
            if source == "aws":
                COST_SERVICE.labels(service=service).set(cost)
