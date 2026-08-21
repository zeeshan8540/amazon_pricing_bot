import re
from typing import List, Dict, Any
from config.constants import START_WRITE_IDX, END_WRITE_IDX, COL_MAP

# Mega SP Richard Column Definitions (1-indexed)
COL_ASIN = 3         # Col C
COL_LINK = 4         # Col D
COL_ITEM_NUMBER = 5  # Col E (source supplier item number)
COL_MULTIPLIER = 6   # Col F
COL_RESTRICTION = 7  # Col G (listing/inventory restriction notes)
COL_STOCK_STATUS = 9 # Col I
COL_TITLE = 10       # Col J
COL_WEIGHT = 13      # Col M (LB for one Amazon sellable unit)
COL_PRICE = 14       # Col N
COL_COST = 18        # Col R
COL_QTY = 24         # Col X (Temporary QTY input)
COL_DIS_UNIT_PRICE = 25  # Col Y (Temporary Price input)
COL_PROFIT = 32      # Col AF
COL_ROI = 34         # Col AH (ROI%)

# B2B Quantity Discount Tiers Columns
COL_TIER1_DESC = 35   # AI
COL_TIER1_QTY = 36    # AJ
COL_TIER1_PRICE = 37  # AK
COL_TIER1_ROI = 38    # AL

COL_TIER2_DESC = 39   # AM
COL_TIER2_QTY = 40    # AN
COL_TIER2_PRICE = 41  # AO
COL_TIER2_ROI = 42    # AP

COL_TIER3_DESC = 43   # AQ
COL_TIER3_QTY = 44    # AR
COL_TIER3_PRICE = 45  # AS
COL_TIER3_ROI = 46    # AT

COL_TIER4_DESC = 47   # AU
COL_TIER4_QTY = 48    # AV
COL_TIER4_PRICE = 49  # AW
COL_TIER4_ROI = 50    # AX

COL_TIER5_DESC = 51   # AY
COL_TIER5_QTY = 52    # AZ
COL_TIER5_PRICE = 53  # BA
COL_TIER5_ROI = 54    # BB

def parse_multiplier(val: str) -> int:
    """Parses quantity multiplier from Col F (e.g. 'x6' -> 6, 'X1' -> 1)."""
    if not val:
        return 1
    val = str(val).lower().strip()
    match = re.search(r'\d+', val)
    return int(match.group(0)) if match else 1

def parse_percent_to_float(val: str) -> float:
    """Converts a percentage string (e.g., '2.01%', '1.67%', '#DIV/0!') to a float fraction."""
    if val is None or val == "":
        return 0.0
    if isinstance(val, (int, float)):
        return float(val)
    val_str = str(val).strip().replace('%', '')
    if "#" in val_str or "div" in val_str.lower():
        return 0.0
    try:
        return float(val_str) / 100.0
    except ValueError:
        return 0.0

def parse_currency_to_float(val: str) -> float:
    """Converts currency string with symbols/commas to a float."""
    if not val:
        return 0.0
    try:
        cleaned = re.sub(r'[^\d.-]', '', str(val).replace(',', ''))
        return float(cleaned) if cleaned else 0.0
    except ValueError:
        return 0.0

def row_to_input_data(row_idx: int, row_values: List[Any]) -> Dict[str, Any]:
    """Parses a sheet row list into an input data dictionary."""
    def get_val(col_idx: int, default: Any = "") -> Any:
        arr_idx = col_idx - 1
        if arr_idx < len(row_values):
            return str(row_values[arr_idx]).strip()
        return default

    # Current Price
    price_val = get_val(COL_PRICE)
    price = parse_currency_to_float(price_val)

    # Cost
    cost_val = get_val(COL_COST)
    cost = parse_currency_to_float(cost_val)

    # Multiplier
    mult_val = get_val(COL_MULTIPLIER, "x1")
    multiplier = parse_multiplier(mult_val)

    return {
        "row_idx": row_idx,
        "asin": get_val(COL_ASIN),
        "link": get_val(COL_LINK),
        "item_number": get_val(COL_ITEM_NUMBER),
        "restriction_status": get_val(COL_RESTRICTION),
        "stock_status": get_val(COL_STOCK_STATUS),
        "original_stock_status": get_val(COL_STOCK_STATUS),
        "title": get_val(COL_TITLE),
        "weight_lbs": parse_currency_to_float(get_val(COL_WEIGHT)),
        "multiplier": multiplier,
        "current_price": price,
        "cost": cost,
    }

def output_data_to_row_updates(output_data: Dict[str, Any]) -> List[Any]:
    """
    Converts a structured output dictionary into a list of cell values
    exactly spanning the compact audit range BC:BF.
    """
    num_cols = END_WRITE_IDX - START_WRITE_IDX + 1
    row_values = [""] * num_cols

    for field, col_idx in COL_MAP.items():
        # Get offset from start write index (0-based)
        offset = col_idx - START_WRITE_IDX
        if 0 <= offset < num_cols:
            if field == "updated_result":
                explicit = str(output_data.get(field, "")).strip()
                if explicit:
                    row_values[offset] = explicit
                else:
                    update_status = str(
                        output_data.get("update_status", "")
                    ).strip().upper()
                    row_values[offset] = (
                        "Updated"
                        if update_status in {"SUCCESS", "QUEUED_FLAT_FILE"}
                        else "Not Updated"
                    )
            else:
                row_values[offset] = output_data.get(field, "")

    return row_values
