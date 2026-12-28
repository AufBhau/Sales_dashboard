"""
Generate realistic sales CSV data for SalesDash demos.

Produces daily rows with real-world-ish consumer electronics products,
US metro markets, seasonality, campaigns, and sparse coverage
(not every product × region on every day).

Usage:
    python generate_realistic_sales_data.py
    python generate_realistic_sales_data.py --days 730 --seed 42 --output sales_data_realistic.csv
"""

from __future__ import annotations

import argparse
import csv
import math
import random
from datetime import date, datetime, timedelta
from pathlib import Path


# Real products with typical street prices, lead volume, and conversion profiles
PRODUCTS = [
    {
        "name": "iPhone 16 Pro",
        "asp": (999, 1299),
        "lead_share": 1.35,
        "conv_rate": (0.18, 0.28),
        "units_day": (8, 35),
        "category": "phone",
    },
    {
        "name": "Samsung Galaxy S24 Ultra",
        "asp": (899, 1299),
        "lead_share": 1.05,
        "conv_rate": (0.14, 0.24),
        "units_day": (5, 22),
        "category": "phone",
    },
    {
        "name": "MacBook Air 13\" M3",
        "asp": (1099, 1499),
        "lead_share": 0.95,
        "conv_rate": (0.10, 0.18),
        "units_day": (3, 14),
        "category": "laptop",
    },
    {
        "name": "Dell XPS 15",
        "asp": (1299, 1899),
        "lead_share": 0.70,
        "conv_rate": (0.08, 0.15),
        "units_day": (2, 9),
        "category": "laptop",
    },
    {
        "name": "iPad Air",
        "asp": (599, 849),
        "lead_share": 1.10,
        "conv_rate": (0.16, 0.26),
        "units_day": (6, 24),
        "category": "tablet",
    },
    {
        "name": "Apple Watch Series 10",
        "asp": (399, 749),
        "lead_share": 1.15,
        "conv_rate": (0.20, 0.32),
        "units_day": (7, 28),
        "category": "wearable",
    },
    {
        "name": "AirPods Pro 2",
        "asp": (189, 249),
        "lead_share": 1.40,
        "conv_rate": (0.28, 0.42),
        "units_day": (15, 55),
        "category": "audio",
    },
    {
        "name": "Sony WH-1000XM5",
        "asp": (298, 398),
        "lead_share": 0.85,
        "conv_rate": (0.18, 0.30),
        "units_day": (5, 20),
        "category": "audio",
    },
    {
        "name": "Nintendo Switch OLED",
        "asp": (299, 359),
        "lead_share": 0.90,
        "conv_rate": (0.22, 0.35),
        "units_day": (6, 26),
        "category": "gaming",
    },
    {
        "name": "Kindle Paperwhite",
        "asp": (139, 189),
        "lead_share": 0.75,
        "conv_rate": (0.24, 0.38),
        "units_day": (4, 18),
        "category": "ebook",
    },
    {
        "name": "Google Pixel 9 Pro",
        "asp": (799, 1099),
        "lead_share": 0.65,
        "conv_rate": (0.12, 0.20),
        "units_day": (2, 11),
        "category": "phone",
    },
    {
        "name": "Logitech MX Master 3S",
        "asp": (79, 109),
        "lead_share": 0.80,
        "conv_rate": (0.30, 0.45),
        "units_day": (8, 30),
        "category": "accessory",
    },
]

# US metro markets with relative demand and category lean
REGIONS = [
    {"name": "New York", "demand": 1.35, "strong": {"phone", "accessory", "audio"}},
    {"name": "Los Angeles", "demand": 1.25, "strong": {"phone", "wearable", "audio"}},
    {"name": "Chicago", "demand": 1.05, "strong": {"laptop", "accessory"}},
    {"name": "Houston", "demand": 1.00, "strong": {"phone", "tablet"}},
    {"name": "Phoenix", "demand": 0.88, "strong": {"phone", "tablet"}},
    {"name": "Philadelphia", "demand": 0.95, "strong": {"laptop", "ebook"}},
    {"name": "Dallas", "demand": 1.02, "strong": {"laptop", "gaming"}},
    {"name": "San Francisco", "demand": 1.30, "strong": {"laptop", "wearable", "accessory"}},
    {"name": "Seattle", "demand": 1.12, "strong": {"laptop", "ebook", "accessory"}},
    {"name": "Miami", "demand": 0.98, "strong": {"phone", "wearable", "audio"}},
    {"name": "Atlanta", "demand": 1.00, "strong": {"phone", "gaming", "tablet"}},
    {"name": "Denver", "demand": 0.90, "strong": {"laptop", "wearable", "ebook"}},
]

