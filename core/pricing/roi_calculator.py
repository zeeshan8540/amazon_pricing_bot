import logging
import math
import re
from config.settings import settings
from typing import Dict, Any, Optional

logger = logging.getLogger("bot.roi_calculator")

import os
import json
from datetime import datetime

FORMULA_DB_PATH = os.path.join("state", "sheet_formulas_db.json")


class FormulaStore:
    """
    Persistent database for remembering and verifying Google Sheet formulas per spreadsheet & tab.
    Ensures formulas discovered from the user's sheet or configuration are persisted locally,
    verified on every startup, updated when user modifies the sheet, and seamlessly restored
    if the Google Sheets API experiences transient failures or returns static cells.
    """

    def __init__(self, db_path: str = FORMULA_DB_PATH):
        self.db_path = db_path
        os.makedirs(os.path.dirname(self.db_path), exist_ok=True)

    def _make_key(self, spreadsheet_id: str, sheet_name: str) -> str:
        s_id = str(spreadsheet_id or "").strip()
        s_name = str(sheet_name or "").strip().lower()
        return f"{s_id}::{s_name}"

    def load_db(self) -> Dict[str, Any]:
        if not os.path.exists(self.db_path):
            return {}
        try:
            with open(self.db_path, "r", encoding="utf-8") as f:
                return json.load(f)
        except Exception as e:
            logger.warning("Could not read formula database at %s: %s", self.db_path, e)
            return {}

    def save_db(self, db: Dict[str, Any]) -> None:
        try:
            temp_path = f"{self.db_path}.tmp"
            with open(temp_path, "w", encoding="utf-8") as f:
                json.dump(db, f, indent=2, ensure_ascii=False)
            if os.path.exists(self.db_path):
                os.replace(temp_path, self.db_path)
            else:
                os.rename(temp_path, self.db_path)
        except Exception as e:
            logger.warning("Could not write formula database to %s: %s", self.db_path, e)

    def get_stored_formulas(self, spreadsheet_id: str, sheet_name: str) -> Dict[str, str]:
        db = self.load_db()
        key = self._make_key(spreadsheet_id, sheet_name)
        entry = db.get(key)
        if entry and isinstance(entry, dict) and "formulas" in entry:
            return dict(entry.get("formulas") or {})
        return {}

    def save_formulas(
        self,
        spreadsheet_id: str,
        sheet_name: str,
        formulas: Dict[str, str],
        sample_row: int = 0,
    ) -> None:
        if not formulas:
            return
        db = self.load_db()
        key = self._make_key(spreadsheet_id, sheet_name)
        db[key] = {
            "spreadsheet_id": spreadsheet_id,
            "sheet_name": sheet_name,
            "sample_row": sample_row,
            "updated_at": datetime.now().isoformat(),
            "formulas": dict(formulas),
        }
        self.save_db(db)

    def verify_and_update_formulas(
        self,
        spreadsheet_id: str,
        sheet_name: str,
        current_formulas: Dict[str, str],
        sample_row: int = 0,
    ) -> Dict[str, str]:
        stored = self.get_stored_formulas(spreadsheet_id, sheet_name)
        has_real_formulas = any(
            str(v).strip().startswith("=") for v in (current_formulas or {}).values()
        )

        if has_real_formulas:
            changed = False
            for k, v in current_formulas.items():
                if stored.get(k) != v:
                    changed = True
                    break

            if changed or not stored:
                self.save_formulas(spreadsheet_id, sheet_name, current_formulas, sample_row=sample_row)
                logger.info(
                    "Google Sheet formulas updated in database for '%s' (sheet '%s'): %d formula(s) stored.",
                    spreadsheet_id,
                    sheet_name,
                    len(current_formulas),
                )
            else:
                logger.info(
                    "Google Sheet formulas verified with stored database for '%s' (sheet '%s').",
                    spreadsheet_id,
                    sheet_name,
                )
            return dict(current_formulas)
        else:
            if stored:
                logger.info(
                    "Using %d verified sheet formulas from persistent database for '%s' (sheet '%s'): %s",
                    len(stored),
                    spreadsheet_id,
                    sheet_name,
                    stored,
                )
                return dict(stored)
            return dict(current_formulas or {})


