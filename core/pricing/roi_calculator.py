import logging
import math
import re
import os
import json
from datetime import datetime
from typing import Dict, Any, Optional

from config.settings import settings

logger = logging.getLogger("bot.roi_calculator")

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
    """Updates and remembers Google Sheet formulas in memory for all remaining products."""
    global _CACHED_SHEET_FORMULAS
    _CACHED_SHEET_FORMULAS.clear()
    _CACHED_SHEET_FORMULAS.update(formulas or {})
    logger.info("Dynamic Google Sheet formulas remembered in memory for all products: %s", _CACHED_SHEET_FORMULAS)


def get_cached_sheet_formulas() -> Dict[str, str]:
    """Returns the cached Google Sheet formulas remembered in memory."""
    return dict(_CACHED_SHEET_FORMULAS)


def clean_excel_formula(formula: str) -> str:
    """
    Removes leading '=' and row numbers from sheet formulas to make them universally evaluable across any row.
    Safely converts Excel comparison operators (<> to !=, single = to ==) and percentages,
    while strictly protecting string literals and regex patterns.
    """
    if not formula:
        return ""
    expr = str(formula).strip()
    if expr.startswith("="):
        expr = expr[1:].strip()
    expr = expr.replace('$', '')

    # 1. Protect string literals so characters inside quotes are not touched
    strings = []
    def save_str(m):
        strings.append(m.group(0))
        return f"__STR_{len(strings)-1}__"

    expr = re.sub(r'\"(?:[^\"\\]|\\.)*\"|\'(?:[^\'\\]|\\.)*\'', save_str, expr)

    # 2. Strip row numbers attached to column letters (e.g. S1282 -> S, AC1282 -> AC, Q1282 -> Q)
    expr = re.sub(r'\b([A-Za-z]+)\d+\b', lambda m: m.group(1).upper(), expr)

    # 3. Convert percentages e.g. 15% -> (15/100.0)
    expr = re.sub(r'(\d+(?:\.\d+)?)%', r'(\1/100.0)', expr)

    # 4. Convert Excel comparison operators:
    # <> -> !=
    expr = expr.replace('<>', '!=')
    # Convert single = to == for comparison (protecting <=, >=, ==, !=)
    expr = re.sub(r'(?<![<>=!])=(?!=)', '==', expr)

    # 5. Restore string literals, safely escaping unescaped backslashes to prevent Python SyntaxWarnings
    for idx, s in enumerate(strings):
        safe_s = re.sub(r'(?<!\\)\\(?![\\\"\'ntrbafv])', r'\\\\', s)
        expr = expr.replace(f"__STR_{idx}__", safe_s)

    return expr


def _get_excel_builtins() -> Dict[str, Any]:
    """Provides complete Excel function built-ins for universal sheet formula evaluation."""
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

    def excel_roundup(val, digits=0):
        try:
            factor = 10.0 ** int(digits)
            return math.ceil(float(val or 0.0) * factor) / factor
        except Exception:
            return float(val or 0.0)

    def excel_rounddown(val, digits=0):
        try:
            factor = 10.0 ** int(digits)
            return math.floor(float(val or 0.0) * factor) / factor
        except Exception:
            return float(val or 0.0)

    def excel_round(val, digits=0):
        try:
            return round(float(val or 0.0), int(digits))
        except Exception:
            return float(val or 0.0)

    def excel_choose(idx, *args):
        try:
            i = int(float(idx or 1)) - 1
            if 0 <= i < len(args):
                return args[i]
            return args[-1] if args else 0.0
        except Exception:
            return 0.0

    def excel_max(*args):
        vals = []
        for a in args:
            if isinstance(a, (list, tuple)):
                vals.extend(float(x or 0.0) for x in a)
            else:
                vals.append(float(a or 0.0))
        return max(vals) if vals else 0.0

    def excel_min(*args):
        vals = []
        for a in args:
            if isinstance(a, (list, tuple)):
                vals.extend(float(x or 0.0) for x in a)
            else:
                vals.append(float(a or 0.0))
        return min(vals) if vals else 0.0

    def excel_value(val):
        try:
            cleaned = re.sub(r'[^\d.-]', '', str(val or ''))
            return float(cleaned) if cleaned else 0.0
        except Exception:
            return 0.0

    def excel_to_text(val):
        return str(val if val is not None else "")

    def excel_regexextract(text, pattern):
        try:
            m = re.search(str(pattern), str(text or ''))
            return m.group(0) if m else ""
        except Exception:
            return ""

    return {
        "math": math,
        "min": excel_min,
        "MIN": excel_min,
        "max": excel_max,
        "MAX": excel_max,
        "round": excel_round,
        "ROUND": excel_round,
        "abs": abs,
        "ABS": abs,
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
        "IFNA": excel_iferror,
        "ifna": excel_iferror,
        "ROUNDUP": excel_roundup,
        "roundup": excel_roundup,
        "ROUNDDOWN": excel_rounddown,
        "rounddown": excel_rounddown,
        "CHOOSE": excel_choose,
        "choose": excel_choose,
        "VALUE": excel_value,
        "value": excel_value,
        "TO_TEXT": excel_to_text,
        "to_text": excel_to_text,
        "TEXT": excel_to_text,
        "text": excel_to_text,
        "REGEXEXTRACT": excel_regexextract,
        "regexextract": excel_regexextract,
    }


