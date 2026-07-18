import math


def business_quantity_limit(weight_lbs: float, absolute_max: int = 30) -> int:
    """Return the largest whole quantity whose total weight does not exceed 50 LB."""
    try:
        weight = float(weight_lbs)
    except (TypeError, ValueError):
        weight = 0.0
    if weight <= 0:
        return absolute_max
    return max(1, min(absolute_max, math.floor(50.0 / weight)))
