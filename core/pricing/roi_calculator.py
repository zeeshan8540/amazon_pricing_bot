import logging
import math
import re
from config.settings import settings
from typing import Dict, Any, Optional

logger = logging.getLogger("bot.roi_calculator")

# In-memory formula cache remembered for all products in the bot run
# Populated dynamically at startup from the active Google Sheet or via LLM fallback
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

def clean_excel_formula(formula: str) -> str:
    """Removes leading '=' and row numbers from sheet formulas to make them universally evaluable across any row."""
    if not formula:
        return ""
    expr = str(formula).strip()
    if expr.startswith("="):
        expr = expr[1:].strip()
    # Strip row numbers attached to column letters (e.g. S1282 -> S, AC1282 -> AC, Q1282 -> Q)
    expr = re.sub(r'([A-Za-z]+)\d+', r'\1', expr)
    return expr

def evaluate_universal_sheet_row(
    formulas_by_col: Dict[str, str],
    initial_values: Dict[str, Any],
    max_passes: int = 5
) -> Dict[str, Any]:
    """
    Universally evaluates an entire spreadsheet row in memory across multiple topological passes.
    Handles ANY number of intermediate formula columns, custom formulas, or arbitrary column layouts.
    """
    scope: Dict[str, Any] = {
        "math": math,
        "min": min,
        "max": max,
        "round": round,
        "abs": abs,
    }
    for k, v in (initial_values or {}).items():
        if isinstance(v, (int, float)):
            scope[str(k).upper()] = float(v)
            scope[str(k).lower()] = float(v)
        else:
            scope[str(k)] = v

    cleaned_formulas: Dict[str, str] = {}
    for col, f_str in (formulas_by_col or {}).items():
        if not f_str or not isinstance(f_str, str):
            continue
        cleaned = clean_excel_formula(f_str)
        if cleaned:
            col_letter = re.sub(r'[^A-Za-z]', '', str(col)).upper()
            if col_letter:
                cleaned_formulas[col_letter] = cleaned

    for pass_num in range(max_passes):
        evaluated_in_pass = 0
        for col_letter, expr in cleaned_formulas.items():
            if col_letter in scope:
                continue
            try:
                val = eval(expr, {"__builtins__": {}}, scope)
                if val is not None:
                    float_val = float(val)
                    if math.isfinite(float_val):
                        scope[col_letter] = float_val
                        scope[col_letter.lower()] = float_val
                        evaluated_in_pass += 1
            except Exception:
                pass
        if evaluated_in_pass == 0:
            break

    return scope

def evaluate_sheet_formula(formula: str, context: Dict[str, Any], default_val: float = 0.0) -> float:
    """
    Dynamically evaluates a Google Sheet formula in memory using provided product variables.
    All column mappings are dynamically derived from the user's active sheet configuration.
    """
    expr = clean_excel_formula(formula)
    if not expr:
        return default_val

    safe_dict = {
        "math": math,
        "min": min,
        "max": max,
        "round": round,
        "abs": abs,
    }
    safe_dict.update(context)

    # Dynamic column mapping derived strictly from the user's active sheet configuration
    from core.sheets.column_map import ACTIVE_COL_POSITIONS, get_col_letter

    fee_pct = context.get("fee_pct", getattr(settings, "AMAZON_REFERRAL_FEE_PCT", 15.0) / 100.0)
    price = context.get("price", 0.0)
    cost = context.get("cost", 0.0)
    shipping = context.get("shipping", 0.0)
    landed_cost = context.get("landed_cost", cost + shipping)
    qty = context.get("qty", 1)
    revenue = context.get("revenue", price * qty)
    total_landed = context.get("total_landed_cost", (cost * qty) + shipping)

    col_map: Dict[str, Any] = {}
    for canonical_name in ACTIVE_COL_POSITIONS:
        letter = get_col_letter(canonical_name)
        if not letter:
            continue
        letter_upper = letter.upper()
        if canonical_name in context:
            col_map[letter_upper] = context[canonical_name]
        elif canonical_name == "price":
            col_map[letter_upper] = price
        elif canonical_name in ("cost", "source_cost"):
            col_map[letter_upper] = cost
        elif canonical_name == "landed_cost":
            col_map[letter_upper] = landed_cost
        elif canonical_name == "weight":
            col_map[letter_upper] = context.get("weight", 0.0)
        elif canonical_name in ("temp_qty", "qty"):
            col_map[letter_upper] = qty
        elif canonical_name in ("temp_price", "candidate_price"):
            col_map[letter_upper] = price
        elif canonical_name == "profit":
            col_map[letter_upper] = context.get("profit", revenue * (1.0 - fee_pct) - total_landed)
        elif canonical_name == "margin":
            col_map[letter_upper] = context.get("margin", (revenue * (1.0 - fee_pct) - total_landed) / revenue if revenue > 0 else 0.0)
        elif canonical_name in ("base_roi", "roi"):
            col_map[letter_upper] = context.get("roi_pct", ((revenue * (1.0 - fee_pct) - total_landed) / total_landed * 100.0) if total_landed > 0 else 0.0)

    # Any raw column values supplied directly from the user's row
    row_dict = context.get("row_dict") or {}
    for col_k, col_v in row_dict.items():
        if col_k and str(col_k).upper() not in col_map and isinstance(col_v, (int, float)):
            col_map[str(col_k).upper()] = float(col_v)

    # Universal semantic variables available directly to formulas
    col_map["price"] = price
    col_map["cost"] = cost
    col_map["shipping"] = shipping
    col_map["landed_cost"] = landed_cost
    col_map["total_cost"] = total_landed
    col_map["total_landed_cost"] = total_landed
    col_map["revenue"] = revenue
    col_map["qty"] = qty
    col_map["fee"] = fee_pct
    col_map["fee_pct"] = fee_pct
    col_map["roi"] = context.get("target_roi_frac", getattr(settings, "TARGET_ROI", 2.0) / 100.0)

    safe_dict.update(col_map)

    try:
        val = eval(expr, {"__builtins__": {}}, safe_dict)
        return float(val) if math.isfinite(float(val)) else default_val
    except Exception as exc:
        logger.debug("Dynamic evaluation of formula '%s' fell back to default: %s", expr, exc)
        return default_val

