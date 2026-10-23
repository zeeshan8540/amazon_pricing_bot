import logging
import os
import re
import time
from core.inventory.restrictions import restriction_status_from_values
import gspread
from gspread.exceptions import SpreadsheetNotFound, APIError
from gspread.http_client import HTTPClient
from config.settings import settings
from config.constants import BASE_PRICE_COL, BASE_ROI_COL, index_to_col_letter
from core.sheets.column_map import (
    row_to_input_data,
    parse_currency_to_float,
    parse_percent_to_float,
    get_col_idx,
    get_col_letter,
    load_column_mappings_from_headers,
    get_mapped_columns_count,
    get_direct_column_formulas,
)
from typing import List, Dict, Any, Optional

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
            self.fetch_sheet_headers()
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


    def relocate_row(
        self,
        expected_asin: str,
        preferred_row: int,
        expected_title: str = "",
        window: int = 300,
    ) -> Optional[int]:
        """
        Dynamically finds the current row index of expected_asin in Google Sheets.
        Handles cases where rows were deleted or inserted above preferred_row.
        Uses expected_title to disambiguate if multiple rows share the same ASIN.
        Returns the resolved 1-based row index, or None if the product was deleted from the sheet.
        """
        asin_clean = str(expected_asin or "").strip().upper()
        if not asin_clean or preferred_row <= 0:
            return preferred_row

        if not hasattr(self.sheet, "get"):
            return preferred_row

        asin_col_idx = get_col_idx("asin")
        if asin_col_idx <= 0:
            return preferred_row
        asin_col_letter = get_col_letter("asin") or index_to_col_letter(asin_col_idx)

        # 1. Search a window of ±window rows around preferred_row (single fast API call)
        first_row = max(1, preferred_row - window)
        last_row = preferred_row + window
        range_name = f"{asin_col_letter}{first_row}:{asin_col_letter}{last_row}"

        matches = []
        try:
            window_vals = self.sheet.get(range_name) or []
            for offset, cell_row in enumerate(window_vals):
                val = str(cell_row[0] if cell_row else "").strip().upper()
                if val == asin_clean:
                    matches.append(first_row + offset)
        except Exception as win_err:
            logger.debug("Window ASIN search failed for range %s: %s", range_name, win_err)

        # 2. If no match in the window, search the entire ASIN column
        if not matches and hasattr(self.sheet, "col_values"):
            try:
                full_col = self.sheet.col_values(asin_col_idx) or []
                for idx, cell_val in enumerate(full_col, 1):
                    val = str(cell_val or "").strip().upper()
                    if val == asin_clean:
                        matches.append(idx)
            except Exception as col_err:
                logger.debug("Full column ASIN search failed: %s", col_err)

        # 3. If product is completely missing from the sheet (deleted by user)
        if not matches:
            return None

        # 4. If exactly one match found, return it
        if len(matches) == 1:
            return matches[0]

        # 5. Multiple matches (duplicate ASIN in sheet): Disambiguate using Title if available
        if expected_title:
            title_col_idx = get_col_idx("title")
            if title_col_idx > 0:
                title_col_letter = get_col_letter("title") or index_to_col_letter(title_col_idx)
                norm_expected_title = re.sub(r'[^a-z0-9]', '', expected_title.lower())
                best_match = None
                for candidate_row in matches:
                    try:
                        title_val = self.sheet.get(f"{title_col_letter}{candidate_row}")
                        if title_val and title_val[0]:
                            cand_title_str = re.sub(r'[^a-z0-9]', '', str(title_val[0][0]).lower())
                            if norm_expected_title and (norm_expected_title in cand_title_str or cand_title_str in norm_expected_title):
                                best_match = candidate_row
                                break
                    except Exception:
                        pass
                if best_match:
                    return best_match

        # Fallback for duplicates: pick nearest row to preferred_row
        return min(matches, key=lambda r: abs(r - preferred_row))

    def get_live_row_data(self, row: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        """
        Fetches live row data from Google Sheets right before processing.
        1. Verifies that the row still contains the expected ASIN.
        2. If rows shifted (due to deletion or insertion), dynamically relocates to the current row.
        3. If the product was deleted from Google Sheets, returns None.
        4. Parses all live values (Cost, Multiplier, LB, Stock Status, Restriction, Price, Title, MOQ, BSR)
           using the active dynamic column mapping.
        """
        expected_asin = str(row.get("asin") or "").strip().upper()
        expected_title = str(row.get("title") or "").strip()
        preferred_row = int(row.get("row_idx", 0))

        if preferred_row <= 0 or not expected_asin or not hasattr(self.sheet, "row_values"):
            return dict(row)

        try:
            asin_col_idx = get_col_idx("asin")
            # 1. Fetch live row values at preferred_row (1 single API call)
            live_vals = self.sheet.row_values(preferred_row)
            current_asin = ""
            if 0 < asin_col_idx <= len(live_vals):
                current_asin = str(live_vals[asin_col_idx - 1] or "").strip().upper()

            target_row = preferred_row
            # 2. Check if ASIN matches preferred_row
            if current_asin != expected_asin:
                logger.info(
                    "Row %d ASIN check: expected '%s', found '%s'. Relocating row in sheet...",
                    preferred_row, expected_asin, current_asin or "(blank)",
                )
                relocated = self.relocate_row(
                    expected_asin=expected_asin,
                    preferred_row=preferred_row,
                    expected_title=expected_title,
                )
                if relocated is None:
                    logger.warning(
                        "Product ASIN %s (originally Row %d) was DELETED from Google Sheets.",
                        expected_asin, preferred_row,
                    )
                    return None
                target_row = relocated
                live_vals = self.sheet.row_values(target_row)
                logger.info(
                    "Relocated ASIN %s from Row %d -> Row %d in Google Sheets.",
                    expected_asin, preferred_row, target_row,
                )

            # 3. Parse all live fields from the verified sheet row
            live_input_data = row_to_input_data(target_row, live_vals)

            # 4. Merge live fields while preserving any run metadata
            updated_row = dict(row)
            updated_row.update(live_input_data)
            updated_row["row_idx"] = target_row
            return updated_row

        except Exception as e:
            logger.warning(
                "Could not refresh live row for row %d (ASIN %s): %s. Proceeding with in-memory data.",
                preferred_row, expected_asin, e,
            )
            return dict(row)

    def verify_or_relocate_row(
        self,
        expected_asin: str,
        preferred_row: int,
        expected_title: str = "",
    ) -> Optional[int]:
        """
        Quick pre-write verification to confirm expected_asin is still at preferred_row.
        If rows shifted during scraping, returns the relocated row index.
        If the row was deleted from the sheet, returns None.
        """
        asin_clean = str(expected_asin or "").strip().upper()
        if not asin_clean or preferred_row <= 0 or not hasattr(self.sheet, "get"):
            return preferred_row

        try:
            asin_col_idx = get_col_idx("asin")
            if asin_col_idx <= 0:
                return preferred_row
            asin_col_letter = get_col_letter("asin") or index_to_col_letter(asin_col_idx)
            cell_vals = self.sheet.get(f"{asin_col_letter}{preferred_row}")
            current_asin = str(cell_vals[0][0] if cell_vals and cell_vals[0] else "").strip().upper()

            if current_asin == asin_clean:
                return preferred_row

            # Row shifted during scrape! Relocate
            logger.info(
                "Pre-write verification: Row %d now contains '%s', expected '%s'. Relocating write target...",
                preferred_row, current_asin or "(blank)", asin_clean,
            )
            return self.relocate_row(
                expected_asin=asin_clean,
                preferred_row=preferred_row,
                expected_title=expected_title,
            )
        except Exception as e:
            logger.warning("Pre-write row verification failed: %s. Using row %d.", e, preferred_row)
            return preferred_row

    def read_recalculated_row_metrics(self, row_idx: int) -> dict:
        """
        Reads recalculated fields from columns AF, AG, and AH (Profit, Margin, ROI%) dynamically.
        """
        profit_col = get_col_letter("profit") or "AF"
        roi_col = get_col_letter("roi") or "AH"
        range_name = f"{profit_col}{row_idx}:{roi_col}{row_idx}"
        vals = self.sheet.get(range_name)[0]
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
        """Read back the five visible description/qty/price/ROI blocks in the active tier range."""
        start_col = get_col_letter("tier1_desc") or "AI"
        end_col = get_col_letter("tier5_roi") or "BB"
        range_name = f"{start_col}{row_idx}:{end_col}{row_idx}"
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
        """Read back the active quantity and candidate price from temporary calculation columns."""
        start_col = get_col_letter("temp_qty") or "X"
        end_col = get_col_letter("temp_price") or "Y"
        rows = self.sheet.get(f"{start_col}{row_idx}:{end_col}{row_idx}")
        values = list(rows[0]) if rows else []
        while len(values) < 2:
            values.append("")
        try:
            qty = int(float(str(values[0]).strip()))
        except (TypeError, ValueError):
            qty = 0
        return {"qty": qty, "price": parse_currency_to_float(values[1])}

    def read_base_roi(self, row_idx: int) -> float:
        """Read the product-level ROI percentage from active base ROI column."""
        roi_col = get_col_letter("base_roi") or "U"
        rows = self.sheet.get(f"{roi_col}{row_idx}:{roi_col}{row_idx}")
        value = rows[0][0] if rows and rows[0] else ""
        if value is None or not str(value).strip() or "#" in str(value):
            raise ValueError(f"Column {roi_col}{row_idx} did not return a valid ROI percentage")
        return round(parse_percent_to_float(value) * 100.0, 6)

    def read_base_price(self, row_idx: int) -> float:
        """Read the calculated product-level price from active price column."""
        price_col = get_col_letter("price") or "N"
        rows = self.sheet.get(f"{price_col}{row_idx}:{price_col}{row_idx}")
        value = rows[0][0] if rows and rows[0] else ""
        price = parse_currency_to_float(value)
        if price <= 0:
            raise ValueError(f"Column {price_col}{row_idx} did not return a valid base price")
        return round(price, 2)

    def fetch_secondary_price_map(self, spreadsheet_id: str = None, tab_name: str = None) -> Dict[str, float]:
        """
        Fetch SPR item prices from a secondary spreadsheet in one fast API call.
        Returns a dict mapping normalized SPR Item Code -> float unit price.
        Handles both header-based columns and standard Column A (Code) / Column B (Price) layouts.
        """
        target_id = spreadsheet_id or self.spreadsheet_id
        target_tab = tab_name or "Sheet1"
        try:
            target_id = str(target_id or "").strip()
            if not target_id:
                raise ValueError("No secondary spreadsheet ID provided")
            if "/d/" in target_id:
                target_id = target_id.split("/d/")[1].split("/")[0]

            logger.info(f"Opening secondary price spreadsheet: {target_id} (tab: {target_tab})")
            ss = self.client.open_by_key(target_id)
            try:
                worksheet = ss.worksheet(target_tab)
            except Exception:
                worksheet = ss.get_worksheet(0)

            all_data = worksheet.get_all_values()
            if not all_data:
                logger.warning("Secondary price sheet is empty.")
                return {}

            item_col_idx = 0
            price_col_idx = 1
            start_row_idx = 0

            # Inspect first 4 rows for headers
            for r_idx in range(min(4, len(all_data))):
                row_cells = [str(c).strip().lower() for c in all_data[r_idx]]
                code_matches = [i for i, c in enumerate(row_cells) if any(k in c for k in ["item number", "item #", "item code", "item", "code", "spr", "sku", "part"])]
                new_price_matches = [i for i, c in enumerate(row_cells) if "new" in c and any(p in c for p in ["price", "cost", "unit", "rate"])]
                generic_price_matches = [i for i, c in enumerate(row_cells) if any(p in c for p in ["price", "cost", "unit", "rate"]) and "current" not in c]

                if code_matches and (new_price_matches or generic_price_matches):
                    item_col_idx = code_matches[0]
                    price_col_idx = new_price_matches[0] if new_price_matches else generic_price_matches[-1]
                    start_row_idx = r_idx + 1
                    logger.info(f"Detected secondary sheet headers on row {r_idx+1}: Item Col={item_col_idx+1} ({row_cells[item_col_idx]}), Price Col={price_col_idx+1} ({row_cells[price_col_idx]})")
                    break

            price_map = {}
            for row in all_data[start_row_idx:]:
                if len(row) <= max(item_col_idx, price_col_idx):
                    continue
                raw_code = str(row[item_col_idx]).strip()
                raw_price = str(row[price_col_idx]).replace("$", "").replace(",", "").strip()
                if not raw_code:
                    continue
                try:
                    price_val = float(raw_price)
                    if price_val > 0:
                        clean_code = raw_code.upper()
                        price_map[clean_code] = price_val
                        strip_code = "".join(c for c in clean_code if c.isalnum() or c in "-_")
                        if strip_code:
                            price_map[strip_code] = price_val
                except (ValueError, TypeError):
                    continue

            logger.info(f"Loaded {len(price_map)} SPR item prices from secondary sheet.")
            return price_map
        except Exception as exc:
            logger.error(f"Failed to fetch secondary price map from spreadsheet {target_id}: {exc}")
            raise

    def fetch_sheet_headers(self) -> List[str]:
        """
        Discovers the column header row from Google Sheets and automatically updates
        the active column mapping in real time. Inspects rows 1 through 3.
        """
        try:
            for r in [1, 2, 3]:
                try:
                    row_vals = self.sheet.row_values(r)
                    if not row_vals:
                        continue
                    row_str = " ".join(str(c).lower() for c in row_vals)
                    if any(k in row_str for k in ["asin", "asins", "price", "cost", "link", "sku", "status"]):
                        logger.info("Found sheet headers on row %d: %d columns detected", r, len(row_vals))
                        load_column_mappings_from_headers(row_vals)
                        logger.info(
                            "Updated column mappings from sheet row %d: %d columns mapped",
                            r,
                            get_mapped_columns_count(),
                        )
                        return row_vals
                except Exception as r_err:
                    logger.debug("Header check for row %d skipped: %s", r, r_err)
        except Exception as e:
            logger.warning("Could not fetch sheet headers: %s", e)
        return []

    def fetch_sheet_formulas(self, sample_row: int = 4) -> Dict[str, str]:
        """
        Reads raw formula strings directly from Google Sheet row(s) using value_render_option="FORMULA".
        Universally discovers ANY formulas across ANY columns depending on the user's sheet.
        Persists and verifies formulas using the FormulaStore database on startup.
        If the API is not working perfectly or cells contain static values, uses stored formulas
        or LLM fallback to resolve and complete the formulas to remember in memory for all remaining products.
        """
        formulas: Dict[str, str] = {}

        # 1. First ensure column mappings are refreshed from sheet headers
        self.fetch_sheet_headers()

        # Resolve column letters dynamically from the user's active column mapping (zero hardcoding)
        base_price_col = index_to_col_letter(get_col_idx("price"))
        base_cost_col = index_to_col_letter(get_col_idx("cost"))
        base_ship_col = index_to_col_letter(get_col_idx("shipping"))
        base_landed_col = index_to_col_letter(get_col_idx("landed_cost") or (get_col_idx("cost") + 1))
        base_profit_col = index_to_col_letter(get_col_idx("base_profit") or get_col_idx("profit"))
        base_roi_col = index_to_col_letter(get_col_idx("base_roi") or get_col_idx("roi"))
        base_margin_col = index_to_col_letter(get_col_idx("margin"))

        # Quantity Discount Tier columns (dynamically resolved)
        tier_qty_col = index_to_col_letter(get_col_idx("temp_qty"))
        tier_unit_price_col = index_to_col_letter(get_col_idx("temp_price"))
        tier_ship_col = index_to_col_letter(get_col_idx("tier_shipping"))
        tier_rev_col = index_to_col_letter(get_col_idx("tier_revenue"))
        tier_dis_price_col = index_to_col_letter(get_col_idx("tier_dis_price"))
        tier_cost_col = index_to_col_letter(get_col_idx("tier_cost"))
        tier_total_cost_col = index_to_col_letter(get_col_idx("tier_total_cost"))
        tier_profit_col = index_to_col_letter(get_col_idx("tier_profit"))
        tier_pct_off_col = index_to_col_letter(get_col_idx("tier_pct_off"))
        tier_roi_col = index_to_col_letter(get_col_idx("tier_roi") or get_col_idx("roi") or get_col_idx("base_roi"))

        target_roi_pct = getattr(settings, "TARGET_ROI", 2.0)
        referral_fee_pct = getattr(settings, "AMAZON_REFERRAL_FEE_PCT", 15.0)
        fee_decimal = referral_fee_pct / 100.0
        roi_decimal = target_roi_pct / 100.0

        try:
            candidate_rows = []
            for r in [sample_row, sample_row + 1, sample_row + 2, sample_row + 3, 2, 4, 5]:
                if r >= 1 and r not in candidate_rows:
                    candidate_rows.append(r)

            logger.info(
                "Fetching active formulas directly from Google Sheet starting from commanded row %s (value_render_option='FORMULA')...",
                sample_row,
            )

            for r in candidate_rows:
                try:
                    raw_formulas = self.sheet.row_values(r, value_render_option="FORMULA")
                    if not raw_formulas:
                        continue

                    # Scan ALL columns dynamically for any formula (any cell starting with '=')
                    for col_idx, raw_val in enumerate(raw_formulas, 1):
                        val_str = str(raw_val).strip()
                        if val_str.startswith("="):
                            col_char = index_to_col_letter(col_idx)
                            if col_char and col_char not in formulas:
                                formulas[col_char] = val_str
                                # Tag semantic roles dynamically for the mapped columns
                                if col_char == base_price_col:
                                    formulas[f"{base_price_col}_base_price"] = val_str
                                    formulas["base_price_formula"] = val_str
                                elif col_char == base_roi_col:
                                    formulas[f"{base_roi_col}_base_roi"] = val_str
                                    formulas["base_roi_formula"] = val_str
                                elif col_char == base_landed_col:
                                    formulas[f"{base_landed_col}_landed_cost"] = val_str
                                    formulas["landed_cost_formula"] = val_str
                                elif col_char == tier_pct_off_col:
                                    formulas[f"{col_char}_tier_pct_off"] = val_str
                                    formulas["tier_pct_off_formula"] = val_str
                                elif col_char == tier_roi_col:
                                    formulas[f"{col_char}_tier_roi"] = val_str
                                    formulas["tier_roi_formula"] = val_str
                                elif col_char == base_profit_col:
                                    formulas[f"{base_profit_col}_profit"] = val_str
                                    formulas["profit_formula"] = val_str
                                    formulas["base_profit_formula"] = val_str
                                elif col_char == base_margin_col:
                                    formulas[f"{base_margin_col}_margin"] = val_str
                                    formulas["margin_formula"] = val_str
                                elif col_char == tier_profit_col:
                                    formulas[f"{tier_profit_col}_tier_profit"] = val_str
                                    formulas["tier_profit_formula"] = val_str

                    # If we found at least base_roi and tier_roi, break
                    if (base_roi_col in formulas or "base_roi_formula" in formulas) and (tier_roi_col in formulas or "tier_roi_formula" in formulas):
                        break
                except Exception as row_err:
                    logger.debug("Candidate row %s formula check skipped: %s", r, row_err)
        except Exception as exc:
            logger.warning("Could not read formula strings directly via API: %s", exc)

        # Inject any direct formulas defined by the user in column mapping configuration
        direct_map_formulas = get_direct_column_formulas()
        for d_col, d_formula in direct_map_formulas.items():
            if d_formula and "in-app" not in d_formula.lower() and "custom mapping" not in d_formula.lower():
                formulas[d_col] = d_formula
                if d_col == base_price_col:
                    formulas[f"{base_price_col}_base_price"] = d_formula
                    formulas["base_price_formula"] = d_formula
                elif d_col == base_roi_col:
                    formulas[f"{base_roi_col}_base_roi"] = d_formula
                    formulas["base_roi_formula"] = d_formula
                elif d_col == tier_roi_col:
                    formulas[f"{tier_roi_col}_tier_roi"] = d_formula
                    formulas["tier_roi_formula"] = d_formula
                elif d_col == tier_profit_col:
                    formulas[f"{tier_profit_col}_tier_profit"] = d_formula
                elif d_col == tier_total_cost_col:
                    formulas[f"{tier_total_cost_col}_tier_total_cost"] = d_formula
                elif d_col == tier_pct_off_col:
                    formulas[f"{tier_pct_off_col}_tier_pct_off"] = d_formula

        # Verify against persistent formula database and restore if API was blank
        from core.pricing.roi_calculator import formula_store, update_sheet_formulas
        formulas = formula_store.verify_and_update_formulas(
            self.spreadsheet_id,
            self.sheet_name,
            formulas,
            sample_row=sample_row,
        )

        # If essential formulas are still missing after DB check: invoke LLM fallback
        essential_missing = not formulas.get(f"{base_roi_col}_base_roi") and not formulas.get("base_roi_formula")
        if essential_missing or not formulas:
            logger.info("API formula read returned incomplete formulas. Invoking LLM to get and store formulas in bot...")
            try:
                from core.ai.hf_helper import HuggingFaceAIHelper
                hf = HuggingFaceAIHelper()
                llm_repaired = hf.resolve_or_repair_formulas(
                    formulas,
                    sample_row=sample_row,
                    target_roi_pct=target_roi_pct,
                    referral_fee_pct=referral_fee_pct,
                )
                for k, v in (llm_repaired or {}).items():
                    if not formulas.get(k) and v:
                        formulas[k] = v
            except Exception as llm_err:
                logger.warning("LLM formula fallback encountered an issue: %s", llm_err)

        # Populate mathematical formula fallbacks matching user's active columns if still unpopulated
        if not formulas.get(f"{base_price_col}_base_price") and not formulas.get("base_price_formula"):
            f_str = f"=({base_landed_col}{sample_row}*(1+{roi_decimal}))/(1-{fee_decimal})"
            formulas[f"{base_price_col}_base_price"] = f_str
            formulas["base_price_formula"] = f_str
            formulas[base_price_col] = f_str

        if not formulas.get(f"{base_landed_col}_landed_cost") and not formulas.get("landed_cost_formula"):
            f_str = f"={base_cost_col}{sample_row}+{base_ship_col}{sample_row}" if base_ship_col else f"={base_cost_col}{sample_row}"
            formulas[f"{base_landed_col}_landed_cost"] = f_str
            formulas["landed_cost_formula"] = f_str
            formulas[base_landed_col] = f_str

        if not formulas.get(f"{base_profit_col}_profit") and not formulas.get("profit_formula"):
            f_str = f"={base_price_col}{sample_row}*(1-{fee_decimal})-{base_landed_col}{sample_row}"
            formulas[f"{base_profit_col}_profit"] = f_str
            formulas["profit_formula"] = f_str
            formulas[base_profit_col] = f_str

        if not formulas.get(f"{base_roi_col}_base_roi") and not formulas.get("base_roi_formula"):
            f_str = f"={base_profit_col}{sample_row}/{base_landed_col}{sample_row}"
            formulas[f"{base_roi_col}_base_roi"] = f_str
            formulas["base_roi_formula"] = f_str
            formulas[base_roi_col] = f_str

        if not formulas.get(f"{base_margin_col}_margin") and not formulas.get("margin_formula"):
            f_str = f"={base_profit_col}{sample_row}/{base_price_col}{sample_row}"
            formulas[f"{base_margin_col}_margin"] = f_str
            formulas["margin_formula"] = f_str
            formulas[base_margin_col] = f_str

        if tier_total_cost_col and not formulas.get(tier_total_cost_col):
            formulas[tier_total_cost_col] = f"={tier_ship_col}{sample_row}+{tier_cost_col}{sample_row}"

        if tier_profit_col and not formulas.get(tier_profit_col):
            formulas[tier_profit_col] = f"=({tier_dis_price_col}{sample_row}*(1-{fee_decimal}))-{tier_total_cost_col}{sample_row}"

        if tier_pct_off_col and not formulas.get(tier_pct_off_col):
            formulas[tier_pct_off_col] = f"=({tier_rev_col}{sample_row}-{tier_dis_price_col}{sample_row})/{tier_rev_col}{sample_row}"

        if not formulas.get(f"{tier_roi_col}_tier_roi") and not formulas.get("tier_roi_formula"):
            f_str = f"={tier_profit_col}{sample_row}/{tier_total_cost_col}{sample_row}"
            formulas[f"{tier_roi_col}_tier_roi"] = f_str
            formulas["tier_roi_formula"] = f_str
            formulas[tier_roi_col] = f_str

        # Update in-memory formula cache for all products
        update_sheet_formulas(formulas)

        logger.info(
            "Direct Sheet Formulas read & remembered from starting row %s: "
            "Target Price (%s): '%s' | Total Cost (%s): '%s' | Base Profit (%s): '%s' | Base ROI (%s): '%s' | "
            "Tier Total Cost (%s): '%s' | Tier Profit (%s): '%s' | %%age OFF (%s): '%s' | Tier ROI (%s): '%s'",
            sample_row,
            base_price_col,
            formulas.get(base_price_col) or "N/A",
            base_landed_col,
            formulas.get(base_landed_col) or "N/A",
            base_profit_col,
            formulas.get(base_profit_col) or "N/A",
            base_roi_col,
            formulas.get(base_roi_col) or "N/A",
            tier_total_cost_col,
            formulas.get(tier_total_cost_col) or "N/A",
            tier_profit_col,
            formulas.get(tier_profit_col) or "N/A",
            tier_pct_off_col,
            formulas.get(tier_pct_off_col) or "N/A",
            tier_roi_col,
            formulas.get(tier_roi_col) or "N/A",
        )
        return formulas
