import os
import re
import json
import logging
from typing import List, Dict, Any
from config.constants import (
    col_letter_to_index,
    index_to_col_letter,
    update_constants_from_positions,
)

logger = logging.getLogger("bot.column_map")

# Canonical default column positions (1-indexed)
DEFAULT_COL_POSITIONS: Dict[str, int] = {
    "asin": 3,              # Col C
    "link": 4,              # Col D
    "item_number": 5,       # Col E (Source / SPR Item Code)
    "multiplier": 6,        # Col F
    "restriction": 7,       # Col G
    "stock_status": 9,      # Col I
    "title": 10,            # Col J
    "weight": 13,           # Col M
    "price": 14,            # Col N
    "cost": 18,             # Col R
    "landed_cost": 19,      # Col S
    "base_roi": 21,         # Col U
    "temp_qty": 24,         # Col X
    "temp_price": 25,       # Col Y
    "tier_shipping": 27,    # Col AA
    "tier_weight": 28,      # Col AB
    "tier_revenue": 29,     # Col AC
    "tier_dis_price": 30,   # Col AD
    "tier_cost": 31,        # Col AE
    "tier_total_cost": 32,  # Col AF
    "profit": 32,           # Col AF
    "margin": 33,           # Col AG
    "tier_profit": 33,      # Col AG
    "tier_pct_off": 34,     # Col AH (%age OFF)
    "roi": 35,              # Col AI (Tier ROI)
    "tier_roi": 35,         # Col AI (Tier ROI)
    "tier1_desc": 35,       # Col AI / AJ
    "tier1_qty": 36,        # Col AJ / AK
    "tier1_price": 37,      # Col AK / AL
    "tier1_roi": 38,        # Col AL / AM
    "tier2_desc": 39,       # Col AM / AN
    "tier2_qty": 40,        # Col AN / AO
    "tier2_price": 41,      # Col AO / AP
    "tier2_roi": 42,        # Col AP / AQ
    "tier3_desc": 43,       # Col AQ / AR
    "tier3_qty": 44,        # Col AR / AS
    "tier3_price": 45,      # Col AS / AT
    "tier3_roi": 46,        # Col AT / AU
    "tier4_desc": 47,       # Col AU / AV
    "tier4_qty": 48,        # Col AV / AW
    "tier4_price": 49,      # Col AW / AX
    "tier4_roi": 50,        # Col AX / AY
    "tier5_desc": 51,       # Col AY / AZ
    "tier5_qty": 52,        # Col AZ / BA
    "tier5_price": 53,      # Col BA / BB
    "tier5_roi": 54,        # Col BB / BC
    "bot_run_date": 55,     # Col BC
    "bot_run_time": 56,     # Col BD
    "decision_reason": 57,  # Col BE
    "updated_result": 58,   # Col BF
}