# US shopping / promo calendar bumps (month, day) or month-wide
HOLIDAYS = {
    # (month, day): multiplier label
    (1, 1): ("New Year clearance", 0.85),
    (2, 14): ("Valentine's", 1.15),
    (7, 4): ("July 4 sale", 1.20),
    (11, 28): ("Black Friday*", 1.85),  # approximate; adjusted yearly below
    (11, 29): ("Black Friday weekend", 1.70),
    (12, 1): ("Cyber Monday week", 1.55),
    (12, 24): ("Christmas Eve rush", 1.45),
    (12, 26): ("Boxing Day", 1.35),
}


def seasonal_multiplier(d: date) -> float:
    """Retail electronics seasonality — soft spring, strong Q4."""
    base = {
        1: 0.78,
        2: 0.82,
        3: 0.92,
        4: 0.95,
        5: 0.98,
        6: 1.02,
        7: 1.00,
        8: 1.05,  # back-to-school
        9: 1.08,
        10: 1.15,
        11: 1.45,
        12: 1.55,
    }[d.month]
    # Mid-month smoothness
    day_factor = 1.0 + 0.03 * math.sin(2 * math.pi * d.day / 30.0)
    return base * day_factor


def weekday_multiplier(d: date) -> float:
    # Mon–Thu solid, Fri peak online, Sat medium, Sun soft
    return {
        0: 1.02,
        1: 1.05,
        2: 1.08,
        3: 1.06,
        4: 1.18,
        5: 0.92,
        6: 0.70,
    }[d.weekday()]


def growth_multiplier(d: date, start: date, annual_growth: float = 0.18) -> float:
    years = (d - start).days / 365.25
    return (1.0 + annual_growth) ** years


def holiday_multiplier(d: date) -> tuple[float, str | None]:
    # Approximate US Thanksgiving (4th Thursday of November)
    if d.month == 11 and d.weekday() == 3 and 22 <= d.day <= 28:
        return 1.75, "Thanksgiving"
    # Black Friday = day after
    if d.month == 11 and d.weekday() == 4 and 23 <= d.day <= 29:
        return 1.95, "Black Friday"
    # Cyber Monday = following Monday
    if d.month == 11 and d.weekday() == 0 and 25 <= d.day <= 30:
        return 1.70, "Cyber Monday"
    if d.month == 12 and d.day == 1:
        return 1.50, "Cyber week"
    key = (d.month, d.day)
    if key in HOLIDAYS:
        label, mult = HOLIDAYS[key]
        return mult, label
    # Back-to-school late Aug
    if d.month == 8 and 15 <= d.day <= 31:
        return 1.18, "Back to school"
    # Prime-ish mid-July bump
    if d.month == 7 and 10 <= d.day <= 16:
        return 1.35, "Summer marketplace event"
    return 1.0, None


def campaign_day(rng: random.Random) -> tuple[float, str | None]:
    roll = rng.random()
    if roll < 0.03:
        return rng.uniform(1.40, 1.90), "Flash sale"
    if roll < 0.06:
        return rng.uniform(1.20, 1.45), "Email blast"
    if roll < 0.09:
        return rng.uniform(1.15, 1.35), "Paid social push"
    return 1.0, None


def presence_probability(product: dict, region: dict, d: date, rng: random.Random) -> float:
    """Not every SKU sells in every market every day."""
    base = 0.72
    if product["category"] in region["strong"]:
        base += 0.18
    # Newer / niche SKUs appear less often early in the series
    if product["name"] in {"Google Pixel 9 Pro", "Apple Watch Series 10"}:
        # "Launch" ramp: scarce in first ~90 days of series, then normal
        # Approximate using day-of-year wobble + lower base
        base -= 0.12
    # Gaming spikes near holidays
    if product["category"] == "gaming" and d.month in (11, 12):
        base += 0.10
    # Soft stockout days
    if rng.random() < 0.02:
        return 0.0
    return min(0.95, max(0.25, base))