def calculate_shipping_cost(weight_lbs: float, unit_cost: float) -> float:
    """
    Calculates shipping cost dynamically.
    Evaluates remembered shipping/landed cost formula from Google Sheet in memory.
    """
    weight = max(0.0, float(weight_lbs or 0.0))
    cost = max(0.0, float(unit_cost or 0.0))

    formulas = _CACHED_SHEET_FORMULAS
    shipping_formula = formulas.get("shipping_formula") or formulas.get("shipping", "")
    if shipping_formula:
        ctx = {"weight": weight, "cost": cost}
        return evaluate_sheet_formula(shipping_formula, ctx, default_val=10.50)

    # Standard shipping calculation when no custom shipping formula string is specified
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
    Columns are resolved dynamically based on the user's active sheet mapping.
    """
    from core.sheets.column_map import get_col_letter

    fee_pct = getattr(settings, "AMAZON_REFERRAL_FEE_PCT", 15.0) / 100.0
    shipping_cost = calculate_shipping_cost(weight_lbs, prime_cost)
    target_roi_pct = getattr(settings, "TARGET_ROI", 2.0)
    target_roi = target_roi_pct / 100.0

    cost = max(0.0, float(prime_cost or 0.0))
    price = max(0.0, float(current_sc_price or 0.0))
    total_cost = cost + shipping_cost

    formulas = _CACHED_SHEET_FORMULAS

    price_col = get_col_letter("price") or "N"
    cost_col = get_col_letter("cost") or "R"
    weight_col = get_col_letter("weight") or "M"
    shipping_col = get_col_letter("shipping") or "Q"
    landed_cost_col = get_col_letter("landed_cost") or "S"
    profit_col = get_col_letter("profit") or "T"
    base_roi_col = get_col_letter("base_roi") or "U"
    margin_col = get_col_letter("margin") or "V"

    base_price_formula = formulas.get(f"{price_col}_base_price") or formulas.get("base_price_formula") or formulas.get(price_col, "")
    base_roi_formula = formulas.get(f"{base_roi_col}_base_roi") or formulas.get("base_roi_formula") or formulas.get(base_roi_col, "")
    profit_formula = formulas.get(f"{profit_col}_profit") or formulas.get("profit_formula") or formulas.get(profit_col, "")
    margin_formula = formulas.get(f"{margin_col}_margin") or formulas.get("margin_formula") or formulas.get(margin_col, "")

    eval_ctx = {
        price_col: price,
        cost_col: cost,
        weight_col: weight_lbs,
        shipping_col: shipping_cost,
        landed_cost_col: total_cost,
        "price": price,
        "cost": cost,
        "shipping": shipping_cost,
        "landed_cost": total_cost,
        "fee_pct": fee_pct,
        "target_roi_frac": target_roi,
        "qty": 1,
        "revenue": price,
        "total_landed_cost": total_cost,
    }

    # Evaluate multi-pass spreadsheet dependency graph in memory
    evaluated_row = evaluate_universal_sheet_row(formulas, eval_ctx)

    # Evaluate profit from remembered sheet formula
    if profit_col in evaluated_row and profit_col != price_col:
        profit = evaluated_row[profit_col]
    elif profit_formula:
        profit = evaluate_sheet_formula(profit_formula, eval_ctx, default_val=price - total_cost - (price * fee_pct))
    else:
        profit = price - total_cost - (price * fee_pct)

    # Evaluate landed cost
    if landed_cost_col in evaluated_row:
        total_cost = evaluated_row[landed_cost_col]

    # Evaluate margin from remembered sheet formula
    if margin_col in evaluated_row:
        margin_pct = evaluated_row[margin_col]
        if abs(margin_pct) < 1.0 and margin_pct != 0.0:
            margin_pct *= 100.0
    elif margin_formula:
        margin_pct = evaluate_sheet_formula(margin_formula, eval_ctx, default_val=(profit / price * 100.0) if price > 0 else 0.0)
        if abs(margin_pct) < 1.0 and margin_pct != 0.0:
            margin_pct *= 100.0
    else:
        margin_pct = (profit / price * 100.0) if price > 0 else 0.0

    # Evaluate base ROI from remembered sheet formula
    if base_roi_col in evaluated_row:
        raw_roi = evaluated_row[base_roi_col]
        roi_pct = raw_roi * 100.0 if abs(raw_roi) < 1.0 and raw_roi != 0.0 else raw_roi
    elif base_roi_formula:
        raw_roi = evaluate_sheet_formula(base_roi_formula, eval_ctx, default_val=(profit / total_cost * 100.0) if total_cost > 0 else 0.0)
        roi_pct = raw_roi * 100.0 if abs(raw_roi) < 1.0 and raw_roi != 0.0 else raw_roi
    else:
        roi_pct = (profit / total_cost * 100.0) if total_cost > 0 else 0.0

    # Evaluate Floor Price from remembered sheet formula
    if base_price_formula:
        suggested_sc_price = evaluate_sheet_formula(base_price_formula, eval_ctx, default_val=(total_cost * (1.0 + target_roi)) / (1.0 - fee_pct) if fee_pct < 1.0 else price)
        suggested_sc_price = round(suggested_sc_price, 2)
    elif fee_pct < 1.0:
        suggested_sc_price = round((total_cost * (1.0 + target_roi)) / (1.0 - fee_pct), 2)
    else:
        suggested_sc_price = price

    return {
        "computed_cost_total": round(total_cost, 2),
        "current_profit": round(profit, 2),
        "computed_margin_pct": round(margin_pct, 2),
        "computed_roi_pct": round(roi_pct, 2),
        "suggested_sc_price": suggested_sc_price,
        "shipping_cost": round(shipping_cost, 2),
        "remembered_formula": base_roi_formula or f"={base_roi_col}",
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
    remembered from the Google Sheet. Columns are resolved dynamically based on the user's active sheet mapping.
    """
    from core.sheets.column_map import get_col_letter

    qty = max(1, int(quantity or 1))
    unit_price = max(0.0, float(unit_selling_price or 0.0))
    unit_cost = max(0.0, float(unit_buy_cost or 0.0))
    weight = max(0.0, float(weight_lbs or 0.0))

    total_weight = qty * weight
    total_buy_cost = qty * unit_cost
    total_revenue = qty * unit_price
    tier_shipping = calculate_shipping_cost(total_weight, total_buy_cost)
    tier_total_landed_cost = tier_shipping + total_buy_cost

    formulas = _CACHED_SHEET_FORMULAS

    qty_col = get_col_letter("temp_qty") or "X"
    price_col = get_col_letter("temp_price") or "Y"
    tier_ship_col = get_col_letter("tier_shipping") or "Z"
    tier_wt_col = get_col_letter("tier_weight") or "AA"
    tier_rev_col = get_col_letter("tier_revenue") or "AB"
    tier_cost_col = get_col_letter("tier_cost") or "AD"
    tier_tc_col = get_col_letter("tier_total_cost") or "AE"
    tier_prof_col = get_col_letter("tier_profit") or "AF"
    tier_off_col = get_col_letter("tier_pct_off") or "AG"
    tier_roi_col = get_col_letter("roi") or "AH"
    profit_col = get_col_letter("profit") or "AF"
    margin_col = get_col_letter("margin") or "V"

    tier_roi_formula = formulas.get(f"{tier_roi_col}_tier_roi") or formulas.get("tier_roi_formula") or formulas.get(tier_roi_col, "")
    profit_formula = formulas.get(f"{profit_col}_profit") or formulas.get("profit_formula") or formulas.get(profit_col, "")
    margin_formula = formulas.get(f"{margin_col}_margin") or formulas.get("margin_formula") or formulas.get(margin_col, "")

    eval_ctx = {
        qty_col: qty,
        price_col: unit_price,
        tier_ship_col: tier_shipping,
        tier_wt_col: total_weight,
        tier_cost_col: total_buy_cost,
        tier_rev_col: total_revenue,
        tier_tc_col: tier_total_landed_cost,
        get_col_letter("price"): unit_price,
        get_col_letter("cost"): unit_cost,
        "price": unit_price,
        "cost": unit_cost,
        "shipping": tier_shipping,
        "landed_cost": tier_total_landed_cost,
        "total_cost": tier_total_landed_cost,
        "fee_pct": fee_pct,
        "target_roi_frac": getattr(settings, "TARGET_ROI", 2.0) / 100.0,
        "qty": qty,
        "revenue": total_revenue,
        "total_landed_cost": tier_total_landed_cost,
    }

    # Evaluate multi-pass spreadsheet dependency graph in memory
    evaluated_row = evaluate_universal_sheet_row(formulas, eval_ctx)

    if tier_rev_col in evaluated_row:
        total_revenue = evaluated_row[tier_rev_col]
    if tier_tc_col in evaluated_row:
        tier_total_landed_cost = evaluated_row[tier_tc_col]

    # Evaluate tier profit from remembered sheet formula
    if tier_prof_col in evaluated_row:
        tier_profit = evaluated_row[tier_prof_col]
    elif profit_formula:
        tier_profit = evaluate_sheet_formula(profit_formula, eval_ctx, default_val=(total_revenue * (1.0 - fee_pct)) - tier_total_landed_cost)
    else:
        tier_profit = (total_revenue * (1.0 - fee_pct)) - tier_total_landed_cost

    # Evaluate tier margin from remembered sheet formula
    if margin_formula:
        tier_margin_pct = evaluate_sheet_formula(margin_formula, eval_ctx, default_val=(tier_profit / total_revenue * 100.0) if total_revenue > 0 else 0.0)
        if abs(tier_margin_pct) < 1.0 and tier_margin_pct != 0.0:
            tier_margin_pct *= 100.0
    else:
        tier_margin_pct = (tier_profit / total_revenue * 100.0) if total_revenue > 0 else 0.0

    # Evaluate tier ROI from remembered sheet formula
    if tier_roi_col in evaluated_row:
        raw_tier_roi = evaluated_row[tier_roi_col]
        tier_roi_pct = raw_tier_roi * 100.0 if abs(raw_tier_roi) < 1.0 and raw_tier_roi != 0.0 else raw_tier_roi
    elif tier_roi_formula:
        raw_tier_roi = evaluate_sheet_formula(tier_roi_formula, eval_ctx, default_val=(tier_profit / tier_total_landed_cost * 100.0) if tier_total_landed_cost > 0 else 0.0)
        tier_roi_pct = raw_tier_roi * 100.0 if abs(raw_tier_roi) < 1.0 and raw_tier_roi != 0.0 else raw_tier_roi
    else:
        tier_roi_pct = (tier_profit / tier_total_landed_cost * 100.0) if tier_total_landed_cost > 0 else 0.0

    return {
        "quantity": qty,
        "total_revenue": round(total_revenue, 2),
        "total_landed_cost": round(tier_total_landed_cost, 2),
        "tier_profit": round(tier_profit, 2),
        "tier_roi_pct": round(tier_roi_pct, 2),
        "tier_margin_pct": round(tier_margin_pct, 2),
        "computed_roi_pct": round(tier_roi_pct, 2),
        "computed_margin_pct": round(tier_margin_pct, 2),
        "remembered_formula": tier_roi_formula or f"={tier_roi_col}",
    }
