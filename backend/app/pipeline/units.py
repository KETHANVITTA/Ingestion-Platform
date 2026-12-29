"""Unit and currency tables used by the normaliser."""

CURRENCY_SYMBOLS = {"$": "USD", "€": "EUR", "£": "GBP", "¥": "JPY", "₹": "INR"}
CURRENCY_ALIASES = {
    "US$": "USD", "DOLLAR": "USD", "DOLLARS": "USD", "EURO": "EUR", "EUROS": "EUR",
    "POUND": "GBP", "POUNDS": "GBP", "STERLING": "GBP", "YEN": "JPY", "RUPEE": "INR",
}  # fmt: skip

# Every table maps unit -> factor to the dimension's base unit.
DIMENSIONS: dict[str, dict[str, float]] = {
    "mass": {"mg": 1e-6, "g": 0.001, "kg": 1.0, "t": 1000.0, "oz": 0.028349523125, "lb": 0.45359237},
    "length": {"mm": 0.001, "cm": 0.01, "m": 1.0, "km": 1000.0, "in": 0.0254, "ft": 0.3048, "mi": 1609.344},
}  # fmt: skip

UNIT_ALIASES = {
    "kilogram": "kg", "kilograms": "kg", "kgs": "kg", "kilo": "kg", "kilos": "kg",
    "gram": "g", "grams": "g", "gr": "g", "gm": "g",
    "pound": "lb", "pounds": "lb", "lbs": "lb", "lbm": "lb",
    "ounce": "oz", "ounces": "oz", "tonne": "t", "tonnes": "t",
    "milligram": "mg", "milligrams": "mg",
    "meter": "m", "meters": "m", "metre": "m", "metres": "m",
    "centimeter": "cm", "centimeters": "cm", "millimeter": "mm", "kilometer": "km",
    "inch": "in", "inches": "in", "foot": "ft", "feet": "ft", "mile": "mi", "miles": "mi",
}  # fmt: skip


def canonical_unit(raw: str) -> str:
    u = raw.strip().lower().rstrip(".")
    return UNIT_ALIASES.get(u, u)


def dimension_of(unit: str) -> str | None:
    for dim, table in DIMENSIONS.items():
        if unit in table:
            return dim
    return None


def convert(value: float, from_unit: str, to_unit: str) -> float:
    dim = dimension_of(to_unit)
    if dim is None or from_unit not in DIMENSIONS[dim]:
        raise ValueError(f"cannot convert '{from_unit}' to '{to_unit}'")
    table = DIMENSIONS[dim]
    return value * table[from_unit] / table[to_unit]
