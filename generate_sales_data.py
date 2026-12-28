import csv
import random
import math
from datetime import datetime, timedelta

# Configuration
products = ['Product A', 'Product B', 'Product C', 'Product D', 'Product E']
regions = ['North', 'South', 'East', 'West', 'Central']

# Date range: Last 24 months for better ML forecasting
end_date = datetime.now()
start_date = end_date - timedelta(days=730)

def get_seasonal_multiplier(date):
    """Sales spike in Q4 (Oct-Dec), dip in Jan-Feb"""
    month = date.month
    seasonal = {
        1: 0.75, 2: 0.80, 3: 0.90, 4: 0.95,
        5: 1.00, 6: 1.05, 7: 1.00, 8: 0.95,
        9: 1.10, 10: 1.20, 11: 1.40, 12: 1.50
    }
    return seasonal[month]

def get_weekday_multiplier(date):
    """Weekdays perform better than weekends"""
    if date.weekday() < 5:
        return 1.0
    return 0.6

def get_growth_multiplier(date, start_date):
    """Simulate 15% annual business growth"""
    days_elapsed = (date - start_date).days
    total_days = 730
    return 1.0 + (0.15 * days_elapsed / total_days)

data = []
current_date = start_date

while current_date <= end_date:
    seasonal = get_seasonal_multiplier(current_date)
    weekday = get_weekday_multiplier(current_date)
    growth = get_growth_multiplier(current_date, start_date)

    # Add random market event (flash sale, campaign) ~5% of days
    market_event = random.random() < 0.05
    event_boost = random.uniform(1.5, 2.5) if market_event else 1.0

    for product in products:
        for region in regions:
            base_revenue = {
                'Product A': random.randint(10000, 25000),
                'Product B': random.randint(8000, 20000),
                'Product C': random.randint(6000, 15000),
                'Product D': random.randint(5000, 12000),
                'Product E': random.randint(3000, 8000),
            }

            regional_multiplier = {
                'North': 1.3, 'South': 1.1, 'East': 1.0,
                'West': 0.9, 'Central': 0.8,
            }

            # Apply all multipliers
            revenue = int(
                base_revenue[product]
                * regional_multiplier[region]
                * seasonal
                * weekday
                * growth
                * event_boost
                * random.uniform(0.85, 1.15)  # daily noise
            )

            leads = int(random.randint(100, 500) * seasonal * weekday * random.uniform(0.9, 1.1))

            base_conversion_rate = {
                'Product A': 0.35, 'Product B': 0.28,
                'Product C': 0.22, 'Product D': 0.18, 'Product E': 0.12,
            }

            conversions = int(leads * base_conversion_rate[product] * random.uniform(0.8, 1.2))
            conversions = min(conversions, leads)  # can't convert more than leads

            data.append({
                'date': current_date.strftime('%Y-%m-%d'),
                'product': product,
                'region': region,
                'revenue': revenue,
                'leads': leads,
                'conversions': conversions
            })

    current_date += timedelta(days=1)  # daily data = better ML forecasting

# Save to CSV
filename = 'sales_data_full_year.csv'
with open(filename, 'w', newline='') as csvfile:
    fieldnames = ['date', 'product', 'region', 'revenue', 'leads', 'conversions']
    writer = csv.DictWriter(csvfile, fieldnames=fieldnames)
    writer.writeheader()
    for row in data:
        writer.writerow(row)

print(f"✅ Generated {len(data)} records!")
print(f"📁 Saved to: {filename}")
print(f"📅 Date range: {start_date.strftime('%Y-%m-%d')} to {end_date.strftime('%Y-%m-%d')}")