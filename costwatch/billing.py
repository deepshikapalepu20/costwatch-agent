
import csv
import threading
import time
from datetime import date, timedelta
from pathlib import Path

from .cost_data import get_aws_session

_AWS_CACHE = {}
_AWS_CACHE_LOCK = threading.Lock()


def clear_aws_cache():
    """Clear the cached AWS Cost Explorer responses."""
    with _AWS_CACHE_LOCK:
        _AWS_CACHE.clear()


DATA_DIR = Path(__file__).resolve().parent.parent / "data"

DEMO_FILE = DATA_DIR / "historical_costs.csv"
AWS_EXPORT_FILE = DATA_DIR / "aws_costs.csv"


def load_demo_costs(start_date=None, end_date=None):
    """Load historical demo billing records from CSV."""

    if isinstance(start_date, str):
        start_date = date.fromisoformat(start_date)

    if isinstance(end_date, str):
        end_date = date.fromisoformat(end_date)

    if start_date and end_date and start_date > end_date:
        raise ValueError("start_date cannot be later than end_date")

    if not DEMO_FILE.is_file():
        raise FileNotFoundError(f"Demo CSV not found: {DEMO_FILE}")

    records = []

    with open(DEMO_FILE, "r", newline="", encoding="utf-8") as file:
        reader = csv.DictReader(file)

        required = {"date", "service", "cost_usd", "source"}

        if not required.issubset(reader.fieldnames or []):
            raise ValueError("Demo CSV has missing columns")

        for row_number, row in enumerate(reader, start=2):
            try:
                record_date = date.fromisoformat(row["date"])
                service = row["service"].strip()
                cost = float(row["cost_usd"])
                source = row["source"].strip()

                if not service or not source or cost < 0:
                    raise ValueError("Invalid service, source or cost")

            except (ValueError, TypeError) as exc:
                raise ValueError(
                    f"Invalid demo CSV row {row_number}: {exc}"
                ) from exc

            if start_date and record_date < start_date:
                continue

            if end_date and record_date > end_date:
                continue

            records.append({
                "date": record_date.isoformat(),
                "service": service,
                "usd": round(cost, 4),
                "source": source,
            })

    return records


def fetch_aws_costs(start_date=None, end_date=None):
    """
    Retrieve actual daily AWS costs grouped by service.

    start_date is inclusive.
    end_date is exclusive, following AWS Cost Explorer conventions.
    """

    today = date.today()

    if end_date is None:
        end_date = today

    if start_date is None:
        start_date = end_date - timedelta(days=365)

    if isinstance(start_date, str):
        start_date = date.fromisoformat(start_date)

    if isinstance(end_date, str):
        end_date = date.fromisoformat(end_date)

    if start_date >= end_date:
        raise ValueError("start_date must be earlier than end_date")

    from . import config

    ttl = max(0, int(getattr(config, "AWS_COST_CACHE_SECONDS", 21600)))
    cache_key = (start_date, end_date)
    if ttl > 0:
        with _AWS_CACHE_LOCK:
            cached = _AWS_CACHE.get(cache_key)
            if cached and (time.monotonic() - cached[0]) < ttl:
                return [dict(row) for row in cached[1]]

    session = get_aws_session()

    # Cost Explorer is accessed through us-east-1.
    ce = session.client("ce", region_name="us-east-1")

    response = ce.get_cost_and_usage(
        TimePeriod={
            "Start": start_date.isoformat(),
            "End": end_date.isoformat(),
        },
        Granularity="DAILY",
        Metrics=["UnblendedCost"],
        GroupBy=[
            {
                "Type": "DIMENSION",
                "Key": "SERVICE",
            }
        ],
    )

    records = []

    while True:
        for day in response.get("ResultsByTime", []):
            record_date = day["TimePeriod"]["Start"]

            for group in day.get("Groups", []):
                records.append({
                    "date": record_date,
                    "service": group["Keys"][0],
                    "usd": round(
                        float(
                            group["Metrics"]["UnblendedCost"]["Amount"]
                        ),
                        4,
                    ),
                    "source": "aws",
                })

        next_token = response.get("NextPageToken")

        if not next_token:
            break

        response = ce.get_cost_and_usage(
            TimePeriod={
                "Start": start_date.isoformat(),
                "End": end_date.isoformat(),
            },
            Granularity="DAILY",
            Metrics=["UnblendedCost"],
            GroupBy=[
                {
                    "Type": "DIMENSION",
                    "Key": "SERVICE",
                }
            ],
            NextPageToken=next_token,
        )

    if ttl > 0:
        with _AWS_CACHE_LOCK:
            _AWS_CACHE[cache_key] = (time.monotonic(), [dict(row) for row in records])

    return records


def export_costs_to_csv(records, output_file):
    """Export normalized billing records to CSV."""

    output_file = Path(output_file)
    output_file.parent.mkdir(parents=True, exist_ok=True)

    with open(output_file, "w", newline="", encoding="utf-8") as file:
        writer = csv.DictWriter(
            file,
            fieldnames=["date", "service", "cost_usd", "source"],
        )

        writer.writeheader()

        for record in records:
            writer.writerow({
                "date": record["date"],
                "service": record["service"],
                "cost_usd": record["usd"],
                "source": record["source"],
            })

    return output_file
def get_billing_costs(start_date=None, end_date=None):
    """
    Retrieve billing records according to COST_SOURCE.

    demo   -> demo CSV only
    aws    -> actual AWS Cost Explorer data
    hybrid -> both sources, kept separate
    """

    from . import config

    source = config.COST_SOURCE

    if source == "demo":
        return load_demo_costs(start_date, end_date)

    if source == "aws":
        records = fetch_aws_costs(start_date, end_date)
        export_costs_to_csv(records, AWS_EXPORT_FILE)
        return records

    if source == "hybrid":
        demo_records = load_demo_costs(start_date, end_date)
        aws_records = fetch_aws_costs(start_date, end_date)

        export_costs_to_csv(aws_records, AWS_EXPORT_FILE)

        return demo_records + aws_records

    raise ValueError(f"Unsupported billing source: {source}")