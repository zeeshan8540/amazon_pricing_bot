import logging
import os
import re
import time
from core.inventory.restrictions import restriction_status_from_values
import gspread
from gspread.exceptions import SpreadsheetNotFound, APIError
from gspread.http_client import HTTPClient
from config.settings import settings
from config.constants import BASE_PRICE_COL, BASE_ROI_COL
from core.sheets.column_map import row_to_input_data, parse_currency_to_float, parse_percent_to_float
from typing import List, Dict, Any

logger = logging.getLogger("bot.sheets_client")


class QuotaRetryHTTPClient(HTTPClient):
    """Retry temporary Google API failures without losing the active row."""

    MAX_RETRIES = 6

    @staticmethod
    def _retryable(error: APIError) -> bool:
        code = getattr(error, "code", None)
        if code in (408, 429) or (isinstance(code, int) and code >= 500):
            return True
        details = getattr(error, "error", {}) or {}
        errors = details.get("errors", []) if isinstance(details, dict) else []
        return code == 403 and any(
            item.get("domain") == "usageLimits"
            for item in errors
            if isinstance(item, dict)
        )

    def request(self, *args, **kwargs):
        retries = 0
        while True:
            try:
                return super().request(*args, **kwargs)
            except APIError as error:
                if not self._retryable(error) or retries >= self.MAX_RETRIES:
                    raise
                retries += 1
                delay = min(2 ** retries, 60)
                logger.warning(
                    "Google API request returned %s. Retrying in %s seconds "
                    "(attempt %s/%s)...",
                    getattr(error, "code", "unknown"),
                    delay,
                    retries,
                    self.MAX_RETRIES,
                )
                time.sleep(delay)


