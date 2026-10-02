import math

def calculate_local_roi_for_price(price: float, cost: float, weight: float = 0.0, fee_pct: float = 0.15) -> float:
    """Calculates ROI percentage for a candidate price instantly in local CPU memory."""
    if price <= 0:
        return 0.0
    weight_val = max(0.0, float(weight or 0.0))
    cost_val = max(0.0, float(cost or 0.0))
    
    if weight_val <= 20.0:
        shipping = 10.50
    elif weight_val <= 50.0:
        shipping = weight_val * 0.55
    else:
        shipping = weight_val * 0.60
        
    if cost_val <= 25.0:
        shipping += 1.50
        
    total_cost = cost_val + shipping
    amazon_fee = price * fee_pct
    profit = price - total_cost - amazon_fee
    return (profit / total_cost * 100.0) if total_cost > 0 else 0.0


def find_minimum_price_for_roi(
    current_price,
    current_roi,
    evaluate_price=None,
    target_roi=2.0,
    cost=0.0,
    weight=0.0,
):
    """Find the lowest cent price whose calculated ROI reaches target instantly in memory."""
    if current_price <= 0 or not math.isfinite(current_price):
        raise ValueError("Current base price is invalid")
    if not math.isfinite(current_roi):
        raise ValueError("Current ROI is invalid")
    if current_roi >= target_roi:
        return {"price": round(current_price, 2), "roi_pct": current_roi, "changed": False}

    low = int(round(current_price * 100))
    step = max(100, int(math.ceil(current_price * 5)))
    maximum = int(round(max(current_price * 3, current_price + 500) * 100))
    high = low
    high_roi = current_roi

    def eval_price_func(p):
        if cost > 0:
            return calculate_local_roi_for_price(p, cost, weight)
        if evaluate_price:
            return float(evaluate_price(p))
        return 0.0

    while high_roi < target_roi and high < maximum:
        high = min(maximum, high + step)
        high_roi = eval_price_func(high / 100.0)
        step *= 2

    if high_roi < target_roi:
        raise RuntimeError(f"Could not reach target ROI {target_roi}% within search limits")

    while high - low > 1:
        middle = (low + high) // 2
        roi = eval_price_func(middle / 100.0)
        if roi >= target_roi:
            high = middle
            high_roi = roi
        else:
            low = middle

    return {"price": high / 100.0, "roi_pct": high_roi, "changed": True}