FIELD_ALIASES: Dict[str, List[str]] = {
    "asin": ["asin", "asins", "amazon asin", "product asin", "asin / product code", "item asin", "col asin", "asin / sku"],
    "link": ["amazon product url", "product url", "link", "url", "amazon link", "product link"],
    "item_number": ["source item number", "spr item number", "item number", "item #", "item code", "source sku", "supplier sku", "sku", "part number", "part #", "item", "source"],
    "multiplier": ["quantity multiplier", "multiplier", "pack multiplier", "pack size", "pack qty", "unit multiplier", "multiplier x", "pack", "qty mult", "mult", "bundle", "bundle qty", "bundle size", "pack count", "units", "pack units", "pk"],
    "restriction": ["restriction status", "restriction", "brand restriction", "listing restriction", "gated"],
    "stock_status": ["stock status", "inventory status", "stock", "availability", "source stock", "warehouse stock", "status"],
    "title": ["product title", "title", "item title", "name", "product name", "item name", "item description", "products name", "products  name"],
    "moq": ["moq", "minimum order quantity", "min order qty", "min qty"],
    "bsr": ["bsr", "best seller rank", "sales rank"],
    "weight": ["weight lb", "weight (lb)", "weight (lbs)", "weight lbs", "weight", "item weight", "shipping weight", "lb", "lbs"],
    "price": ["target base price", "base price", "target price", "current price", "price", "sc price", "standard price", "amazon price"],
    "amazon_fee": ["amazon fees", "amazon fee", "referral fee", "fba fee"],
    "shipping": ["shipping", "shipping cost", "ship cost", "freight"],
    "cost": ["source cost", "cost", "unit cost", "prime cost", "supplier cost", "buy cost", "item cost"],
    "landed_cost": ["landed cost", "total cost", "cost total"],
    "base_roi": ["base roi", "base roi%", "roi", "roi%", "roi %", "return on investment"],
    "profit": ["calculated profit", "profit", "net profit", "unit profit"],
    "margin": ["calculated margin", "margin", "margin %", "margin%", "profit margin", "profit%"],
    "disc": ["disc", "discount", "disc flag", "discount type"],
    "temp_qty": ["temporary quantity", "temporary qty", "temp qty", "qty input", "calculation qty", "qty", "quantity"],
    "temp_price": ["temporary candidate price", "temporary price", "temp price", "discount unit price", "dis unit price", "candidate price", "price input"],
    "tier_shipping": ["tier shipping", "shipping"],
    "tier_weight": ["tier weight", "tier lb", "tier lbs"],
    "tier_revenue": ["tier total price", "total price", "tier revenue"],
    "tier_dis_price": ["dis price", "discount price", "tier dis price"],
    "tier_cost": ["tier cost", "dis cost"],
    "tier_total_cost": ["tier total cost", "total cost"],
    "tier_profit": ["tier profit", "profit"],
    "tier_pct_off": ["%age off", "% age off", "percentage off", "percent off", "% off", "pct off"],
    "roi": ["calculated roi", "calculated roi%", "tier roi", "tier roi%", "roi %", "roi%"],
    "tier1_desc": ["tier 1 description", "tier 1 desc", "tier 1 details"],
    "tier1_qty": ["tier 1 quantity", "tier 1 qty"],
    "tier1_price": ["tier 1 price", "tier 1 discount price"],
    "tier1_roi": ["tier 1 roi", "tier 1 roi%"],
    "tier2_desc": ["tier 2 description", "tier 2 desc"],
    "tier2_qty": ["tier 2 quantity", "tier 2 qty"],
    "tier2_price": ["tier 2 price"],
    "tier2_roi": ["tier 2 roi", "tier 2 roi%"],
    "tier3_desc": ["tier 3 description", "tier 3 desc"],
    "tier3_qty": ["tier 3 quantity", "tier 3 qty"],
    "tier3_price": ["tier 3 price"],
    "tier3_roi": ["tier 3 roi", "tier 3 roi%"],
    "tier4_desc": ["tier 4 description", "tier 4 desc"],
    "tier4_qty": ["tier 4 quantity", "tier 4 qty"],
    "tier4_price": ["tier 4 price"],
    "tier4_roi": ["tier 4 roi", "tier 4 roi%"],
    "tier5_desc": ["tier 5 description", "tier 5 desc"],
    "tier5_qty": ["tier 5 quantity", "tier 5 qty"],
    "tier5_price": ["tier 5 price"],
    "tier5_roi": ["tier 5 roi", "tier 5 roi%"],
    "bot_run_date": ["run date", "bot run date", "last run date", "date"],
    "bot_run_time": ["run time", "bot run time", "last run time", "time"],
    "decision_reason": ["decision status", "decision reason", "reason", "pricing decision"],
    "updated_result": ["updated result", "result", "update status", "update result"],
}

ACTIVE_COL_POSITIONS: Dict[str, int] = dict(DEFAULT_COL_POSITIONS)

# Dynamic variables for backward compatibility and fast access
COL_ASIN = ACTIVE_COL_POSITIONS["asin"]
COL_LINK = ACTIVE_COL_POSITIONS["link"]
COL_ITEM_NUMBER = ACTIVE_COL_POSITIONS["item_number"]
COL_MULTIPLIER = ACTIVE_COL_POSITIONS["multiplier"]
COL_RESTRICTION = ACTIVE_COL_POSITIONS["restriction"]
COL_STOCK_STATUS = ACTIVE_COL_POSITIONS["stock_status"]
COL_TITLE = ACTIVE_COL_POSITIONS["title"]
COL_WEIGHT = ACTIVE_COL_POSITIONS["weight"]
COL_PRICE = ACTIVE_COL_POSITIONS["price"]
COL_COST = ACTIVE_COL_POSITIONS["cost"]
COL_QTY = ACTIVE_COL_POSITIONS["temp_qty"]
COL_DIS_UNIT_PRICE = ACTIVE_COL_POSITIONS["temp_price"]
COL_PROFIT = ACTIVE_COL_POSITIONS["profit"]
COL_ROI = ACTIVE_COL_POSITIONS["roi"]

COL_TIER1_DESC = ACTIVE_COL_POSITIONS["tier1_desc"]
COL_TIER1_QTY = ACTIVE_COL_POSITIONS["tier1_qty"]
COL_TIER1_PRICE = ACTIVE_COL_POSITIONS["tier1_price"]
COL_TIER1_ROI = ACTIVE_COL_POSITIONS["tier1_roi"]

COL_TIER2_DESC = ACTIVE_COL_POSITIONS["tier2_desc"]
COL_TIER2_QTY = ACTIVE_COL_POSITIONS["tier2_qty"]
COL_TIER2_PRICE = ACTIVE_COL_POSITIONS["tier2_price"]
COL_TIER2_ROI = ACTIVE_COL_POSITIONS["tier2_roi"]

COL_TIER3_DESC = ACTIVE_COL_POSITIONS["tier3_desc"]
COL_TIER3_QTY = ACTIVE_COL_POSITIONS["tier3_qty"]
COL_TIER3_PRICE = ACTIVE_COL_POSITIONS["tier3_price"]
COL_TIER3_ROI = ACTIVE_COL_POSITIONS["tier3_roi"]

