import os
import re
import logging
from typing import Dict, Any

logger = logging.getLogger("bot.constants")

def col_letter_to_index(letter: str) -> int:
    """Convert spreadsheet column letter (e.g., 'A', 'BU') to 1-based index."""
    if not letter or not isinstance(letter, str):
        return 0
    index = 0
    for char in letter.strip().upper():
        if 'A' <= char <= 'Z':
            index = index * 26 + (ord(char) - ord('A') + 1)
    return index

def index_to_col_letter(idx: int) -> str:
    """Convert 1-based column index (e.g., 1 -> 'A', 26 -> 'Z', 27 -> 'AA') to column letters."""
    if not isinstance(idx, int) or idx <= 0:
        return ""
    result = []
    curr = idx
    while curr > 0:
        curr, rem = divmod(curr - 1, 26)
        result.append(chr(65 + rem))
    return "".join(reversed(result))

# Active write column variables (dynamically updated from column mappings)
PRICING_INPUT_START_COL = 'X'
PRICING_INPUT_END_COL = 'Y'
STOCK_STATUS_COL = 'I'
SOURCE_WEIGHT_COL = 'M'
BASE_PRICE_COL = 'N'
SOURCE_COST_COL = 'R'
BASE_ROI_COL = 'U'
TIER_WRITE_START_COL = 'AI'
TIER_WRITE_END_COL = 'BB'
START_WRITE_COL = 'BC'
END_WRITE_COL = 'BF'
START_WRITE_IDX = 55
END_WRITE_IDX = 58

COL_MAP = {
    'bot_run_date': 55,
    'bot_run_time': 56,
    'decision_reason': 57,
    'updated_result': 58,
}

def update_constants_from_positions(pos: Dict[str, int]) -> None:
    """Synchronize module-level constants with active column positions."""
    global PRICING_INPUT_START_COL, PRICING_INPUT_END_COL, STOCK_STATUS_COL
    global SOURCE_WEIGHT_COL, BASE_PRICE_COL, SOURCE_COST_COL, BASE_ROI_COL
    global TIER_WRITE_START_COL, TIER_WRITE_END_COL, START_WRITE_COL, END_WRITE_COL
    global START_WRITE_IDX, END_WRITE_IDX, COL_MAP

    if not pos:
        return

    PRICING_INPUT_START_COL = index_to_col_letter(pos.get("temp_qty", 24)) or 'X'
    PRICING_INPUT_END_COL = index_to_col_letter(pos.get("temp_price", 25)) or 'Y'
    STOCK_STATUS_COL = index_to_col_letter(pos.get("stock_status", 9)) or 'I'
    SOURCE_WEIGHT_COL = index_to_col_letter(pos.get("weight", 13)) or 'M'
    BASE_PRICE_COL = index_to_col_letter(pos.get("price", 14)) or 'N'
    SOURCE_COST_COL = index_to_col_letter(pos.get("cost", 18)) or 'R'
    BASE_ROI_COL = index_to_col_letter(pos.get("base_roi", 21)) or 'U'

    TIER_WRITE_START_COL = index_to_col_letter(pos.get("tier1_desc", 35)) or 'AI'
    TIER_WRITE_END_COL = index_to_col_letter(pos.get("tier5_roi", 54)) or 'BB'

    audit_indices = [
        pos.get("bot_run_date", 55),
        pos.get("bot_run_time", 56),
        pos.get("decision_reason", 57),
        pos.get("updated_result", 58),
    ]
    min_audit = min(audit_indices)
    max_audit = max(audit_indices)
    START_WRITE_IDX = min_audit
    END_WRITE_IDX = max_audit
    START_WRITE_COL = index_to_col_letter(min_audit) or 'BC'
    END_WRITE_COL = index_to_col_letter(max_audit) or 'BF'

    COL_MAP = {
        'bot_run_date': pos.get("bot_run_date", 55),
        'bot_run_time': pos.get("bot_run_time", 56),
        'decision_reason': pos.get("decision_reason", 57),
        'updated_result': pos.get("updated_result", 58),
    }

# Timeouts & Retries
PAGE_LOAD_TIMEOUT = 30
SCRAPE_TIMEOUT = 10
MAX_RETRIES = 3
RETRY_DELAY = 5
