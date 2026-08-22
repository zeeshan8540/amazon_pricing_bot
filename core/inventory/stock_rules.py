import math


def calculate_seller_quantity(total_stock, multiplier, minimum_source_units=50, safety_divisor=2):
    """Convert supplier units to a conservative FBM quantity.

    Args:
        total_stock: Total units available from the source supplier.
        multiplier: Column F pack multiplier (e.g. 6 means 1 source unit = 6 Amazon units).
        minimum_source_units: Minimum sellable source units threshold. If source_units
            falls below this, seller_quantity is set to 0 (out of stock). Configurable
            via settings.MIN_SOURCE_UNITS.
        safety_divisor: Divisor applied to source_units to derive the conservative FBM
            quantity. Defaults to 2 (list half of available stock). Configurable via
            settings.INVENTORY_SAFETY_DIVISOR.
    """
    if isinstance(total_stock, bool) or not isinstance(total_stock, (int, float)):
        raise ValueError("Total supplier stock must be numeric")
    if isinstance(multiplier, bool) or not isinstance(multiplier, int) or multiplier < 1:
        raise ValueError("Column F multiplier must be a positive integer")
    if not math.isfinite(total_stock) or total_stock < 0:
        raise ValueError("Total supplier stock cannot be negative")

    source_units = math.floor(total_stock / multiplier)
    seller_quantity = 0 if source_units < minimum_source_units else math.floor(source_units / safety_divisor)
    return {
        "total_stock": int(total_stock),
        "multiplier": multiplier,
        "source_units": source_units,
        "seller_quantity": seller_quantity,
    }