COL_TIER4_DESC = ACTIVE_COL_POSITIONS["tier4_desc"]
COL_TIER4_QTY = ACTIVE_COL_POSITIONS["tier4_qty"]
COL_TIER4_PRICE = ACTIVE_COL_POSITIONS["tier4_price"]
COL_TIER4_ROI = ACTIVE_COL_POSITIONS["tier4_roi"]

COL_TIER5_DESC = ACTIVE_COL_POSITIONS["tier5_desc"]
COL_TIER5_QTY = ACTIVE_COL_POSITIONS["tier5_qty"]
COL_TIER5_PRICE = ACTIVE_COL_POSITIONS["tier5_price"]
COL_TIER5_ROI = ACTIVE_COL_POSITIONS["tier5_roi"]


def normalize_field_name(name: str) -> str:
    """Matches any user-defined or sheet header text to a canonical field key."""
    if not name:
        return ""
    cleaned = re.sub(r'[^a-z0-9]', '', str(name).lower())
    for canonical, aliases in FIELD_ALIASES.items():
        for alias in aliases:
            if cleaned == re.sub(r'[^a-z0-9]', '', alias.lower()):
                return canonical
    return ""


def get_col_idx(canonical_name: str) -> int:
    """Returns 1-based column index for the canonical field name, or 0 if unmapped."""
    return ACTIVE_COL_POSITIONS.get(canonical_name, DEFAULT_COL_POSITIONS.get(canonical_name, 0))


def get_col_letter(canonical_name: str) -> str:
    """Returns spreadsheet column letter (e.g. 'C', 'AI') for the field."""
    return index_to_col_letter(get_col_idx(canonical_name))


def sync_global_columns() -> None:
    """Synchronizes module-level constants with active column positions."""
    global COL_ASIN, COL_LINK, COL_ITEM_NUMBER, COL_MULTIPLIER, COL_RESTRICTION
    global COL_STOCK_STATUS, COL_TITLE, COL_WEIGHT, COL_PRICE, COL_COST
    global COL_QTY, COL_DIS_UNIT_PRICE, COL_PROFIT, COL_ROI
    global COL_TIER1_DESC, COL_TIER1_QTY, COL_TIER1_PRICE, COL_TIER1_ROI
    global COL_TIER2_DESC, COL_TIER2_QTY, COL_TIER2_PRICE, COL_TIER2_ROI
    global COL_TIER3_DESC, COL_TIER3_QTY, COL_TIER3_PRICE, COL_TIER3_ROI
    global COL_TIER4_DESC, COL_TIER4_QTY, COL_TIER4_PRICE, COL_TIER4_ROI
    global COL_TIER5_DESC, COL_TIER5_QTY, COL_TIER5_PRICE, COL_TIER5_ROI

    COL_ASIN = ACTIVE_COL_POSITIONS.get("asin", 3)
    COL_LINK = ACTIVE_COL_POSITIONS.get("link", 4)
    COL_ITEM_NUMBER = ACTIVE_COL_POSITIONS.get("item_number", 5)
    COL_MULTIPLIER = ACTIVE_COL_POSITIONS.get("multiplier", 6)
    COL_RESTRICTION = ACTIVE_COL_POSITIONS.get("restriction", 7)
    COL_STOCK_STATUS = ACTIVE_COL_POSITIONS.get("stock_status", 9)
    COL_TITLE = ACTIVE_COL_POSITIONS.get("title", 10)
    COL_WEIGHT = ACTIVE_COL_POSITIONS.get("weight", 13)
    COL_PRICE = ACTIVE_COL_POSITIONS.get("price", 14)
    COL_COST = ACTIVE_COL_POSITIONS.get("cost", 18)
    COL_QTY = ACTIVE_COL_POSITIONS.get("temp_qty", 24)
    COL_DIS_UNIT_PRICE = ACTIVE_COL_POSITIONS.get("temp_price", 25)
    COL_PROFIT = ACTIVE_COL_POSITIONS.get("profit", 32)
    COL_ROI = ACTIVE_COL_POSITIONS.get("roi", 34)

    COL_TIER1_DESC = ACTIVE_COL_POSITIONS.get("tier1_desc", 35)
    COL_TIER1_QTY = ACTIVE_COL_POSITIONS.get("tier1_qty", 36)
    COL_TIER1_PRICE = ACTIVE_COL_POSITIONS.get("tier1_price", 37)
    COL_TIER1_ROI = ACTIVE_COL_POSITIONS.get("tier1_roi", 38)

    COL_TIER2_DESC = ACTIVE_COL_POSITIONS.get("tier2_desc", 39)
    COL_TIER2_QTY = ACTIVE_COL_POSITIONS.get("tier2_qty", 40)
    COL_TIER2_PRICE = ACTIVE_COL_POSITIONS.get("tier2_price", 41)
    COL_TIER2_ROI = ACTIVE_COL_POSITIONS.get("tier2_roi", 42)

    COL_TIER3_DESC = ACTIVE_COL_POSITIONS.get("tier3_desc", 43)
    COL_TIER3_QTY = ACTIVE_COL_POSITIONS.get("tier3_qty", 44)
    COL_TIER3_PRICE = ACTIVE_COL_POSITIONS.get("tier3_price", 45)
    COL_TIER3_ROI = ACTIVE_COL_POSITIONS.get("tier3_roi", 46)

    COL_TIER4_DESC = ACTIVE_COL_POSITIONS.get("tier4_desc", 47)
    COL_TIER4_QTY = ACTIVE_COL_POSITIONS.get("tier4_qty", 48)
    COL_TIER4_PRICE = ACTIVE_COL_POSITIONS.get("tier4_price", 49)
    COL_TIER4_ROI = ACTIVE_COL_POSITIONS.get("tier4_roi", 50)

    COL_TIER5_DESC = ACTIVE_COL_POSITIONS.get("tier5_desc", 51)
    COL_TIER5_QTY = ACTIVE_COL_POSITIONS.get("tier5_qty", 52)
    COL_TIER5_PRICE = ACTIVE_COL_POSITIONS.get("tier5_price", 53)
    COL_TIER5_ROI = ACTIVE_COL_POSITIONS.get("tier5_roi", 54)

    update_constants_from_positions(ACTIVE_COL_POSITIONS)


