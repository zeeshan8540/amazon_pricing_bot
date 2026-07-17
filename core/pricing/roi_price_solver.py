import math


def find_minimum_price_for_roi(
    current_price,
    current_roi,
    evaluate_price,
    target_roi=2.0,
):
    """Find the lowest cent price whose sheet-calculated ROI reaches target."""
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
    cache = {}

    def evaluate(cents):
        if cents not in cache:
            roi = float(evaluate_price(cents / 100.0))
            if not math.isfinite(roi):
                raise ValueError("Sheet returned an invalid ROI")
            cache[cents] = roi
        return cache[cents]

    while high_roi < target_roi and high < maximum:
        high = min(maximum, high + step)
        high_roi = evaluate(high)
        step *= 2
    if high_roi < target_roi:
        raise RuntimeError(
            f"ROI did not reach {target_roi:.2f}% within the safe price limit"
        )

    while high - low > 1:
        middle = (low + high) // 2
        roi = evaluate(middle)
        if roi >= target_roi:
            high = middle
            high_roi = roi
        else:
            low = middle

    return {"price": high / 100.0, "roi_pct": high_roi, "changed": True}
