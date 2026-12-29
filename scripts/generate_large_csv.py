#!/usr/bin/env python3
"""Generate a large supplier-A-shaped CSV to demo chunked processing / progress tracking.

    python scripts/generate_large_csv.py 500000 sample-data/large.csv
"""

import csv
import random
import sys

n = int(sys.argv[1]) if len(sys.argv) > 1 else 200_000
out = sys.argv[2] if len(sys.argv) > 2 else "sample-data/large.csv"
rng = random.Random(7)
brands = ["Acme", "Globex", "Initech", "Vandelay", "Hooli", "Stellar", "Northwind", "Contoso"]
kinds = ["Widget", "Gadget", "Adapter", "Holder", "Charger", "Sensor", "Bracket", "Filter"]
with open(out, "w", newline="") as fh:
    w = csv.writer(fh)
    w.writerow(["Item Code", "Title", "Maker", "Category", "Description", "Price", "Ccy", "Weight", "Weight Unit",
                "In Stock", "Qty", "Rating", "Released", "Tags", "URL", "Contact"])  # fmt: skip
    for i in range(n):
        b, k = rng.choice(brands), rng.choice(kinds)
        w.writerow([f"LRG-{i:07d}", f"{b} {k} model {i}", b, "Tools", f"Bulk item {i}", f"${rng.uniform(1, 500):,.2f}", "USD",
                    round(rng.uniform(0.1, 20), 2), "lb", rng.choice(["Y", "N"]), rng.randint(0, 999), round(rng.uniform(1, 5), 1),
                    f"{rng.randint(1, 12):02d}/{rng.randint(1, 28):02d}/{rng.randint(2018, 2025)}", "bulk;demo", "", ""])  # fmt: skip
print(f"wrote {n} rows to {out}")
