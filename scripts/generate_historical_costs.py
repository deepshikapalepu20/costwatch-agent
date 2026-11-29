
import csv
import random
import math
from datetime import date, timedelta
from pathlib import Path


# Reproducible demo dataset
random.seed(42)

# Generate 365 days of historical data
END_DATE = date.today() - timedelta(days=1)
START_DATE = END_DATE - timedelta(days=364)

OUTPUT_FILE = (
    Path(__file__).resolve().parent.parent
    / "data"
    / "historical_costs.csv"
)

# Average daily service costs in USD
SERVICE_COSTS = {
    "Amazon EC2": 2.50,
    "Amazon S3": 0.35,
    "Amazon RDS": 1.20,
    "Amazon EBS": 0.45,
    "Amazon CloudWatch": 0.18,
}

# Deliberately injected spending spikes for testing
SPIKES = {
    45: ("Amazon EC2", 3.5),
    112: ("Amazon RDS", 2.8),
    185: ("Amazon EC2", 4.0),
    260: ("Amazon S3", 3.0),
    325: ("Amazon RDS", 3.2),
}


def generate_dataset():

    OUTPUT_FILE.parent.mkdir(parents=True, exist_ok=True)

    rows = []

    for day_number in range(365):

        current_date = START_DATE + timedelta(days=day_number)

        # Gradually increasing spending trend
        trend = 1 + (0.25 * day_number / 364)

        # Small seasonal variation
        seasonal = 1 + (
            0.08 * math.sin(
                2 * math.pi * current_date.timetuple().tm_yday / 365
            )
        )

        for service, base_cost in SERVICE_COSTS.items():

            variation = random.uniform(0.90, 1.10)

            cost = base_cost * trend * seasonal * variation

            # Inject selected anomalies
            if day_number in SPIKES:
                spike_service, multiplier = SPIKES[day_number]

                if service == spike_service:
                    cost *= multiplier

            rows.append({
                "date": current_date.isoformat(),
                "service": service,
                "cost_usd": round(cost, 4),
                "source": "demo",
            })

    # Save the historical billing records
    with open(OUTPUT_FILE, "w", newline="", encoding="utf-8") as file:

        writer = csv.DictWriter(
            file,
            fieldnames=[
                "date",
                "service",
                "cost_usd",
                "source",
            ],
        )

        writer.writeheader()
        writer.writerows(rows)

    print("Historical billing dataset generated successfully!")
    print(f"Output: {OUTPUT_FILE}")
    print(f"Start date: {START_DATE}")
    print(f"End date: {END_DATE}")
    print(f"Total records: {len(rows)}")
    print(f"Services: {len(SERVICE_COSTS)}")
    print(f"Injected cost spikes: {len(SPIKES)}")


if __name__ == "__main__":
    generate_dataset()