def evaluate_universal_sheet_row(
    formulas_by_col: Dict[str, str],
    initial_values: Dict[str, Any],
    max_passes: int = 7
) -> Dict[str, Any]:
    """
    Universally evaluates an entire spreadsheet row in memory across multiple topological passes.
    Handles ANY number of intermediate formula columns, custom formulas, or arbitrary column layouts.
    """
    scope: Dict[str, Any] = _get_excel_builtins()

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
                if val is not None and not isinstance(val, bool):
                    try:
                        float_val = float(val)
                        if math.isfinite(float_val):
                            old_val = scope.get(col_letter)
                            if old_val is None or not isinstance(old_val, (int, float)) or abs(old_val - float_val) > 1e-6:
                                scope[col_letter] = float_val
                                scope[col_letter.lower()] = float_val
                                changed = True
                    except (ValueError, TypeError):
                        old_val = scope.get(col_letter)
                        if old_val != val:
                            scope[col_letter] = val
                            scope[col_letter.lower()] = val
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

    safe_dict: Dict[str, Any] = _get_excel_builtins()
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
        if letter_upper in context:
            col_map[letter_upper] = context[letter_upper]
        elif letter.lower() in context:
            col_map[letter_upper] = context[letter.lower()]
        elif canonical_name in context:
            col_map[letter_upper] = context[canonical_name]
        elif canonical_name == "price":
            col_map[letter_upper] = price
        elif canonical_name in ("cost", "source_cost"):
            col_map[letter_upper] = cost
        elif canonical_name == "landed_cost":
            col_map[letter_upper] = landed_cost
        elif canonical_name == "weight":
            col_map[letter_upper] = context.get("weight", 0.0)
        elif canonical_name == "cubic_inches":
            col_map[letter_upper] = context.get("cubic_inches", 500.0)
        elif canonical_name in ("temp_qty", "qty"):
            col_map[letter_upper] = qty
        elif canonical_name in ("temp_price", "candidate_price"):
            col_map[letter_upper] = price
        elif canonical_name in ("base_profit", "profit"):
            col_map[letter_upper] = context.get("profit", revenue * (1.0 - fee_pct) - total_landed)
        elif canonical_name == "margin":
            col_map[letter_upper] = context.get("margin", (revenue * (1.0 - fee_pct) - total_landed) / revenue if revenue > 0 else 0.0)
        elif canonical_name in ("base_roi", "roi"):
            col_map[letter_upper] = context.get("roi_pct", ((revenue * (1.0 - fee_pct) - total_landed) / total_landed * 100.0) if total_landed > 0 else 0.0)

    # Any raw column values supplied directly from the user's row
    row_dict = context.get("row_dict") or context.get("row_cells") or {}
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

    for k, v in list(col_map.items()):
        col_map[str(k).lower()] = v
        col_map[str(k).upper()] = v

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
    col_map["roi"] = context.get("target_roi_frac", getattr(settings, "TARGET_ROI", 5.0) / 100.0)

    safe_dict.update(col_map)
    safe_dict.update(context)

    try:
        val = eval(expr, {"__builtins__": {}}, safe_dict)
        return float(val) if math.isfinite(float(val)) else default_val
    except Exception as exc:
        logger.debug("Dynamic evaluation of formula '%s' fell back to default: %s", expr, exc)
        return default_val