def generate_rows(
    start: date,
    end: date,
    rng: random.Random,
) -> list[dict]:
    rows: list[dict] = []
    current = start
    # Occasional multi-day regional outage / weather
    outage_region = None
    outage_until = None

    while current <= end:
        seasonal = seasonal_multiplier(current)
        weekday = weekday_multiplier(current)
        growth = growth_multiplier(current, start)
        holiday_mult, _ = holiday_multiplier(current)
        camp_mult, _ = campaign_day(rng)

        if outage_until and current > outage_until:
            outage_region = None
            outage_until = None
        if outage_region is None and rng.random() < 0.008:
            outage_region = rng.choice(REGIONS)["name"]
            outage_until = current + timedelta(days=rng.randint(1, 3))

        # Market noise shared across the day
        day_noise = rng.uniform(0.90, 1.10)

        for product in PRODUCTS:
            for region in REGIONS:
                if region["name"] == outage_region and rng.random() < 0.7:
                    continue
                if rng.random() > presence_probability(product, region, current, rng):
                    continue

                affinity = 1.18 if product["category"] in region["strong"] else 0.92
                units_lo, units_hi = product["units_day"]
                raw_units = rng.uniform(units_lo, units_hi)
                units = max(
                    1,
                    int(
                        round(
                            raw_units
                            * region["demand"]
                            * affinity
                            * seasonal
                            * weekday
                            * growth
                            * holiday_mult
                            * camp_mult
                            * day_noise
                            * rng.uniform(0.85, 1.15)
                        )
                    ),
                )

                asp_lo, asp_hi = product["asp"]
                # Discount pressure in Nov/Dec and flash sales
                discount = 1.0
                if current.month in (11, 12):
                    discount *= rng.uniform(0.88, 0.98)
                if camp_mult > 1.2:
                    discount *= rng.uniform(0.90, 0.97)
                unit_price = rng.uniform(asp_lo, asp_hi) * discount
                revenue = round(units * unit_price, 2)

                # Leads: more than buyers; funnel varies by category
                conv_lo, conv_hi = product["conv_rate"]
                conv_rate = rng.uniform(conv_lo, conv_hi)
                # Paid campaigns inflate leads more than conversions
                lead_inflate = 1.0 + max(0.0, camp_mult - 1.0) * 0.6
                leads = max(
                    units,
                    int(
                        round(
                            units
                            / max(0.08, conv_rate)
                            * product["lead_share"]
                            * lead_inflate
                            * rng.uniform(0.85, 1.20)
                        )
                    ),
                )
                conversions = min(leads, max(1, int(round(leads * conv_rate * rng.uniform(0.9, 1.1)))))
                # Keep revenue coherent with conversions (AOV ≈ unit_price)
                if conversions > 0:
                    revenue = round(conversions * unit_price * rng.uniform(0.95, 1.08), 2)

                # Rare anomaly spike / drop for ML anomaly demos
                if rng.random() < 0.004:
                    if rng.random() < 0.5:
                        revenue = round(revenue * rng.uniform(2.2, 3.5), 2)
                        leads = int(leads * rng.uniform(1.8, 2.8))
                        conversions = min(leads, int(conversions * rng.uniform(1.5, 2.2)))
                    else:
                        revenue = round(revenue * rng.uniform(0.15, 0.35), 2)
                        leads = max(5, int(leads * rng.uniform(0.3, 0.5)))
                        conversions = min(leads, max(1, int(conversions * rng.uniform(0.2, 0.4))))

                rows.append(
                    {
                        "date": current.isoformat(),
                        "product": product["name"],
                        "region": region["name"],
                        "revenue": f"{revenue:.2f}",
                        "leads": leads,
                        "conversions": conversions,
                    }
                )

        current += timedelta(days=1)

    return rows


def summarize(rows: list[dict], start: date, end: date) -> None:
    products = sorted({r["product"] for r in rows})
    regions = sorted({r["region"] for r in rows})
    revenue = sum(float(r["revenue"]) for r in rows)
    leads = sum(int(r["leads"]) for r in rows)
    conversions = sum(int(r["conversions"]) for r in rows)
    print(f"Generated {len(rows):,} rows")
    print(f"Date range: {start} to {end} ({(end - start).days + 1} days)")
    print(f"Products ({len(products)}): {', '.join(products)}")
    print(f"Regions ({len(regions)}): {', '.join(regions)}")
    print(f"Total revenue: ${revenue:,.2f}")
    print(f"Total leads: {leads:,} | conversions: {conversions:,} | rate: {conversions / leads * 100:.1f}%")


def main() -> None:
    parser = argparse.ArgumentParser(description="Generate realistic SalesDash CSV data")
    parser.add_argument("--days", type=int, default=730, help="History length in days (default: 730)")
    parser.add_argument("--seed", type=int, default=42, help="RNG seed for reproducibility")
    parser.add_argument(
        "--output",
        type=str,
        default="sales_data_realistic.csv",
        help="Output CSV path",
    )
    parser.add_argument(
        "--end",
        type=str,
        default=None,
        help="End date YYYY-MM-DD (default: today)",
    )
    args = parser.parse_args()

    rng = random.Random(args.seed)
    end = datetime.strptime(args.end, "%Y-%m-%d").date() if args.end else date.today()
    start = end - timedelta(days=args.days - 1)

    rows = generate_rows(start, end, rng)
    # Stable chronological order for uploads / forecasting
    rows.sort(key=lambda r: (r["date"], r["product"], r["region"]))

    out = Path(args.output)
    with out.open("w", newline="", encoding="utf-8") as fh:
        writer = csv.DictWriter(
            fh,
            fieldnames=["date", "product", "region", "revenue", "leads", "conversions"],
        )
        writer.writeheader()
        writer.writerows(rows)

    print(f"Saved: {out.resolve()}")
    summarize(rows, start, end)


if __name__ == "__main__":
    main()