# Detailed mapping state tracked across configuration and headers
MAPPED_COLUMNS_INFO: List[Dict[str, Any]] = []
DIRECT_COLUMN_FORMULAS: Dict[str, str] = {}
FORMULA_COLUMNS: Dict[str, str] = {}


def get_mapped_columns_count() -> int:
    """Returns the total number of uniquely mapped columns accessible to the bot."""
    return len(MAPPED_COLUMNS_INFO) or len(ACTIVE_COL_POSITIONS)


def get_column_mappings_list() -> List[Dict[str, Any]]:
    """Returns the structured list of all mapped columns."""
    return list(MAPPED_COLUMNS_INFO)


def get_direct_column_formulas() -> Dict[str, str]:
    """Returns any formulas directly provided by the user in column mapping fieldName or notes."""
    return dict(DIRECT_COLUMN_FORMULAS)


def get_formula_columns() -> Dict[str, str]:
    """Returns mapping of column letters that represent formulas to their description/field name."""
    return dict(FORMULA_COLUMNS)



USER_COLUMN_PERMISSIONS: Dict[str, str] = {}
EXPLICIT_USER_MAPPINGS: Dict[str, int] = {}


def set_column_permission(column_letter: str, permission: str) -> None:
    """Sets permission ('Read Only' or 'Read & Write') for a column letter."""
    if column_letter:
        col_clean = column_letter.strip().upper()
        USER_COLUMN_PERMISSIONS[col_clean] = permission
        if permission.strip().lower() == "read only":
            FORMULA_COLUMNS[col_clean] = "Read Only"
        elif col_clean in FORMULA_COLUMNS and "read only" in str(FORMULA_COLUMNS[col_clean]).lower():
            FORMULA_COLUMNS.pop(col_clean, None)


def is_column_read_only(col_or_field: Any) -> bool:
    """
    Determines whether a column is Read Only (cannot be written to).
    Accepts column letter (e.g. 'R'), column index (e.g. 18), or canonical field name (e.g. 'cost').
    """
    if not col_or_field:
        return False

    col_letter = ""
    canonical = ""

    if isinstance(col_or_field, int):
        col_letter = index_to_col_letter(col_or_field)
    elif isinstance(col_or_field, str):
        col_str = col_or_field.strip().upper()
        if re.fullmatch(r"[A-Z]{1,3}", col_str):
            col_letter = col_str
        else:
            canonical = normalize_field_name(col_or_field)
            if canonical:
                col_idx = get_col_idx(canonical)
                if col_idx > 0:
                    col_letter = index_to_col_letter(col_idx)

    # 1. Check USER_COLUMN_PERMISSIONS
    if col_letter and col_letter in USER_COLUMN_PERMISSIONS:
        if USER_COLUMN_PERMISSIONS[col_letter].strip().lower() == "read only":
            return True

    # 2. Check FORMULA_COLUMNS
    if col_letter and col_letter in FORMULA_COLUMNS:
        return True

    # 3. Check MAPPED_COLUMNS_INFO
    if col_letter:
        for info in MAPPED_COLUMNS_INFO:
            if info.get("column", "").upper() == col_letter:
                perm = str(info.get("permission") or "").strip().lower()
                if perm == "read only":
                    return True

    # 4. Check if field was configured as read-only by field name
    if canonical:
        for info in MAPPED_COLUMNS_INFO:
            if normalize_field_name(info.get("fieldName", "")) == canonical:
                perm = str(info.get("permission") or "").strip().lower()
                if perm == "read only":
                    return True

    return False

