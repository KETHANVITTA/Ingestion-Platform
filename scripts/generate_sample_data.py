#!/usr/bin/env python3
"""Deterministically generates the demo data set:

  sample-data/supplier_a.csv     messy CSV: bad rows, exact + fuzzy duplicates, US formatting
  sample-data/supplier_b.json    nested JSON, EUR prices in grams; half overlaps supplier A
  sample-data/supplier_c.jsonl   tiny JSON-lines file (incl. one broken line)
  mock-api/products.json         data served by the mock partner API (GBP, ounces)

Run:  python scripts/generate_sample_data.py
"""

import csv
import json
import random
from datetime import date, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
rng = random.Random(42)

BRANDS = ["Acme", "Globex", "Initech", "Vandelay", "Hooli", "Stellar", "Northwind", "Contoso"]
TYPES = {
    "electronics": ["Wireless Mouse", "Mechanical Keyboard", "USB-C Hub", "Webcam HD", "Bluetooth Speaker", "Noise Cancelling Headphones", "Monitor Stand"],
    "home": ["Desk Lamp", "Coffee Grinder", "Air Purifier", "Electric Kettle", "Storage Bin"],
    "tools": ["Cordless Drill", "Torque Wrench", "Laser Level", "Tool Bag", "Socket Set"],
    "outdoors": ["Camping Lantern", "Trekking Poles", "Water Bottle", "Dry Bag", "Sleeping Pad"],
}  # fmt: skip
CAT_CODE = {"electronics": "EL", "home": "HM", "tools": "TL", "outdoors": "OD"}
ADJ = ["durable", "lightweight", "compact", "ergonomic", "weatherproof", "rechargeable", "premium", "everyday"]


def build_catalog(n: int = 150) -> list[dict]:
    items, seen = [], set()
    while len(items) < n:
        cat = rng.choice(list(TYPES))
        kind = rng.choice(TYPES[cat])
        brand = rng.choice(BRANDS)
        model = rng.choice([100, 150, 200, 300, 500, 750, 1000, 2000, 3000])
        name = f"{brand} {kind} {model}"
        if name in seen:
            continue
        seen.add(name)
        idx = len(items) + 101
        items.append({
            "sku": f"{brand[:3].upper()}-{CAT_CODE[cat]}-{idx}",
            "name": name, "brand": brand, "category": cat, "kind": kind,
            "description": "Our {} and {} {} from {}, built for daily use.".format(*rng.sample(ADJ, 2), kind.lower(), brand),
            "price_usd": round(rng.uniform(6, 900), 2),
            "weight_kg": round(rng.uniform(0.1, 12), 2),
            "rating": round(rng.uniform(2.5, 5), 1),
            "stock": rng.randint(0, 600),
            "released": date(2019, 1, 1) + timedelta(days=rng.randint(0, 2500)),
            "tags": [cat, kind.split()[0].lower(), rng.choice(["new", "bestseller", "clearance", "eco", "gift"])],
            "email": f"sales@{brand.lower()}.example.com",
        })  # fmt: skip
    return items


def money_us(v: float) -> str:
    return f"${v:,.2f}"


