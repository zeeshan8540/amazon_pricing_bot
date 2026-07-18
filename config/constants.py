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
START_WRITE_COL = 'BC'
END_WRITE_COL = 'BF'
START_WRITE_IDX = col_letter_to_index(START_WRITE_COL) # 55
END_WRITE_IDX = col_letter_to_index(END_WRITE_COL)     # 58

# Keep the per-row audit intentionally compact. All pricing, source metrics,
# inventory status, and discount-tier data continue to use their ranges above.
COL_MAP = {
    'bot_run_date': col_letter_to_index('BC'),
    'bot_run_time': col_letter_to_index('BD'),
    'decision_reason': col_letter_to_index('BE'),
    'updated_result': col_letter_to_index('BF'),
}

# Timeouts & Retries
PAGE_LOAD_TIMEOUT = 30
SCRAPE_TIMEOUT = 10
MAX_RETRIES = 3
RETRY_DELAY = 5
