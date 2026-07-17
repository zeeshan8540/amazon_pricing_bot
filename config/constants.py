def col_letter_to_index(letter: str) -> int:
    """Convert spreadsheet column letter (e.g., 'A', 'BU') to 1-based index."""
    index = 0
    for char in letter.upper():
        index = index * 26 + (ord(char) - ord('A') + 1)
    return index

# The live sheet has three distinct bot-owned write areas. Keep these ranges
# centralized so every Sheets mutation can be validated before it is sent.
PRICING_INPUT_START_COL = 'X'
PRICING_INPUT_END_COL = 'Y'
STOCK_STATUS_COL = 'I'
SOURCE_WEIGHT_COL = 'M'
BASE_PRICE_COL = 'N'
SOURCE_COST_COL = 'R'
BASE_ROI_COL = 'U'
TIER_WRITE_START_COL = 'AI'
TIER_WRITE_END_COL = 'BB'
START_WRITE_COL = 'BH'
END_WRITE_COL = 'BX'
START_WRITE_IDX = col_letter_to_index(START_WRITE_COL) # 60
END_WRITE_IDX = col_letter_to_index(END_WRITE_COL)     # 76

# Map output fields to column offsets from START_WRITE_IDX (which is 0-offset)
COL_MAP = {
    'bot_last_run_ts': col_letter_to_index('BH'),
    'bot_run_id': col_letter_to_index('BI'),
    'scraped_price': col_letter_to_index('BJ'),
    'scraped_qty_tier_1..n': col_letter_to_index('BK'),
    'computed_cost_total': col_letter_to_index('BL'),
    'computed_margin_pct': col_letter_to_index('BM'),
    'computed_roi_pct': col_letter_to_index('BN'),
    'decision': col_letter_to_index('BO'),
    'decision_reason': col_letter_to_index('BP'),
    'seller_central_price_before': col_letter_to_index('BQ'),
    'seller_central_price_after': col_letter_to_index('BR'),
    'seller_central_qty_after': col_letter_to_index('BS'),
    'update_status': col_letter_to_index('BT'),
    'error_message': col_letter_to_index('BU'),
    'screenshot_link': col_letter_to_index('BV'),
    'dry_run_flag': col_letter_to_index('BW'),
    'notes': col_letter_to_index('BX')
}

# Timeouts & Retries
PAGE_LOAD_TIMEOUT = 30
SCRAPE_TIMEOUT = 10
MAX_RETRIES = 3
RETRY_DELAY = 5