formula_store = FormulaStore()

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
    # Remove absolute reference dollar signs ($Q$4 -> Q4, $Q -> Q)
    expr = expr.replace('$', '')
    # Strip row numbers attached to column letters (e.g. S1282 -> S, AC1282 -> AC, Q1282 -> Q)
    expr = re.sub(r'([A-Za-z]+)\d+', lambda m: m.group(1).upper(), expr)
    # Convert percentages e.g. 15% -> (15/100.0) or 0.15 for Python eval compatibility
    expr = re.sub(r'(\d+(?:\.\d+)?)%', r'(\1/100.0)', expr)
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
    def excel_if(cond, true_val, false_val=0.0):
        return true_val if cond else false_val

    def excel_sum(*args):
        tot = 0.0
        for a in args:
            if isinstance(a, (list, tuple)):
                tot += sum(float(x or 0.0) for x in a)
            else:
                tot += float(a or 0.0)
        return tot

    def excel_and(*args):
        return all(bool(x) for x in args)

    def excel_or(*args):
        return any(bool(x) for x in args)

    def excel_not(x):
        return not bool(x)

    def excel_concat(*args):
        return "".join(str(x) for x in args)

    def excel_iferror(val, alt=0.0):
        return val if val is not None else alt

    scope: Dict[str, Any] = {
        "math": math,
        "min": min,
        "max": max,
        "round": round,
        "abs": abs,
        "IF": excel_if,
        "if": excel_if,
        "AND": excel_and,
        "and": excel_and,
        "OR": excel_or,
        "or": excel_or,
        "NOT": excel_not,
        "not": excel_not,
        "SUM": excel_sum,
        "sum": excel_sum,
        "CONCAT": excel_concat,
        "concat": excel_concat,
        "IFERROR": excel_iferror,
        "iferror": excel_iferror,
    }
    for k, v in (initial_values or {}).items():
        if isinstance(v, (int, float)):
            scope[str(k).upper()] = float(v)
            scope[str(k).lower()] = float(v)
        else:
            scope[str(k).upper()] = v
            scope[str(k).lower()] = v
            scope[str(k)] = v

    cleaned_formulas: Dict[str, str] = {}
    for col, f_str in (formulas_by_col or {}).items():
        if not f_str or not isinstance(f_str, str):
            continue
        col_str = str(col).strip()
        # Only process actual spreadsheet column letters (A-Z, AA-ZZ)
        if not re.fullmatch(r'[A-Za-z]{1,3}', col_str):
            continue
        cleaned = clean_excel_formula(f_str)
        if cleaned:
            cleaned_formulas[col_str.upper()] = cleaned

    # Iterative topological DAG relaxation solver
    for pass_num in range(max_passes):
        changed = False
        for col_letter, expr in cleaned_formulas.items():
            try:
                val = eval(expr, {"__builtins__": {}}, scope)
                if val is not None:
                    float_val = float(val)
                    if math.isfinite(float_val):
                        old_val = scope.get(col_letter)
                        if old_val is None or abs(old_val - float_val) > 1e-6:
                            scope[col_letter] = float_val
                            scope[col_letter.lower()] = float_val
                            changed = True
            except Exception:
                pass
        if not changed:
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

    def _excel_if(cond, true_val, false_val=0.0): return true_val if cond else false_val
    def _excel_and(*args): return all(bool(x) for x in args)
    def _excel_or(*args): return any(bool(x) for x in args)
    def _excel_not(x): return not bool(x)
    def _excel_sum(*args): return sum(float(x or 0.0) for x in args)

    safe_dict = {
        "math": math,
        "min": min,
        "max": max,
        "round": round,
        "abs": abs,
        "IF": _excel_if, "if": _excel_if,
        "AND": _excel_and, "and": _excel_and,
        "OR": _excel_or, "or": _excel_or,
        "NOT": _excel_not, "not": _excel_not,
        "SUM": _excel_sum, "sum": _excel_sum,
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

    # Universal semantic mappings for quantity tier columns
    for role_name in ("tier_profit", "profit"):
        let = get_col_letter(role_name)
        if let: col_map[let.upper()] = context.get("tier_profit", context.get("profit", revenue * (1.0 - fee_pct) - total_landed))
    for role_name in ("tier_total_cost", "total_cost", "landed_cost"):
        let = get_col_letter(role_name)
        if let: col_map[let.upper()] = context.get("tier_total_cost", context.get("total_cost", total_landed))
    for role_name in ("tier_cost", "total_buy_cost"):
        let = get_col_letter(role_name)
        if let: col_map[let.upper()] = context.get("tier_cost", context.get("total_buy_cost", cost * qty))
    for role_name in ("tier_shipping", "shipping"):
        let = get_col_letter(role_name)
        if let: col_map[let.upper()] = context.get("tier_shipping", shipping)
    for role_name in ("tier_revenue", "total_price"):
        let = get_col_letter(role_name)
        if let: col_map[let.upper()] = context.get("tier_revenue", context.get("total_price", revenue))
    for role_name in ("tier_dis_price", "dis_price"):
        let = get_col_letter(role_name)
        if let: col_map[let.upper()] = context.get("tier_dis_price", context.get("dis_price", revenue))

    # Ensure lowercase equivalents exist for all mapped column letters
    for k, v in list(col_map.items()):
        col_map[str(k).lower()] = v
        col_map[str(k).upper()] = v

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
    from core.sheets.column_map import get_col_letter
    weight = max(0.0, float(weight_lbs or 0.0))
    cost = max(0.0, float(unit_cost or 0.0))

    formulas = _CACHED_SHEET_FORMULAS
    ship_col = get_col_letter("shipping")
    tier_ship_col = get_col_letter("tier_shipping")
    shipping_formula = (
        formulas.get("shipping_formula")
        or (formulas.get(f"{ship_col}_shipping") if ship_col else "")
        or (formulas.get(ship_col) if ship_col and ship_col in formulas else "")
        or (formulas.get(f"{tier_ship_col}_shipping") if tier_ship_col else "")
        or formulas.get("shipping", "")
    )
    if shipping_formula:
        ctx = {
            "weight": weight, "cost": cost, "lb": weight, "lbs": weight,
            "N": weight, "M": weight, "AB": weight,
            "S": cost, "R": cost, "AE": cost,
        }
        wt_col = get_col_letter("weight")
        cost_col = get_col_letter("cost")
        tier_wt_col = get_col_letter("tier_weight")
        tier_cost_col = get_col_letter("tier_cost")
        if wt_col: ctx[wt_col.upper()] = weight; ctx[wt_col.lower()] = weight
        if cost_col: ctx[cost_col.upper()] = cost; ctx[cost_col.lower()] = cost
        if tier_wt_col: ctx[tier_wt_col.upper()] = weight; ctx[tier_wt_col.lower()] = weight
        if tier_cost_col: ctx[tier_cost_col.upper()] = cost; ctx[tier_cost_col.lower()] = cost
        val = evaluate_sheet_formula(shipping_formula, ctx, default_val=0.0)
        if val > 0:
            return val

    # Standard shipping calculation matching Google Sheet when no custom shipping formula string is specified
    # Google Sheet formula: IF(AND(weight>0, weight<=20), 10.99, IF(AND(weight>20, weight<=50), weight*0.55, weight*0.6)) + IF(AND(cost>0, cost<=20), 1.5, 0)
    if weight <= 20.0:
        base = 10.99
    elif weight <= 50.0:
        base = weight * 0.55
    else:
        base = weight * 0.60

    surcharge = 1.50 if cost <= 20.0 else 0.0
    return base + surcharge

def calculate_pricing_metrics(prime_cost: float, current_sc_price: float, weight_lbs: float = 0.0) -> Dict[str, Any]:
    """
    Computes all standard ROI, margin, and floor price metrics using the active formulas
    remembered from the Google Sheet (or LLM fallback) in memory.
    Columns are resolved dynamically based on the user's active sheet mapping.
    """
    from core.sheets.column_map import ACTIVE_COL_POSITIONS, get_col_letter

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
    base_roi_col = get_col_letter("base_roi") or get_col_letter("roi") or "U"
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
        "total_cost": total_cost,
        "fee_pct": fee_pct,
        "target_roi_frac": target_roi,
        "roi": target_roi,
        "qty": 1,
        "revenue": price,
        "total_landed_cost": total_cost,
        "net_revenue": price * (1.0 - fee_pct),
        "payout": price * (1.0 - fee_pct),
    }

    # Dynamically inject every mapped column into eval_ctx
    for role, col_idx in ACTIVE_COL_POSITIONS.items():
        col_let = get_col_letter(role)
        if not col_let:
            continue
        if role in ("price", "baseprice"):
            eval_ctx.setdefault(col_let, price)
        elif role in ("cost", "sourcecost", "buycost"):
            eval_ctx.setdefault(col_let, cost)
        elif role in ("shipping", "shippingcost"):
            eval_ctx.setdefault(col_let, shipping_cost)
        elif role in ("weight", "lb", "lbs"):
            eval_ctx.setdefault(col_let, weight_lbs)
        elif role in ("landed_cost", "totalcost"):
            eval_ctx.setdefault(col_let, total_cost)
        elif role in ("net_revenue", "payout", "net_payout"):
            eval_ctx.setdefault(col_let, price * (1.0 - fee_pct))
        elif role in ("amazon_fee", "fee"):
            eval_ctx.setdefault(col_let, fee_pct)

    eval_ctx.setdefault("P", fee_pct)
    eval_ctx.setdefault("Q", price * (1.0 - fee_pct))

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
    if price_col in evaluated_row and price_col != cost_col:
        suggested_sc_price = round(evaluated_row[price_col], 2)
    elif base_price_formula:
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
    Interconnected formulas are resolved topologically via multi-pass spreadsheet DAG evaluation.
    """
    from core.sheets.column_map import ACTIVE_COL_POSITIONS, get_col_letter

    qty = max(1, int(quantity or 1))
    unit_price = max(0.0, float(unit_selling_price or 0.0))
    unit_cost = max(0.0, float(unit_buy_cost or 0.0))
    weight = max(0.0, float(weight_lbs or 0.0))

    total_weight = qty * weight
    total_buy_cost = qty * unit_cost
    total_revenue = qty * unit_price
    tier_shipping = calculate_shipping_cost(total_weight, total_buy_cost)
    tier_total_landed_cost = tier_shipping + total_buy_cost
    tier_profit = (total_revenue * (1.0 - fee_pct)) - tier_total_landed_cost
    baseline_roi_pct = (tier_profit / tier_total_landed_cost * 100.0) if tier_total_landed_cost > 0 else 0.0
    baseline_margin_pct = (tier_profit / total_revenue * 100.0) if total_revenue > 0 else 0.0

    formulas = _CACHED_SHEET_FORMULAS

    qty_col = get_col_letter("temp_qty")
    price_col = get_col_letter("temp_price")
    tier_ship_col = get_col_letter("tier_shipping")
    tier_wt_col = get_col_letter("tier_weight")
    tier_rev_col = get_col_letter("tier_revenue")
    tier_dis_price_col = get_col_letter("tier_dis_price")
    tier_dis_col = tier_dis_price_col
    tier_cost_col = get_col_letter("tier_cost")
    tier_tc_col = get_col_letter("tier_total_cost")
    tier_prof_col = get_col_letter("tier_profit")
    tier_off_col = get_col_letter("tier_pct_off")
    tier_roi_col = get_col_letter("tier_roi") or get_col_letter("roi") or get_col_letter("base_roi")
    profit_col = get_col_letter("profit") or tier_prof_col
    margin_col = get_col_letter("margin")

    eval_ctx = {
        # Semantic variable names
        "qty": qty,
        "quantity": qty,
        "price": unit_price,
        "unit_price": unit_price,
        "cost": unit_cost,
        "unit_cost": unit_cost,
        "shipping": tier_shipping,
        "tier_shipping": tier_shipping,
        "weight": total_weight,
        "total_weight": total_weight,
        "revenue": total_revenue,
        "total_price": total_revenue,
        "dis_price": total_revenue,
        "tier_cost": total_buy_cost,
        "total_buy_cost": total_buy_cost,
        "total_cost": tier_total_landed_cost,
        "total_landed_cost": tier_total_landed_cost,
        "tier_total_cost": tier_total_landed_cost,
        "tier_profit": tier_profit,
        "profit": tier_profit,
        "fee_pct": fee_pct,
        "target_roi_frac": getattr(settings, "TARGET_ROI", 2.0) / 100.0,
        "roi": getattr(settings, "TARGET_ROI", 2.0) / 100.0,
        "net_revenue": total_revenue * (1.0 - fee_pct),
        "payout": total_revenue * (1.0 - fee_pct),
    }

    # Dynamically map all active column positions
    for role, col_idx in ACTIVE_COL_POSITIONS.items():
        col_let = get_col_letter(role)
        if not col_let:
            continue
        if role in ("temp_qty", "qty"):
            eval_ctx.setdefault(col_let, qty)
        elif role in ("temp_price", "dis_unit_price", "candidate_price"):
            eval_ctx.setdefault(col_let, unit_price)
        elif role == "price":
            eval_ctx.setdefault(col_let, unit_price)
        elif role == "cost":
            eval_ctx.setdefault(col_let, unit_cost)
        elif role == "tier_cost":
            eval_ctx.setdefault(col_let, total_buy_cost)
        elif role == "shipping":
            eval_ctx.setdefault(col_let, calculate_shipping_cost(weight, unit_cost))
        elif role == "tier_shipping":
            eval_ctx.setdefault(col_let, tier_shipping)
        elif role == "weight":
            eval_ctx.setdefault(col_let, weight)
        elif role == "tier_weight":
            eval_ctx.setdefault(col_let, total_weight)
        elif role in ("tier_revenue", "total_price"):
            eval_ctx.setdefault(col_let, total_revenue)
        elif role in ("tier_dis_price", "dis_price"):
            eval_ctx.setdefault(col_let, total_revenue)
        elif role == "landed_cost":
            eval_ctx.setdefault(col_let, unit_cost + calculate_shipping_cost(weight, unit_cost))
        elif role == "tier_total_cost":
            eval_ctx.setdefault(col_let, tier_total_landed_cost)
        elif role in ("tier_profit", "profit"):
            eval_ctx.setdefault(col_let, tier_profit)
        elif role in ("net_revenue", "payout", "net_payout"):
            eval_ctx.setdefault(col_let, total_revenue * (1.0 - fee_pct))
        elif role in ("amazon_fee", "fee"):
            eval_ctx.setdefault(col_let, fee_pct)
        elif role == "tier_pct_off":
            eval_ctx.setdefault(col_let, 0.0)

    # Standard fallback letter aliases so NO formula fails with NameError
    eval_ctx.setdefault("P", fee_pct)
    eval_ctx.setdefault("Q", total_revenue * (1.0 - fee_pct))
    eval_ctx.setdefault("X", qty)

    # In modern Google Sheets: Y is quantity (Col Y), Z is candidate discount price (Col Z)
    # Check if formulas reference Y*N or Y*S or Z*Y or if temp_qty is mapped to Y
    if qty_col == "Y" or any("Y" in str(f) and ("N" in str(f) or "S" in str(f) or "Z" in str(f)) for f in formulas.values()):
        eval_ctx["Y"] = qty
        eval_ctx["Z"] = unit_price
    else:
        eval_ctx.setdefault("Y", qty)
        eval_ctx.setdefault("Z", unit_price)

    eval_ctx.setdefault("AA", tier_shipping)
    eval_ctx.setdefault("AB", total_weight)
    eval_ctx.setdefault("AC", total_revenue)
    eval_ctx.setdefault("AD", total_revenue)
    eval_ctx.setdefault("AE", total_buy_cost)
    eval_ctx.setdefault("AF", tier_total_landed_cost)
    eval_ctx.setdefault("AG", tier_profit)
    eval_ctx.setdefault("AH", 0.0)
    eval_ctx.setdefault("AI", baseline_roi_pct / 100.0)
    eval_ctx.setdefault("BC", baseline_roi_pct / 100.0)

    # Base Qty 1 columns available to tiered formulas (e.g. AB = Y * N, AE = Y * S, AC = Y * O)
    base_price_col = get_col_letter("price")
    base_cost_col = get_col_letter("cost")
    base_weight_col = get_col_letter("weight")
    base_ship_col = get_col_letter("shipping")
    base_landed_col = get_col_letter("landed_cost")

    if base_cost_col and base_cost_col not in eval_ctx:
        eval_ctx[base_cost_col] = unit_cost
    if base_price_col and base_price_col not in eval_ctx:
        eval_ctx[base_price_col] = unit_price
    if base_weight_col and base_weight_col not in eval_ctx:
        eval_ctx[base_weight_col] = weight
    if base_ship_col and base_ship_col not in eval_ctx:
        eval_ctx[base_ship_col] = calculate_shipping_cost(weight, unit_cost)
    if base_landed_col and base_landed_col not in eval_ctx:
        eval_ctx[base_landed_col] = unit_cost + calculate_shipping_cost(weight, unit_cost)

    eval_ctx.setdefault("N", weight)
    eval_ctx.setdefault("S", unit_cost)
    eval_ctx.setdefault("O", unit_price)

    # Multi-pass universal evaluation across all columns
    evaluated_row = evaluate_universal_sheet_row(formulas, eval_ctx)

    # Resolve revenue and total cost from evaluated row safely
    if tier_dis_col and tier_dis_col in evaluated_row and tier_dis_col != "A":
        total_revenue = evaluated_row[tier_dis_col]
    elif tier_rev_col and tier_rev_col in evaluated_row and tier_rev_col != "A":
        total_revenue = evaluated_row[tier_rev_col]

    if tier_tc_col and tier_tc_col in evaluated_row and tier_tc_col != "A":
        eval_tc = evaluated_row[tier_tc_col]
        if eval_tc > 0:
            tier_total_landed_cost = eval_tc

    tier_roi_formula = (
        formulas.get(f"{tier_roi_col}_tier_roi")
        or formulas.get("tier_roi_formula")
        or (formulas.get(tier_roi_col) if tier_roi_col else "")
        or formulas.get("roi", "")
    )
    profit_formula = (
        formulas.get(f"{tier_prof_col}_tier_profit")
        or formulas.get(f"{tier_prof_col}_profit")
        or formulas.get("tier_profit_formula")
        or formulas.get("profit_formula")
        or (formulas.get(tier_prof_col) if tier_prof_col else "")
    )
    margin_formula = (
        formulas.get(f"{margin_col}_margin")
        or formulas.get("margin_formula")
        or (formulas.get(margin_col) if margin_col else "")
    )

    # Profit
    if tier_prof_col and tier_prof_col in evaluated_row and tier_prof_col != "A":
        tier_profit = evaluated_row[tier_prof_col]
    elif profit_formula:
        tier_profit = evaluate_sheet_formula(profit_formula, eval_ctx, default_val=(total_revenue * (1.0 - fee_pct)) - tier_total_landed_cost)
    else:
        tier_profit = (total_revenue * (1.0 - fee_pct)) - tier_total_landed_cost

    # Margin
    if margin_formula:
        tier_margin_pct = evaluate_sheet_formula(margin_formula, eval_ctx, default_val=(tier_profit / total_revenue * 100.0) if total_revenue > 0 else 0.0)
        if abs(tier_margin_pct) < 1.0 and tier_margin_pct != 0.0:
            tier_margin_pct *= 100.0
    else:
        tier_margin_pct = (tier_profit / total_revenue * 100.0) if total_revenue > 0 else 0.0

    # True ROI % calculated directly from profit and landed cost baseline
    calc_roi_pct = (tier_profit / tier_total_landed_cost * 100.0) if tier_total_landed_cost > 0 else 0.0

    # Guard against explicit column collision where tier_roi was mapped to the exact same column as tier_pct_off
    is_col_collision = bool(tier_roi_col and tier_off_col and tier_roi_col == tier_off_col)

    raw_tier_roi = None
    if not is_col_collision and tier_roi_col and tier_roi_col in evaluated_row and tier_roi_col != "A":
        raw_tier_roi = evaluated_row[tier_roi_col]
    elif tier_roi_formula:
        raw_tier_roi = evaluate_sheet_formula(tier_roi_formula, eval_ctx, default_val=calc_roi_pct / 100.0)

    if raw_tier_roi is not None:
        if abs(raw_tier_roi) < 1.0 and raw_tier_roi != 0.0:
            raw_tier_roi *= 100.0
        tier_roi_pct = raw_tier_roi
    else:
        tier_roi_pct = calc_roi_pct


    # %age OFF
    tier_pct_off = 0.0
    if tier_off_col and tier_off_col in evaluated_row and tier_off_col != "A":
        raw_off = evaluated_row[tier_off_col]
        tier_pct_off = raw_off * 100.0 if abs(raw_off) < 1.0 and raw_off != 0.0 else raw_off
    elif "AH" in evaluated_row:
        raw_off = evaluated_row["AH"]
        tier_pct_off = raw_off * 100.0 if abs(raw_off) < 1.0 and raw_off != 0.0 else raw_off

    return {
        "quantity": qty,
        "total_revenue": round(total_revenue, 2),
        "total_landed_cost": round(tier_total_landed_cost, 2),
        "tier_profit": round(tier_profit, 2),
        "tier_roi_pct": round(tier_roi_pct, 2),
        "tier_margin_pct": round(tier_margin_pct, 2),
        "tier_pct_off": round(tier_pct_off, 2),
        "computed_roi_pct": round(tier_roi_pct, 2),
        "computed_margin_pct": round(tier_margin_pct, 2),
        "remembered_formula": tier_roi_formula or f"={tier_roi_col}",
    }