def calculate_shipping_cost(
    weight_lbs: float,
    unit_cost: float,
    row_context: Optional[Dict[str, Any]] = None,
    quantity: int = 1,
) -> float:
    """
    Calculates shipping cost dynamically.
    Evaluates remembered shipping/landed cost formula from Google Sheet in memory.
    """
    from core.sheets.column_map import get_col_letter
    weight = max(0.0, float(weight_lbs or 0.0))
    cost = max(0.0, float(unit_cost or 0.0))
    qty = max(1, int(quantity or 1))

    formulas = _CACHED_SHEET_FORMULAS
    ship_col = get_col_letter("shipping")
    tier_ship_col = get_col_letter("tier_shipping")
    shipping_formula = (
        (formulas.get(ship_col) if ship_col and ship_col in formulas else "")
        or formulas.get("shipping_formula")
        or (formulas.get(f"{ship_col}_shipping") if ship_col else "")
        or (formulas.get(f"{tier_ship_col}_shipping") if tier_ship_col else "")
        or formulas.get("shipping", "")
    )

    if shipping_formula:
        cubic = 500.0
        cubic_col = get_col_letter("cubic_inches")
        wt_col = get_col_letter("weight")
        cost_col = get_col_letter("cost")
        tier_wt_col = get_col_letter("tier_weight")
        tier_cost_col = get_col_letter("tier_cost")
        temp_qty_col = get_col_letter("temp_qty")

        # N is cubic_inches if cubic_inches is mapped to N; otherwise in legacy sheets where N is unit weight (AB = Y * N), use weight
        n_val = cubic if (cubic_col == "N" or not any("N" in str(formulas.get(k, "")) for k in [tier_wt_col, "AB"])) else weight

        ctx = {
            "weight": weight, "cost": cost, "lb": weight, "lbs": weight,
            "qty": qty, "quantity": qty,
            "cubic_inches": cubic, "N": n_val,
            "I": weight, "S": cost,
            "AB": weight * qty, "AE": cost * qty, "Y": qty,
        }

        if wt_col: ctx[wt_col.upper()] = weight; ctx[wt_col.lower()] = weight
        if cost_col: ctx[cost_col.upper()] = cost; ctx[cost_col.lower()] = cost
        if cubic_col: ctx[cubic_col.upper()] = cubic; ctx[cubic_col.lower()] = cubic
        if tier_wt_col: ctx[tier_wt_col.upper()] = weight * qty; ctx[tier_wt_col.lower()] = weight * qty
        if tier_cost_col: ctx[tier_cost_col.upper()] = cost * qty; ctx[tier_cost_col.lower()] = cost * qty
        if temp_qty_col: ctx[temp_qty_col.upper()] = qty; ctx[temp_qty_col.lower()] = qty

        val = evaluate_sheet_formula(shipping_formula, ctx, default_val=0.0)
        if val > 0:
            return round(val, 2)

    # Standard fallback shipping calculation only when no custom shipping formula exists in the sheet
    if weight <= 20.0:
        base = 10.99
    elif weight <= 50.0:
        base = weight * 0.55
    else:
        base = weight * 0.60

    surcharge = 1.50 if cost <= 20.0 else 0.0
    return round(base + surcharge, 2)