def load_column_mappings(mappings_input: Any = None) -> Dict[str, int]:
    """
    Loads dynamic column mappings in real time from:
    1. Direct dictionary/list argument
    2. Environment variable MAPPINGS_JSON
    3. column_mappings.json file in working directory
    Supports direct formulas written in Field Name / Custom Identifier or Notes.
    """
    global MAPPED_COLUMNS_INFO, DIRECT_COLUMN_FORMULAS, FORMULA_COLUMNS, EXPLICIT_USER_MAPPINGS
    MAPPED_COLUMNS_INFO.clear()
    DIRECT_COLUMN_FORMULAS.clear()
    FORMULA_COLUMNS.clear()
    EXPLICIT_USER_MAPPINGS.clear()

    raw_mappings = None

    if mappings_input:
        raw_mappings = mappings_input
    elif os.getenv("MAPPINGS_JSON"):
        try:
            raw_mappings = json.loads(os.getenv("MAPPINGS_JSON"))
        except Exception as err:
            logger.warning("Failed to parse MAPPINGS_JSON environment variable: %s", err)

    if not raw_mappings and os.path.exists("column_mappings.json"):
        try:
            with open("column_mappings.json", "r", encoding="utf-8") as f:
                raw_mappings = json.load(f)
        except Exception as err:
            logger.warning("Failed to read column_mappings.json: %s", err)

    if isinstance(raw_mappings, dict) and "mappings" in raw_mappings:
        raw_mappings = raw_mappings["mappings"]

    if isinstance(raw_mappings, list):
        for item in raw_mappings:
            if not isinstance(item, dict):
                continue
            col_val = item.get("column") or item.get("col") or item.get("col_letter") or ""
            field_name = item.get("fieldName") or item.get("field") or item.get("name") or ""
            permission = str(item.get("permission") or "").strip()
            notes = str(item.get("notes") or "").strip()
            col_letter = str(col_val).strip().upper()
            col_idx = col_letter_to_index(col_letter)
            if col_letter and permission:
                USER_COLUMN_PERMISSIONS[col_letter] = permission

            MAPPED_COLUMNS_INFO.append({
                "column": col_letter,
                "col_idx": col_idx,
                "fieldName": field_name,
                "permission": permission,
                "notes": notes,
            })

            # Check if user wrote a direct formula in Field Name or Notes
            candidate_formula = ""
            for text_val in [field_name, notes]:
                text_clean = str(text_val).strip()
                # Skip non-formulas and UI/notes text like "In-app custom mapping"
                if not text_clean or any(token in text_clean.lower() for token in ["in-app", "custom mapping"]):
                    continue
                if text_clean.startswith("="):
                    if not any(token in text_clean.lower() for token in ["in-app", "custom mapping"]):
                        candidate_formula = text_clean
                        break
                elif any(op in text_clean for op in ["*", "/", "+", "-"]) and re.search(r'\b[A-Za-z]+\d+\b', text_clean):
                    candidate_formula = f"={text_clean}"
                    break
            if candidate_formula and col_letter:
                DIRECT_COLUMN_FORMULAS[col_letter] = candidate_formula
                logger.info("Found direct formula from mapping for Column %s (%s): '%s'", col_letter, field_name, candidate_formula)

            # Check if this column is designated as a formula / read-only column
            is_formula_col = (
                permission.lower() == "read only"
                or "formula" in field_name.lower()
                or "formula" in notes.lower()
                or bool(candidate_formula)
            )
            if is_formula_col and col_letter:
                FORMULA_COLUMNS[col_letter] = field_name or notes or "Formula"

            canonical = normalize_field_name(field_name)
            if canonical and col_idx > 0:
                ACTIVE_COL_POSITIONS[canonical] = col_idx
                EXPLICIT_USER_MAPPINGS[canonical] = col_idx

    sync_global_columns()

    logger.info(
        "Real-time column mapping active (%d columns mapped): ASIN=Col %s (%s), Link=Col %s (%s), "
        "Cost=Col %s (%s), Price=Col %s (%s), Multiplier=Col %s (%s), "
        "Weight=Col %s (%s), Stock=Col %s (%s), Base ROI=Col %s (%s)",
        len(MAPPED_COLUMNS_INFO),
        COL_ASIN, index_to_col_letter(COL_ASIN),
        COL_LINK, index_to_col_letter(COL_LINK),
        COL_COST, index_to_col_letter(COL_COST),
        COL_PRICE, index_to_col_letter(COL_PRICE),
        COL_MULTIPLIER, index_to_col_letter(COL_MULTIPLIER),
        COL_WEIGHT, index_to_col_letter(COL_WEIGHT),
        COL_STOCK_STATUS, index_to_col_letter(COL_STOCK_STATUS),
        get_col_idx("base_roi"), index_to_col_letter(get_col_idx("base_roi")),
    )

    return dict(ACTIVE_COL_POSITIONS)


