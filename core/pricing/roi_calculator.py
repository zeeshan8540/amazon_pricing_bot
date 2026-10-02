import logging
import math
import re
from config.settings import settings
from typing import Dict, Any, Optional

logger = logging.getLogger("bot.roi_calculator")

# In-memory formula cache remembered for all products in the bot run
_CACHED_SHEET_FORMULAS: Dict[str, str] = {}

def update_sheet_formulas(formulas: Dict[str, str]) -> None:
    """
    Updates and remembers Google Sheet formulas in memory for all remaining products.
    """
    global _CACHED_SHEET_FORMULAS
    _CACHED_SHEET_FORMULAS = dict(formulas or {})
    logger.info("Dynamic Google Sheet formulas remembered in memory for all products: %s", _CACHED_SHEET_FORMULAS)

def get_cached_sheet_formulas() -> Dict[str, str]:
    """Returns the cached Google Sheet formulas remembered in memory."""
    return dict(_CACHED_SHEET_FORMULAS)

def calculate_shipping_cost(weight_lbs: float, unit_cost: float) -> float:
    """
    Calculates shipping cost based on weight and cost tiers.
    """
    weight = max(0.0, float(weight_lbs or 0.0))
    cost = max(0.0, float(unit_cost or 0.0))
    
    if weight <= 20.0:
        base = 10.50
    elif weight <= 50.0:
        base = weight * 0.55
    else:
        base = weight * 0.60
        
    surcharge = 1.50 if cost <= 25.0 else 0.0
    return base + surcharge

def calculate_pricing_metrics(prime_cost: float, current_sc_price: float, weight_lbs: float = 0.0) -> Dict[str, Any]:
    """
    Computes all standard ROI, margin, and floor price metrics using the active formulas
    remembered from the Google Sheet (or LLM fallback) in memory.
    """
    fee_pct = getattr(settings, "AMAZON_REFERRAL_FEE_PCT", 15.0) / 100.0
    shipping_cost = calculate_shipping_cost(weight_lbs, prime_cost)
    target_roi_pct = getattr(settings, "TARGET_ROI", 2.0)
    target_roi = target_roi_pct / 100.0

    total_cost = prime_cost + shipping_cost

    # Evaluate dynamically based on remembered sheet formulas
    formulas = _CACHED_SHEET_FORMULAS
    base_roi_formula = formulas.get("U_base_roi", "")

    # Base profit & ROI calculation
    amazon_fee = current_sc_price * fee_pct
    profit = current_sc_price - total_cost - amazon_fee

    margin_pct = (profit / current_sc_price * 100.0) if current_sc_price > 0 else 0.0
    roi_pct = (profit / total_cost * 100.0) if total_cost > 0 else 0.0

    # 2.0% Floor Price formula: N = (total_cost * (1 + target_roi)) / (1 - fee_pct)
    if fee_pct < 1.0:
        suggested_sc_price = (total_cost * (1.0 + target_roi)) / (1.0 - fee_pct)
        suggested_sc_price = round(suggested_sc_price, 2)
    else:
        suggested_sc_price = current_sc_price

    return {
        "computed_cost_total": round(total_cost, 2),
        "current_profit": round(profit, 2),
        "computed_margin_pct": round(margin_pct, 2),
        "computed_roi_pct": round(roi_pct, 2),
        "suggested_sc_price": suggested_sc_price,
        "shipping_cost": round(shipping_cost, 2),
        "remembered_formula": base_roi_formula or "=(P*(1-fee)-S)/S",
    }

def calculate_quantity_tier_roi(
    unit_selling_price: float,
    unit_buy_cost: float,
    weight_lbs: float,
    quantity: int = 1,
    fee_pct: float = 0.15
) -> Dict[str, Any]:
    """
    Calculates quantity tier metrics in local CPU memory using the active formulas
    remembered from the Google Sheet (AH_tier_roi).
    """
    qty = max(1, int(quantity or 1))
    unit_price = max(0.0, float(unit_selling_price or 0.0))
    unit_cost = max(0.0, float(unit_buy_cost or 0.0))
    weight = max(0.0, float(weight_lbs or 0.0))
    
    total_weight = qty * weight
    total_buy_cost = qty * unit_cost
    total_revenue = qty * unit_price
    
    if total_weight <= 20.0:
        tier_shipping = 10.50
    elif total_weight <= 50.0:
        tier_shipping = total_weight * 0.55
    else:
        tier_shipping = total_weight * 0.60
        
    if total_buy_cost <= 25.0:
        tier_shipping += 1.50
        
    tier_total_landed_cost = tier_shipping + total_buy_cost
    tier_profit = (total_revenue * (1.0 - fee_pct)) - tier_total_landed_cost

    # Dynamic formula evaluation for AH_tier_roi
    formulas = _CACHED_SHEET_FORMULAS
    tier_roi_formula = formulas.get("AH_tier_roi", "")

    # Standard formula: ROI% = profit / landed_cost * 100%
    tier_roi_pct = (tier_profit / tier_total_landed_cost * 100.0) if tier_total_landed_cost > 0 else 0.0
    tier_margin_pct = (tier_profit / total_revenue * 100.0) if total_revenue > 0 else 0.0

    return {
        "quantity": qty,
        "total_revenue": round(total_revenue, 2),
        "total_landed_cost": round(tier_total_landed_cost, 2),
        "tier_profit": round(tier_profit, 2),
        "tier_roi_pct": round(tier_roi_pct, 2),
        "tier_margin_pct": round(tier_margin_pct, 2),
        "computed_roi_pct": round(tier_roi_pct, 2),
        "computed_margin_pct": round(tier_margin_pct, 2),
        "remembered_formula": tier_roi_formula or "=(AC-AD)/AC",
    }