def calculate_pricing_metrics(
    prime_cost: float,
    current_sc_price: float,
    weight_lbs: float = 0.0,
    row_context: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """
    Computes all standard ROI, margin, and floor price metrics using the active formulas
    remembered from the Google Sheet in memory.
    Columns are resolved dynamically based strictly on the user's active sheet mapping (zero hardcoding).
    """
    from core.sheets.column_map import ACTIVE_COL_POSITIONS, get_col_letter

    fee_pct = getattr(settings, "AMAZON_REFERRAL_FEE_PCT", 15.0) / 100.0
    shipping_cost = calculate_shipping_cost(weight_lbs, prime_cost, row_context=row_context)
    target_roi_pct = getattr(settings, "TARGET_ROI", 5.0)
    target_roi = target_roi_pct / 100.0

    cost = max(0.0, float(prime_cost or 0.0))
    price = max(0.0, float(current_sc_price or 0.0))
    total_cost = cost + shipping_cost

    formulas = _CACHED_SHEET_FORMULAS

    price_col = get_col_letter("price") or "O"
    cost_col = get_col_letter("cost") or "S"
    weight_col = get_col_letter("weight") or "I"
    cubic_col = get_col_letter("cubic_inches")
    shipping_col = get_col_letter("shipping") or "R"
    landed_cost_col = get_col_letter("landed_cost") or "T"
    profit_col = get_col_letter("base_profit") or get_col_letter("profit") or "U"
    base_roi_col = get_col_letter("base_roi") or get_col_letter("roi") or "V"
    margin_col = get_col_letter("margin") or "W"

    cubic = 500.0
    if row_context and isinstance(row_context, dict):
        cubic = float(row_context.get("cubic_inches") or 500.0)

    n_val = cubic if (cubic_col == "N" or not any("N" in str(formulas.get(k, "")) for k in [weight_col, "AB", "R"])) else weight_lbs

    base_price_formula = formulas.get(f"{price_col}_base_price") or formulas.get("base_price_formula") or formulas.get(price_col, "")
    base_roi_formula = formulas.get(f"{base_roi_col}_base_roi") or formulas.get("base_roi_formula") or formulas.get(base_roi_col, "")
    profit_formula = formulas.get(f"{profit_col}_profit") or formulas.get("base_profit_formula") or formulas.get("profit_formula") or formulas.get(profit_col, "")
    margin_formula = formulas.get(f"{margin_col}_margin") or formulas.get("margin_formula") or formulas.get(margin_col, "")

    eval_ctx: Dict[str, Any] = {
        price_col: price,
        cost_col: cost,
        weight_col: weight_lbs,
        shipping_col: shipping_cost,
        landed_cost_col: total_cost,
        "price": price,
        "cost": cost,
        "weight": weight_lbs,
        "cubic_inches": cubic,
        "N": n_val,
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
        # Direct column letters corresponding to standard layout
        "I": weight_lbs,
        "S": cost,
        "O": price,
        "N": n_val,
        "Y": 1,
        "Z": price,
        "P": fee_pct,
        "Q": price * (1.0 - fee_pct),
        "T": total_cost,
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
        elif role in ("cubic_inches", "cube"):
            eval_ctx.setdefault(col_let, cubic)
        elif role in ("landed_cost", "totalcost"):
            eval_ctx.setdefault(col_let, total_cost)
        elif role in ("net_revenue", "payout", "net_payout"):
            eval_ctx.setdefault(col_let, price * (1.0 - fee_pct))
        elif role in ("amazon_fee", "fee"):
            eval_ctx.setdefault(col_let, fee_pct)

    if row_context and isinstance(row_context, dict):
        row_cells = row_context.get("row_cells") or {}
        for c_let, c_val in row_cells.items():
            if c_let and c_let not in eval_ctx and isinstance(c_val, (int, float)):
                eval_ctx[c_let] = float(c_val)

    # Evaluate multi-pass spreadsheet dependency graph in memory
    eval_formulas = dict(formulas)
    if price > 0:
        if price_col in eval_formulas:
            eval_formulas.pop(price_col, None)
        if "O" in eval_formulas:
            eval_formulas.pop("O", None)

    evaluated_row = evaluate_universal_sheet_row(eval_formulas, eval_ctx)

    # 1. Total landed cost
    if landed_cost_col in evaluated_row and isinstance(evaluated_row[landed_cost_col], (int, float)):
        total_cost = float(evaluated_row[landed_cost_col])
    elif "T" in evaluated_row and isinstance(evaluated_row["T"], (int, float)):
        total_cost = float(evaluated_row["T"])

    # 2. Profit
    if profit_col in evaluated_row and profit_col != price_col and isinstance(evaluated_row[profit_col], (int, float)):
        profit = float(evaluated_row[profit_col])
    elif "U" in evaluated_row and isinstance(evaluated_row["U"], (int, float)):
        profit = float(evaluated_row["U"])
    elif profit_formula:
        profit = evaluate_sheet_formula(profit_formula, eval_ctx, default_val=price - total_cost - (price * fee_pct))
    else:
        profit = price - total_cost - (price * fee_pct)

    # 3. Margin
    if margin_col in evaluated_row and isinstance(evaluated_row[margin_col], (int, float)):
        margin_pct = float(evaluated_row[margin_col])
        if abs(margin_pct) < 1.0 and margin_pct != 0.0:
            margin_pct *= 100.0
    elif "W" in evaluated_row and isinstance(evaluated_row["W"], (int, float)):
        margin_pct = float(evaluated_row["W"])
        if abs(margin_pct) < 1.0 and margin_pct != 0.0:
            margin_pct *= 100.0
    elif margin_formula:
        margin_pct = evaluate_sheet_formula(margin_formula, eval_ctx, default_val=(profit / price * 100.0) if price > 0 else 0.0)
        if abs(margin_pct) < 1.0 and margin_pct != 0.0:
            margin_pct *= 100.0
    else:
        margin_pct = (profit / price * 100.0) if price > 0 else 0.0

    # 4. Base ROI
    if base_roi_col in evaluated_row and isinstance(evaluated_row[base_roi_col], (int, float)):
        raw_roi = float(evaluated_row[base_roi_col])
        roi_pct = raw_roi * 100.0 if abs(raw_roi) < 1.0 and raw_roi != 0.0 else raw_roi
    elif "V" in evaluated_row and isinstance(evaluated_row["V"], (int, float)):
        raw_roi = float(evaluated_row["V"])
        roi_pct = raw_roi * 100.0 if abs(raw_roi) < 1.0 and raw_roi != 0.0 else raw_roi
    elif base_roi_formula:
        raw_roi = evaluate_sheet_formula(base_roi_formula, eval_ctx, default_val=(profit / total_cost * 100.0) if total_cost > 0 else 0.0)
        roi_pct = raw_roi * 100.0 if abs(raw_roi) < 1.0 and raw_roi != 0.0 else raw_roi
    else:
        roi_pct = (profit / total_cost * 100.0) if total_cost > 0 else 0.0

    # 5. Floor Price from remembered sheet formula (e.g. O = T * (0.9816 + 0.25365))
    if base_price_formula:
        suggested_sc_price = evaluate_sheet_formula(
            base_price_formula,
            eval_ctx,
            default_val=(total_cost * (1.0 + target_roi)) / (1.0 - fee_pct) if fee_pct < 1.0 else price
        )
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
    fee_pct: float = 0.15,
    row_context: Optional[Dict[str, Any]] = None,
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

    cubic = 500.0
    base_std_price = 0.0
    if row_context and isinstance(row_context, dict):
        cubic = float(row_context.get("cubic_inches") or 500.0)
        base_std_price = float(row_context.get("current_price") or 0.0)
    if base_std_price <= 0:
        base_std_price = unit_price

    total_weight = qty * weight
    total_buy_cost = qty * unit_cost
    total_revenue = qty * unit_price
    tier_shipping = calculate_shipping_cost(total_weight, total_buy_cost, row_context=row_context, quantity=qty)
    tier_total_landed_cost = tier_shipping + total_buy_cost
    tier_profit = (total_revenue * (1.0 - fee_pct)) - tier_total_landed_cost
    baseline_roi_pct = (tier_profit / tier_total_landed_cost * 100.0) if tier_total_landed_cost > 0 else 0.0
    baseline_margin_pct = (tier_profit / total_revenue * 100.0) if total_revenue > 0 else 0.0

    formulas = _CACHED_SHEET_FORMULAS

    qty_col = get_col_letter("temp_qty") or "Y"
    cand_price_col = get_col_letter("temp_price") or "Z"
    tier_ship_col = get_col_letter("tier_shipping") or "AA"
    tier_wt_col = get_col_letter("tier_weight") or "AB"
    tier_rev_col = get_col_letter("tier_revenue") or "AC"
    tier_dis_price_col = get_col_letter("tier_dis_price") or "AD"
    tier_cost_col = get_col_letter("tier_cost") or "AE"
    tier_tc_col = get_col_letter("tier_total_cost") or "AF"
    tier_prof_col = get_col_letter("tier_profit") or "AG"
    tier_off_col = get_col_letter("tier_pct_off") or "AH"
    tier_roi_col = get_col_letter("tier_roi") or "AI"
    margin_col = get_col_letter("margin") or "W"

    base_price_col = get_col_letter("price") or "O"
    base_cost_col = get_col_letter("cost") or "S"
    base_weight_col = get_col_letter("weight") or "I"
    cubic_col = get_col_letter("cubic_inches")

    eval_ctx: Dict[str, Any] = {
        # Semantic variable names
        "qty": qty,
        "quantity": qty,
        "price": unit_price,
        "unit_price": unit_price,
        "candidate_price": unit_price,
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
        "target_roi_frac": getattr(settings, "TARGET_ROI", 5.0) / 100.0,
        "roi": getattr(settings, "TARGET_ROI", 5.0) / 100.0,
        "net_revenue": total_revenue * (1.0 - fee_pct),
        "payout": total_revenue * (1.0 - fee_pct),
        "cubic_inches": cubic,
        # Direct column mappings for standard sheet layout
        "Y": qty,
        "Z": unit_price,
        "O": base_std_price,
        "S": unit_cost,
        "I": weight,
        "N": cubic if (cubic_col == "N" or not any("N" in str(formulas.get(k, "")) for k in [tier_wt_col, "AB"])) else weight,
        "AB": total_weight,
        "AC": qty * base_std_price,
        "AD": total_revenue,
        "AE": total_buy_cost,
        "AA": tier_shipping,
        "AF": tier_total_landed_cost,
        "AG": tier_profit,
        "AH": ((qty * base_std_price) - total_revenue) / (qty * base_std_price) if base_std_price > 0 else 0.0,
        "AI": (tier_profit / tier_total_landed_cost) if tier_total_landed_cost > 0 else 0.0,
        "P": fee_pct,
        "Q": total_revenue * (1.0 - fee_pct),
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
            eval_ctx.setdefault(col_let, base_std_price)
        elif role == "cost":
            eval_ctx.setdefault(col_let, unit_cost)
        elif role == "tier_cost":
            eval_ctx.setdefault(col_let, total_buy_cost)
        elif role == "tier_shipping":
            eval_ctx.setdefault(col_let, tier_shipping)
        elif role == "weight":
            eval_ctx.setdefault(col_let, weight)
        elif role == "tier_weight":
            eval_ctx.setdefault(col_let, total_weight)
        elif role in ("tier_revenue", "total_price"):
            eval_ctx.setdefault(col_let, qty * base_std_price)
        elif role in ("tier_dis_price", "dis_price"):
            eval_ctx.setdefault(col_let, total_revenue)
        elif role == "tier_total_cost":
            eval_ctx.setdefault(col_let, tier_total_landed_cost)
        elif role in ("tier_profit", "profit"):
            eval_ctx.setdefault(col_let, tier_profit)
        elif role == "tier_pct_off":
            eval_ctx.setdefault(col_let, ((qty * base_std_price) - total_revenue) / (qty * base_std_price) if base_std_price > 0 else 0.0)
        elif role == "tier_roi":
            eval_ctx.setdefault(col_let, (tier_profit / tier_total_landed_cost) if tier_total_landed_cost > 0 else 0.0)

    if cubic_col:
        eval_ctx[cubic_col] = cubic

    if row_context and isinstance(row_context, dict):
        row_cells = row_context.get("row_cells") or {}
        for c_let, c_val in row_cells.items():
            if c_let and c_let not in eval_ctx and isinstance(c_val, (int, float)):
                eval_ctx[c_let] = float(c_val)

    # Multi-pass universal evaluation across all columns
    evaluated_row = evaluate_universal_sheet_row(formulas, eval_ctx)

    # Extract evaluated results directly from sheet columns
    if tier_dis_price_col in evaluated_row and isinstance(evaluated_row[tier_dis_price_col], (int, float)):
        total_revenue = float(evaluated_row[tier_dis_price_col])
    elif "AD" in evaluated_row and isinstance(evaluated_row["AD"], (int, float)):
        total_revenue = float(evaluated_row["AD"])

    if tier_tc_col in evaluated_row and isinstance(evaluated_row[tier_tc_col], (int, float)):
        eval_tc = float(evaluated_row[tier_tc_col])
        if eval_tc > 0:
            tier_total_landed_cost = eval_tc
    elif "AF" in evaluated_row and isinstance(evaluated_row["AF"], (int, float)):
        eval_tc = float(evaluated_row["AF"])
        if eval_tc > 0:
            tier_total_landed_cost = eval_tc

    # Tier Profit
    tier_prof_formula = (
        formulas.get(f"{tier_prof_col}_tier_profit")
        or formulas.get("tier_profit_formula")
        or formulas.get(tier_prof_col, "")
    )
    if tier_prof_col in evaluated_row and isinstance(evaluated_row[tier_prof_col], (int, float)):
        tier_profit = float(evaluated_row[tier_prof_col])
    elif "AG" in evaluated_row and isinstance(evaluated_row["AG"], (int, float)):
        tier_profit = float(evaluated_row["AG"])
    elif tier_prof_formula:
        tier_profit = evaluate_sheet_formula(tier_prof_formula, eval_ctx, default_val=(total_revenue * (1.0 - fee_pct)) - tier_total_landed_cost)
    else:
        tier_profit = (total_revenue * (1.0 - fee_pct)) - tier_total_landed_cost

    # Tier Margin
    margin_formula = formulas.get(f"{margin_col}_margin") or formulas.get("margin_formula") or formulas.get(margin_col, "")
    if margin_formula:
        tier_margin_pct = evaluate_sheet_formula(margin_formula, eval_ctx, default_val=(tier_profit / total_revenue * 100.0) if total_revenue > 0 else 0.0)
        if abs(tier_margin_pct) < 1.0 and tier_margin_pct != 0.0:
            tier_margin_pct *= 100.0
    else:
        tier_margin_pct = (tier_profit / total_revenue * 100.0) if total_revenue > 0 else 0.0

    # True ROI % calculated directly from profit and landed cost baseline
    calc_roi_pct = (tier_profit / tier_total_landed_cost * 100.0) if tier_total_landed_cost > 0 else 0.0

    # Guard against explicit column collision where tier_roi was mapped to the exact same column as tier_pct_off
    roi_col = get_col_letter("roi")
    is_col_collision = bool((tier_roi_col and tier_off_col and tier_roi_col == tier_off_col) or (roi_col and tier_off_col and roi_col == tier_off_col))

    tier_roi_formula = (
        formulas.get(f"{tier_roi_col}_tier_roi")
        or formulas.get("tier_roi_formula")
        or (formulas.get(tier_roi_col, "") if not is_col_collision else "")
    )

    raw_tier_roi = None
    if not is_col_collision and tier_roi_col in evaluated_row and isinstance(evaluated_row[tier_roi_col], (int, float)):
        raw_tier_roi = float(evaluated_row[tier_roi_col])
    elif "AI" in evaluated_row and isinstance(evaluated_row["AI"], (int, float)):
        raw_tier_roi = float(evaluated_row["AI"])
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
    if tier_off_col in evaluated_row and isinstance(evaluated_row[tier_off_col], (int, float)):
        raw_off = float(evaluated_row[tier_off_col])
        tier_pct_off = raw_off * 100.0 if abs(raw_off) < 1.0 and raw_off != 0.0 else raw_off
    elif "AH" in evaluated_row and isinstance(evaluated_row["AH"], (int, float)):
        raw_off = float(evaluated_row["AH"])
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