def load_column_mappings_from_headers(headers: List[str]) -> Dict[str, int]:
    """
    Dynamically maps any user's Google Sheet columns from their header row strings.
    Preserves user-defined custom column mappings and explicit permissions (Read Only).
    Recognizes Multiplier column across multiple header naming variations.
    """
    global MAPPED_COLUMNS_INFO, DIRECT_COLUMN_FORMULAS, FORMULA_COLUMNS, ACTIVE_COL_POSITIONS, USER_COLUMN_PERMISSIONS
    if not headers or not isinstance(headers, list):
        return dict(ACTIVE_COL_POSITIONS)

    # Save existing in-app user-defined permissions before discovery
    saved_user_permissions = dict(USER_COLUMN_PERMISSIONS)

    ACTIVE_COL_POSITIONS.clear()
    MAPPED_COLUMNS_INFO.clear()
    in_discount_tier_zone = False

    for col_idx, raw_header in enumerate(headers, 1):
        if not raw_header:
            continue
        header_str = str(raw_header).strip()
        cleaned_str = re.sub(r'[^a-z0-9]', '', header_str.lower())
        if not cleaned_str:
            continue

        # Check if we crossed into the discount tier section
        if cleaned_str in ("disc", "qty", "quantity", "disunitprice", "tempqty", "tempprice"):
            in_discount_tier_zone = True

        if not in_discount_tier_zone:
            # Base Qty 1 Section
            if cleaned_str in ("lb", "weight", "lbs", "weightlbs", "itemweight"):
                ACTIVE_COL_POSITIONS["weight"] = col_idx
            elif cleaned_str in ("multiplier", "packmultiplier", "quantitymultiplier", "packsize", "packqty", "unitmultiplier", "multiplierx", "pack", "qtymult", "mult", "bundle", "bundleqty", "bundlesize", "packcount", "units", "packunits", "pk"):
                ACTIVE_COL_POSITIONS["multiplier"] = col_idx
            elif cleaned_str in ("price", "baseprice", "targetprice", "scprice", "amazonprice"):
                ACTIVE_COL_POSITIONS["price"] = col_idx
            elif cleaned_str in ("amazonfees", "amazonfee", "referralfee", "fees", "fee", "netrevenue", "netpayout", "payout"):
                if "amazon_fee" not in ACTIVE_COL_POSITIONS:
                    ACTIVE_COL_POSITIONS["amazon_fee"] = col_idx
                else:
                    ACTIVE_COL_POSITIONS["net_revenue"] = col_idx
            elif cleaned_str in ("shipping", "shippingcost", "shipcost"):
                ACTIVE_COL_POSITIONS["shipping"] = col_idx
            elif cleaned_str in ("cost", "unitcost", "sourcecost", "buycost"):
                ACTIVE_COL_POSITIONS["cost"] = col_idx
            elif cleaned_str in ("totalcost", "landedcost", "costtotal"):
                ACTIVE_COL_POSITIONS["landed_cost"] = col_idx
            elif ("profit" in header_str.lower() and ("%" in header_str or "percent" in header_str)) or cleaned_str in ("margin", "profitmargin", "marginpct"):
                ACTIVE_COL_POSITIONS["margin"] = col_idx
            elif cleaned_str in ("profit", "netprofit", "unitprofit"):
                ACTIVE_COL_POSITIONS["profit"] = col_idx
            elif cleaned_str in ("roi", "baseroi", "returnoninvestment"):
                ACTIVE_COL_POSITIONS["base_roi"] = col_idx
            elif cleaned_str in ("asins", "asin"):
                ACTIVE_COL_POSITIONS["asin"] = col_idx
            elif cleaned_str in ("link", "url"):
                ACTIVE_COL_POSITIONS["link"] = col_idx
            elif cleaned_str in ("source", "item", "sku", "itemnumber"):
                ACTIVE_COL_POSITIONS["item_number"] = col_idx
            elif cleaned_str in ("status", "stock", "stockstatus"):
                ACTIVE_COL_POSITIONS["stock_status"] = col_idx
            elif cleaned_str in ("productsname", "name", "title", "productname"):
                ACTIVE_COL_POSITIONS["title"] = col_idx
            elif cleaned_str in ("moq", "minorderqty"):
                ACTIVE_COL_POSITIONS["moq"] = col_idx
            elif cleaned_str in ("bsr", "salesrank"):
                ACTIVE_COL_POSITIONS["bsr"] = col_idx
        else:
            # Quantity Discount Tier Section
            if cleaned_str in ("multiplier", "packmultiplier", "quantitymultiplier", "packsize", "packqty", "unitmultiplier", "multiplierx", "pack", "qtymult", "mult", "bundle", "bundleqty", "bundlesize", "packcount", "units", "packunits", "pk"):
                ACTIVE_COL_POSITIONS["multiplier"] = col_idx
            else:
                tier_match = re.search(r'tier\s*([1-5])\s*(desc|description|qty|quantity|price|roi)', header_str.lower())
                if tier_match:
                    tier_num = tier_match.group(1)
                    field_type = tier_match.group(2)
                    if "desc" in field_type:
                        role = f"tier{tier_num}_desc"
                    elif "qty" in field_type:
                        role = f"tier{tier_num}_qty"
                    elif "price" in field_type:
                        role = f"tier{tier_num}_price"
                    elif "roi" in field_type:
                        role = f"tier{tier_num}_roi"
                    ACTIVE_COL_POSITIONS[role] = col_idx
                elif cleaned_str in ("botrundate", "rundate", "lastrundate", "date"):
                    ACTIVE_COL_POSITIONS["bot_run_date"] = col_idx
                elif cleaned_str in ("botruntime", "runtime", "lastruntime", "time"):
                    ACTIVE_COL_POSITIONS["bot_run_time"] = col_idx
                elif cleaned_str in ("decisionreason", "decisionstatus", "pricingdecision", "reason"):
                    ACTIVE_COL_POSITIONS["decision_reason"] = col_idx
                elif cleaned_str in ("updatedresult", "updateresult", "result", "status", "updatestatus"):
                    ACTIVE_COL_POSITIONS["updated_result"] = col_idx
                elif cleaned_str in ("disc", "discount"):
                    ACTIVE_COL_POSITIONS["disc"] = col_idx
                elif cleaned_str in ("qty", "quantity", "tempqty"):
                    ACTIVE_COL_POSITIONS["temp_qty"] = col_idx
                elif cleaned_str in ("disunitprice", "tempprice", "discountunitprice"):
                    ACTIVE_COL_POSITIONS["temp_price"] = col_idx
                elif cleaned_str in ("shipping", "tiershipping"):
                    ACTIVE_COL_POSITIONS["tier_shipping"] = col_idx
                elif cleaned_str in ("lb", "lbs", "tierlb", "tierweight"):
                    ACTIVE_COL_POSITIONS["tier_weight"] = col_idx
                elif cleaned_str in ("totalprice", "tierrevenue"):
                    ACTIVE_COL_POSITIONS["tier_revenue"] = col_idx
                elif cleaned_str in ("disprice", "discountprice", "tierdisprice"):
                    ACTIVE_COL_POSITIONS["tier_dis_price"] = col_idx
                elif cleaned_str in ("cost", "tiercost", "discost"):
                    ACTIVE_COL_POSITIONS["tier_cost"] = col_idx
                elif cleaned_str in ("totalcost", "tiertotalcost"):
                    ACTIVE_COL_POSITIONS["tier_total_cost"] = col_idx
                elif cleaned_str in ("profit", "tierprofit"):
                    ACTIVE_COL_POSITIONS["tier_profit"] = col_idx
                elif cleaned_str in ("ageoff", "percentoff", "percentageoff", "pctoff", "off"):
                    ACTIVE_COL_POSITIONS["tier_pct_off"] = col_idx
                elif cleaned_str in ("roi", "roi%", "tierroi", "calculatedroi"):
                    ACTIVE_COL_POSITIONS["roi"] = col_idx
                    ACTIVE_COL_POSITIONS["tier_roi"] = col_idx

        # Track metadata for this header column
        col_letter = index_to_col_letter(col_idx)
        is_formula_col = "formula" in header_str.lower() or header_str.startswith("=") or any(w in header_str.lower() for w in ["roi", "profit", "margin", "total cost", "total price", "%age off", "dis price", "discount unit price"])
        
        # User in-app permission always takes highest priority
        if col_letter in saved_user_permissions:
            col_permission = saved_user_permissions[col_letter]
        else:
            col_permission = "Read Only" if is_formula_col else "Read & Write"

        MAPPED_COLUMNS_INFO.append({
            "column": col_letter,
            "col_idx": col_idx,
            "fieldName": header_str,
            "permission": col_permission,
            "notes": "",
        })
        USER_COLUMN_PERMISSIONS[col_letter] = col_permission
        if col_permission.strip().lower() == "read only":
            FORMULA_COLUMNS[col_letter] = header_str or "Read Only"
        if header_str.startswith("="):
            DIRECT_COLUMN_FORMULAS[col_letter] = header_str

    # Re-apply any explicit user in-app column mappings (e.g. from column_mappings.json)
    for field_key, user_idx in EXPLICIT_USER_MAPPINGS.items():
        if user_idx > 0:
            ACTIVE_COL_POSITIONS[field_key] = user_idx

    # Fall back to default positions only for fields that were neither detected in headers nor explicitly mapped
    for field_key, default_idx in DEFAULT_COL_POSITIONS.items():
        if field_key not in ACTIVE_COL_POSITIONS:
            ACTIVE_COL_POSITIONS[field_key] = default_idx

    sync_global_columns()
    logger.info("Discovered %d columns from sheet headers (%d recognized semantic fields)", len(headers), len(ACTIVE_COL_POSITIONS))
    return dict(ACTIVE_COL_POSITIONS)


