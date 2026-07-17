import math


def calculate_seller_quantity(total_stock, multiplier, minimum_source_units=50):
    """Convert supplier units to a conservative FBM quantity."""
    if isinstance(total_stock, bool) or not isinstance(total_stock, (int, float)):
        raise ValueError("Total supplier stock must be numeric")
    if isinstance(multiplier, bool) or not isinstance(multiplier, int) or multiplier < 1:
        raise ValueError("Column F multiplier must be a positive integer")
    if not math.isfinite(total_stock) or total_stock < 0:
        raise ValueError("Total supplier stock cannot be negative")

    source_units = math.floor(total_stock / multiplier)
    seller_quantity = 0 if source_units < minimum_source_units else math.floor(source_units / 2)
    return {
        "total_stock": int(total_stock),
        "multiplier": multiplier,
        "source_units": source_units,
        "seller_quantity": seller_quantity,
    }
