import logging
from config.settings import settings
from typing import Dict, Any

logger = logging.getLogger("bot.roi_calculator")

def calculate_pricing_metrics(prime_cost: float, current_sc_price: float) -> Dict[str, Any]:
    """
    Computes all standard ROI and margin metrics, and suggests a target price
    to satisfy the configured target ROI.
    """
    fee_pct = settings.AMAZON_REFERRAL_FEE_PCT / 100.0
    shipping_cost = settings.SHIPPING_COST_PER_ITEM
    target_roi_pct = settings.TARGET_ROI
    target_roi = target_roi_pct / 100.0

    # Total landed cost of goods
    total_cost = prime_cost + shipping_cost

    # Amazon referral fee based on current SC price
    amazon_fee = current_sc_price * fee_pct

    # Profit and ROI calculations for current state
    profit = current_sc_price - total_cost - amazon_fee
    
    margin_pct = (profit / current_sc_price * 100.0) if current_sc_price > 0 else 0.0
    roi_pct = (profit / total_cost * 100.0) if total_cost > 0 else 0.0

    # Solve for suggested Seller Central price to achieve TARGET_ROI:
    # suggested_price * (1 - fee_pct) = total_cost * (1 + target_roi)
    # suggested_price = (total_cost * (1 + target_roi)) / (1 - fee_pct)
    if fee_pct < 1.0:
        suggested_sc_price = (total_cost * (1 + target_roi)) / (1.0 - fee_pct)
        # Round to 2 decimal places (standard currency)
        suggested_sc_price = round(suggested_sc_price, 2)
    else:
        suggested_sc_price = current_sc_price

    return {
        "computed_cost_total": round(total_cost, 2),
        "current_profit": round(profit, 2),
        "computed_margin_pct": round(margin_pct, 2),
        "computed_roi_pct": round(roi_pct, 2),
        "suggested_sc_price": suggested_sc_price
    }