# Automatically load mappings on module import
load_column_mappings()


def parse_multiplier(val: Any) -> int:
    """
    Parses quantity multiplier from sheet column (e.g. 'x6' -> 6, 'X1' -> 1, '2' -> 2).
    If nothing is written in that column, returns 1 (x1).
    Sanity checks against stray 5-digit numbers (e.g. BSR 60423).
    """
    if val is None:
        return 1
    val_str = str(val).strip().lower()
    if not val_str or val_str in ("", "-", "x", "x1", "1", "n/a", "none", "null", "#value!", "#n/a", "#ref!", "#div/0!"):
        return 1
    match = re.search(r'\b\d+\b', val_str) or re.search(r'\d+', val_str)
    if match:
        num = int(match.group(0))
        if 1 <= num <= 500:
            return num
        logger.warning(
            "Multiplier cell value %r produced unreasonable number %d (>500); defaulting to x1.",
            val, num,
        )
        return 1
    return 1


def parse_percent_to_float(val: Any) -> float:
    """Converts a percentage string (e.g., '2.01%', '1.67%', '#DIV/0!', '#VALUE!') to float fraction."""
    if val is None or val == "":
        return 0.0
    if isinstance(val, (int, float)):
        return float(val)
    val_str = str(val).strip().replace('%', '')
    if "#" in val_str or "div" in val_str.lower() or "value" in val_str.lower() or "ref" in val_str.lower() or "n/a" in val_str.lower() or "nan" in val_str.lower():
        return 0.0
    try:
        return float(val_str) / 100.0
    except ValueError:
        return 0.0