class SheetsClient:
    def __init__(self):
        self.credentials_path = settings.GOOGLE_APPLICATION_CREDENTIALS
        self.spreadsheet_id = settings.SPREADSHEET_ID
        self.sheet_name = settings.SHEET_NAME
        self.client = None
        self.sheet = None
        self.connect()

    def connect(self):
        """Authenticate and connect to Google Sheet."""
        if not os.path.exists(self.credentials_path):
            raise FileNotFoundError(
                f"Google Sheets credential file not found at: {os.path.abspath(self.credentials_path)}. "
                "Please place your Service Account credentials.json file in the root project folder."
            )
        try:
            logger.info("Connecting to Google Sheets API using service account...")
            self.client = gspread.service_account(
                filename=self.credentials_path,
                http_client=QuotaRetryHTTPClient,
            )
            spreadsheet = self.client.open_by_key(self.spreadsheet_id)
            self.sheet = spreadsheet.worksheet(self.sheet_name)
            logger.info(f"Connected to sheet: '{self.sheet_name}' in spreadsheet: {self.spreadsheet_id}")
        except SpreadsheetNotFound:
            logger.error(f"Spreadsheet ID {self.spreadsheet_id} not found or not accessible with this service account.")
            raise
        except APIError as e:
            logger.error(f"Google Sheets API Error during connection: {e}")
            raise
        except Exception as e:
            logger.error(f"Failed to connect to Google Sheets: {e}")
            raise

    def get_all_rows(self) -> List[List[Any]]:
        """Fetch all raw rows from the active sheet."""
        try:
            logger.info("Fetching raw sheet data...")
            return self.sheet.get_all_values()
        except Exception as e:
            logger.error(f"Failed to retrieve rows from spreadsheet: {e}")
            raise

    def get_worklist(
        self,
        limit: int = None,
        start_row: int = 4,
        skip_stock_statuses: bool = True,
    ) -> List[Dict[str, Any]]:
        """
        Retrieves inputs to be processed.
        Assumes data starts at start_row (usually 4 for this sheet).
        The limit defines the number of physical sheet rows selected before
        restriction and stock-status filtering. Skipped rows are not replaced
        by later products outside the selected range.
        Returns a list of structured row dictionaries.
        """
        raw_rows = self.get_all_rows()
        if len(raw_rows) < start_row:
            return []

        end_row = len(raw_rows)
        if limit is not None:
            if limit < 1:
                return []
            end_row = min(end_row, start_row + limit - 1)

        worklist = []
        for idx in range(start_row, end_row + 1):
            row_vals = raw_rows[idx - 1]
            input_data = row_to_input_data(idx, row_vals)
            if input_data.get("asin"):
                restriction = restriction_status_from_values(
                    input_data.get("restriction_status", ""),
                    input_data.get("stock_status", ""),
                )
                if restriction:
                    logger.info(
                        "Skipping row %s (%s): sheet restriction/status is %s.",
                        idx,
                        input_data["asin"],
                        restriction,
                    )
                    continue
                normalized_status = re.sub(
                    r"[\s_-]+", " ", input_data.get("stock_status", "").casefold()
                ).strip()
                if (
                    skip_stock_statuses
                    and normalized_status in {"out of stock", "low stock"}
                ):
                    logger.info(
                        "Skipping row %s (%s): Google Sheet column I status is %s.",
                        idx,
                        input_data["asin"],
                        input_data.get("stock_status"),
                    )
                    continue
                worklist.append(input_data)
        
        logger.info(
            "Retrieved %s valid rows from selected sheet range %s-%s",
            len(worklist), start_row, end_row,
        )
        return worklist

    def read_recalculated_row_metrics(self, row_idx: int) -> dict:
        """
        Reads recalculated fields from columns AF, AG, and AH (Profit, %age OFF, ROI%).
        """
        # Read range AF{row_idx}:AH{row_idx}
        range_name = f"AF{row_idx}:AH{row_idx}"
        vals = self.sheet.get(range_name)[0]
        # Make sure it has 3 values
        while len(vals) < 3:
            vals.append("")
            
        profit = parse_currency_to_float(vals[0])
        margin = parse_percent_to_float(vals[1])
        roi = parse_percent_to_float(vals[2])
        
        return {
            "profit": profit,
            "margin_pct": margin * 100.0,
            "roi_pct": roi * 100.0
        }

    def read_written_offer_tiers(self, row_idx: int) -> List[Dict[str, Any]]:
        """Read back the five visible description/qty/price/ROI blocks in AI:BB."""
        range_name = f"AI{row_idx}:BB{row_idx}"
        rows = self.sheet.get(range_name)
        values = list(rows[0]) if rows else []
        while len(values) < 20:
            values.append("")

        tiers = []
        for offset in range(0, 20, 4):
            desc, raw_qty, raw_price, raw_roi = values[offset:offset + 4]
            try:
                qty = int(float(str(raw_qty).strip()))
            except (TypeError, ValueError):
                continue
            price = parse_currency_to_float(raw_price)
            if qty < 1 or price <= 0:
                continue
            tiers.append({
                "desc": str(desc).strip(),
                "qty": qty,
                "price": price,
                "roi_pct": round(parse_percent_to_float(raw_roi) * 100.0, 4),
            })
        logger.info(
            "Read back %s populated offer tiers from %s", len(tiers), range_name
        )
        return tiers

    def read_pricing_inputs(self, row_idx: int) -> Dict[str, Any]:
        """Read back the active quantity and candidate price from X:Y."""
        rows = self.sheet.get(f"X{row_idx}:Y{row_idx}")
        values = list(rows[0]) if rows else []
        while len(values) < 2:
            values.append("")
        try:
            qty = int(float(str(values[0]).strip()))
        except (TypeError, ValueError):
            qty = 0
        return {"qty": qty, "price": parse_currency_to_float(values[1])}

    def read_base_roi(self, row_idx: int) -> float:
        """Read the product-level ROI percentage from column U."""
        rows = self.sheet.get(f"{BASE_ROI_COL}{row_idx}:{BASE_ROI_COL}{row_idx}")
        value = rows[0][0] if rows and rows[0] else ""
        if value is None or not str(value).strip() or "#" in str(value):
            raise ValueError(f"Column U{row_idx} did not return a valid ROI percentage")
        return round(parse_percent_to_float(value) * 100.0, 6)

    def read_base_price(self, row_idx: int) -> float:
        """Read the calculated product-level price from column N."""
        rows = self.sheet.get(f"{BASE_PRICE_COL}{row_idx}:{BASE_PRICE_COL}{row_idx}")
        value = rows[0][0] if rows and rows[0] else ""
        price = parse_currency_to_float(value)
        if price <= 0:
            raise ValueError(f"Column N{row_idx} did not return a valid base price")
        return round(price, 2)