def write_supplier_a(cat: list[dict]) -> None:
    header = ["Item Code", "Title", "Maker", "Category", "Description", "Price", "Ccy", "Weight", "Weight Unit",
              "In Stock", "Qty", "Rating", "Released", "Tags", "URL", "Contact"]  # fmt: skip
    rows = []
    for p in cat[:80]:
        rows.append([
            f" {p['sku'].lower()} ", p["name"], p["brand"].upper(), p["category"].title(), p["description"],
            money_us(p["price_usd"]), "USD", round(p["weight_kg"] / 0.45359237, 2), "lb",
            rng.choice(["Y", "N", "yes", "no", "TRUE"]), p["stock"], p["rating"],
            p["released"].strftime("%m/%d/%Y"), ";".join(p["tags"]),
            f"https://shop.example.com/p/{p['sku'].lower()}", p["email"],
        ])  # fmt: skip
    base = rows[3]
    # exact duplicates inside the file (same SKU, different casing/spacing/price)
    rows.append([base[0].upper(), base[1], base[2], base[3], base[4], "$1.00", *base[6:]])
    rows.append([base[0].strip(), base[1].upper(), *base[2:]])
    rows.append(list(rows[10]))
    # fuzzy duplicates: new SKU, same brand, near-identical name
    f1 = list(rows[20])
    f1[0], f1[1] = "DUP-FZ-001", f1[1].upper().replace(" ", "  ")
    f2 = list(rows[25])
    f2[0], f2[1] = "DUP-FZ-002", f2[1].replace("Wireless", "Wirelss").replace("Mechanical", "Mecanical")
    rows += [f1, f2]
    # near-miss that must NOT match: same brand and type, different model number
    f3 = list(rows[30])
    f3[0] = "DIS-TNCT-001"
    f3[1] = f3[1].rsplit(" ", 1)[0] + " 9999"
    rows.append(f3)
    # invalid rows
    good = rows[40]
    invalid = [
        [""] + good[1:],  # missing sku
        [good[0].replace("-", "-?"), *good[1:]],  # sku has illegal characters
        [*good[:5], "free", *good[6:]],  # price not a number
        [*good[:5], "-12.50", *good[6:]],  # negative price
        [*good[:11], "9.5", *good[12:]],  # rating out of range
        [*good[:12], "13/45/2023", *good[13:]],  # impossible date
        [*good[:15], "not-an-email"],  # bad email
        [*good[:1], "x", *good[2:]],  # name too short
    ]
    for i, r in enumerate(invalid):
        if r[0] == good[0]:
            r = [f"BAD-{i:03d}", *r[1:]]
        rows.append(r)
    rng.shuffle(rows)
    with open(ROOT / "sample-data/supplier_a.csv", "w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        w.writerow(header)
        w.writerows(rows)


def write_supplier_b(cat: list[dict]) -> None:
    out = []
    for p in cat[50:120]:  # 30 products overlap supplier A (indexes 50-79)
        out.append({
            "id": p["sku"],
            "product": {"title": p["name"], "brand": p["brand"], "category": p["category"], "summary": p["description"]},
            "pricing": {"amount": round(p["price_usd"] / 1.08 * rng.uniform(0.95, 1.05), 2), "currency": "EUR"},
            "dimensions": {"weight": int(p["weight_kg"] * 1000), "unit": "g"},
            "availability": {"in_stock": p["stock"] > 0, "qty": p["stock"]},
            "meta": {"released": p["released"].isoformat() + "T00:00:00Z", "rating": p["rating"], "labels": p["tags"]},
            "links": {"web": f"https://b2b.example.com/items/{p['sku']}"},
            "supplier": {"email": p["email"]},
        })  # fmt: skip
    out[5]["pricing"]["amount"] = "n/a"  # invalid
    out[9]["id"] = None  # invalid: no sku
    out[14]["meta"]["rating"] = 7  # invalid: out of range
    (ROOT / "sample-data/supplier_b.json").write_text(json.dumps(out, indent=2) + "\n")


def write_supplier_c(cat: list[dict]) -> None:
    lines = []
    for p in cat[120:126]:
        lines.append(json.dumps({"sku": p["sku"], "name": p["name"], "brand": p["brand"], "category": p["category"],
                                 "price": p["price_usd"], "weight": p["weight_kg"], "tags": p["tags"]}))  # fmt: skip
    lines.insert(3, '{"sku": "BROKEN-1", "name": "this line is not valid json"')
    (ROOT / "sample-data/supplier_c.jsonl").write_text("\n".join(lines) + "\n")


def write_mock_api(cat: list[dict]) -> None:
    items = []
    for p in cat[100:150]:  # 20 overlap with supplier B (100-119), 30 only here
        items.append({
            "code": p["sku"], "title": p["name"], "manufacturer": p["brand"], "kind": p["category"],
            "unit_price": round(p["price_usd"] / 1.27 * rng.uniform(0.97, 1.03), 2), "price_currency": "GBP",
            "weight_oz": round(p["weight_kg"] / 0.028349523125, 1), "added": p["released"].isoformat(),
        })  # fmt: skip
    (ROOT / "mock-api/products.json").write_text(json.dumps(items, indent=1) + "\n")


if __name__ == "__main__":
    (ROOT / "sample-data").mkdir(exist_ok=True)
    catalog = build_catalog()
    write_supplier_a(catalog)
    write_supplier_b(catalog)
    write_supplier_c(catalog)
    write_mock_api(catalog)
    print("sample data written")