def parse_currency_to_float(val: Any) -> float:
    """Converts currency string with symbols/commas to a float."""
    if val is None or val == "":
        return 0.0
    if isinstance(val, (int, float)):
        return float(val)
    val_str = str(val).strip()
    if "#" in val_str or "div" in val_str.lower() or "value" in val_str.lower() or "ref" in val_str.lower() or "n/a" in val_str.lower() or "nan" in val_str.lower():
        return 0.0
    try:
        cleaned = re.sub(r'[^\d.-]', '', val_str.replace(',', ''))
        return float(cleaned) if cleaned else 0.0
    except ValueError:
        return 0.0


def row_to_input_data(row_idx: int, row_values: List[Any]) -> Dict[str, Any]:
    """Parses a sheet row list into an input data dictionary using active mapped columns."""
    def get_val(col_idx: int, default: Any = "") -> Any:
        arr_idx = col_idx - 1
        if 0 <= arr_idx < len(row_values):
            return str(row_values[arr_idx]).strip()
        return default

    # Current Price
    price_val = get_val(get_col_idx("price"))
    price = parse_currency_to_float(price_val)

    # Cost
    cost_val = get_val(get_col_idx("cost"))
    cost = parse_currency_to_float(cost_val)

    # Multiplier
    mult_val = get_val(get_col_idx("multiplier"), "x1")
    multiplier = parse_multiplier(mult_val)

    return {
        "row_idx": row_idx,
        "asin": get_val(get_col_idx("asin")),
        "link": get_val(get_col_idx("link")),
        "item_number": get_val(get_col_idx("item_number")),
        "restriction_status": get_val(get_col_idx("restriction")),
        "stock_status": get_val(get_col_idx("stock_status")),
        "original_stock_status": get_val(get_col_idx("stock_status")),
        "title": get_val(get_col_idx("title")),
        "weight_lbs": parse_currency_to_float(get_val(get_col_idx("weight"))),
        "multiplier": multiplier,
        "current_price": price,
        "cost": cost,
        "source_cost": cost,
        "moq": get_val(get_col_idx("moq")),
        "bsr": get_val(get_col_idx("bsr")),
    }


def output_data_to_row_updates(output_data: Dict[str, Any]) -> List[Any]:
    """
    Converts a structured output dictionary into a list of cell values
    exactly spanning the active audit range.
    """
    from config.constants import START_WRITE_IDX, END_WRITE_IDX, COL_MAP

    num_cols = max(1, END_WRITE_IDX - START_WRITE_IDX + 1)
    row_values = [""] * num_cols

    for field, col_idx in COL_MAP.items():
        offset = col_idx - START_WRITE_IDX
        if 0 <= offset < num_cols:
            if field == "updated_result":
                explicit = str(output_data.get(field, "")).strip()
                if explicit in {"Updated", "Not Updated"}:
                    row_values[offset] = explicit
                else:
                    update_status = str(output_data.get("update_status", "")).strip().upper()
                    decision = str(output_data.get("decision", "")).strip().upper()
                    error_msg = str(output_data.get("error_message", "")).strip()
                    is_error = (
                        update_status in {"FAILED", "ERROR", "SCRAPE_FAILED", "NOT_LISTED"}
                        or decision in {"NOT_LISTED"}
                        or (bool(error_msg) and update_status not in {"SUCCESS", "NO_CHANGE", "DRY_RUN_SKIPPED", "QUEUED_FLAT_FILE", "UPDATED"})
                    )
                    row_values[offset] = "Not Updated" if is_error else "Updated"
            else:
                row_values[offset] = output_data.get(field, "")

    return row_values
