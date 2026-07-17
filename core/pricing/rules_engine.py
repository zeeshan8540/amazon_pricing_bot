import logging
import math
from config.settings import settings
from typing import Tuple

logger = logging.getLogger("bot.rules_engine")

def evaluate_pricing_decision(
    scraped_competitor_price: float,
    current_sc_price: float,
    sheet_roi: float,
    sheet_margin: float,
    target_price: float
) -> Tuple[str, str, float]:
    """
    Decides whether to UPDATE, SKIP, or FLAG_FOR_REVIEW.
    Applies the rule:
        Target Price = Competitor Price - $0.10
        Check: Recalculated Sheet ROI must be >= 2.0% (expressed as 2.0)
    """
    target_roi = settings.TARGET_ROI  # 2.0 (for 2.0%)
    min_margin = settings.MIN_MARGIN  # 1.6 (for 1.6%)

    values = (
        scraped_competitor_price,
        current_sc_price,
        sheet_roi,
        sheet_margin,
        target_price,
    )
    if not all(isinstance(value, (int, float)) and math.isfinite(value) for value in values):
        return "FLAG_FOR_REVIEW", "Pricing inputs contain invalid numeric values", current_sc_price

    if scraped_competitor_price <= 0 or target_price <= 0:
        return "FLAG_FOR_REVIEW", "Scraped competitor price is invalid or zero", current_sc_price

    if current_sc_price <= 0:
        return "FLAG_FOR_REVIEW", "Current Seller Central price is invalid or zero", current_sc_price

    # Check if target price achieves minimum ROI
    if sheet_roi < target_roi:
        reason = f"Unprofitable: Target price ${target_price:.2f} yields {sheet_roi:.2f}% ROI, below minimum target {target_roi:.1f}%"
        return "FLAG_FOR_REVIEW", reason, current_sc_price

    # If margin is below floor
    if sheet_margin < min_margin:
        reason = f"Unprofitable: Target price ${target_price:.2f} yields {sheet_margin:.2f}% margin, below minimum target {min_margin:.1f}%"
        return "FLAG_FOR_REVIEW", reason, current_sc_price

    # Check if current price is already identical to target price
    if abs(current_sc_price - target_price) < 0.01:
        return "SKIP", f"Current price ${current_sc_price:.2f} already matches target price ${target_price:.2f} (Competitor - $0.10)", current_sc_price

    reason = f"Target price ${target_price:.2f} yields healthy ROI ({sheet_roi:.2f}%) and margin ({sheet_margin:.2f}%). Undercutting competitor (${scraped_competitor_price:.2f}) by $0.10."
    return "UPDATE", reason, target_price
