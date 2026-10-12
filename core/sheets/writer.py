import logging
import re
from gspread.exceptions import APIError
from config.constants import (
    END_WRITE_COL,
    PRICING_INPUT_END_COL,
    PRICING_INPUT_START_COL,
    STOCK_STATUS_COL,
    SOURCE_WEIGHT_COL,
    BASE_PRICE_COL,
    SOURCE_COST_COL,
    START_WRITE_COL,
    TIER_WRITE_END_COL,
    TIER_WRITE_START_COL,
)
from core.sheets.column_map import output_data_to_row_updates, is_column_read_only, get_col_idx, index_to_col_letter
from typing import Dict, Any, List

logger = logging.getLogger("bot.sheets_writer")

class SheetsWriter:
    def __init__(self, sheets_client):
        self.sheets_client = sheets_client
        self.sheet = sheets_client.sheet

    def _validate_range(
        self,
        range_name: str,
        allowed_start: str = START_WRITE_COL,
        allowed_end: str = END_WRITE_COL,
    ):
        """
        Hard-assert that a single-row write exactly matches its allowlisted range.
        """
        cell_range = range_name.strip().rsplit("!", 1)[-1]
        match = re.fullmatch(
            r"([A-Za-z]+)([1-9]\d*):([A-Za-z]+)([1-9]\d*)",
            cell_range,
        )
        if not match:
            raise ValueError(f"Invalid A1 range: {range_name}")

        start_col, start_row, end_col, end_row = match.groups()
        start_col, end_col = start_col.upper(), end_col.upper()
        if start_row != end_row:
            raise PermissionError("Bot writes must be limited to one row at a time.")
        if start_col != allowed_start or end_col != allowed_end:
            raise PermissionError(
                f"PROTECTION VIOLATION: Attempted to write to columns {start_col}:{end_col}. "
                f"This operation is restricted to {allowed_start}:{allowed_end}."
            )

    def _retry_api_call(self, func, *args, **kwargs):
        """
        Executes a Google Sheets API call with automatic 3-attempt retries
        and session re-connection if network/socket error occurs.
        """
        import time
        max_attempts = 3
        for attempt in range(1, max_attempts + 1):
            try:
                self.sheet = self.sheets_client.sheet
                return func(*args, **kwargs)
            except Exception as e:
                logger.warning(
                    f"Google Sheets API call failed on attempt {attempt}/{max_attempts}: {e}"
                )
                err_str = str(e).lower()
                if "403" in err_str or "permission" in err_str or "protected" in err_str:
                    logger.warning(
                        "Google Sheets permission restriction encountered: target cell/range is protected. Skipping write."
                    )
                    return None
                if attempt == max_attempts:
                    raise
                try:
                    logger.info("Re-connecting to Google Sheets API to refresh network socket...")
                    self.sheets_client.connect()
                    self.sheet = self.sheets_client.sheet
                except Exception as conn_err:
                    logger.error(f"Failed to re-connect Google Sheets API: {conn_err}")
                time.sleep(2.0)

    def write_pricing_inputs(self, row_idx: int, qty: int, target_price: float):
        """
        Writes the quantity to Col X (QTY) and the target price to Col Y (Dis Unit Price)
        to trigger Google Sheets live formula recalculations.
        """
        def _do_write():
            logger.info(f"Writing pricing inputs to row {row_idx}: Qty={qty}, TargetPrice={target_price:.2f}")
            range_name = f"{PRICING_INPUT_START_COL}{row_idx}:{PRICING_INPUT_END_COL}{row_idx}"
            self._validate_range(
                range_name, PRICING_INPUT_START_COL, PRICING_INPUT_END_COL
            )
            # One API call prevents formulas from observing a half-updated pair.
            self.sheet.update(range_name, [[qty, target_price]])

        try:
            self._retry_api_call(_do_write)
        except Exception as e:
            logger.error(f"Failed to write pricing inputs for row {row_idx}: {e}")
            raise

    def write_stock_status(self, row_idx: int, status: str):
        """Write only the authorized stock-status cell in column I."""
        value = str(status or "").strip()
        allowed = {"", "out of stock", "not listed", "buybox", "discounts", "random"}
        if value.casefold() not in allowed:
            raise ValueError(f"Unauthorized stock status value: {value!r}")
        range_name = f"{STOCK_STATUS_COL}{row_idx}:{STOCK_STATUS_COL}{row_idx}"
        self._validate_range(range_name, STOCK_STATUS_COL, STOCK_STATUS_COL)
        logger.info("Writing stock status to row %s: %r", row_idx, value)
        self.sheet.update(range_name, [[value]])

    def write_source_metrics(self, row_idx: int, weight_lbs: float, cost: float):
        """Write SPR-derived pack weight to M and pack cost to R only."""
        if weight_lbs < 0 or cost <= 0:
            raise ValueError("Source weight/cost values are invalid")
        weight_range = f"{SOURCE_WEIGHT_COL}{row_idx}:{SOURCE_WEIGHT_COL}{row_idx}"
        cost_range = f"{SOURCE_COST_COL}{row_idx}:{SOURCE_COST_COL}{row_idx}"
        self._validate_range(weight_range, SOURCE_WEIGHT_COL, SOURCE_WEIGHT_COL)
        self._validate_range(cost_range, SOURCE_COST_COL, SOURCE_COST_COL)
        logger.info(
            "Writing SPR metrics to row %s: Weight=%.4f LB, Cost=$%.2f",
            row_idx, weight_lbs, cost,
        )
        def _do_write():
            self.sheet.batch_update([
                {
                    "range": weight_range,
                    "values": [[round(float(weight_lbs), 4)]],
                },
                {
                    "range": cost_range,
                    "values": [[round(float(cost), 2)]],
                },
            ])

        self._retry_api_call(_do_write)

    def write_source_cost(self, row_idx: int, cost: float):
        """Write calculated pack cost (SPR unit cost * Col F multiplier) to Column R only."""
        if cost <= 0:
            raise ValueError("Source cost must be positive")
        cost_col_idx = get_col_idx("cost") or col_letter_to_index(SOURCE_COST_COL)
        cost_col = index_to_col_letter(cost_col_idx)
        if is_column_read_only(cost_col) or is_column_read_only("cost"):
            logger.info("Row %s: Cost column (%s) is Read Only; skipping write_source_cost.", row_idx, cost_col)
            return
        cost_range = f"{cost_col}{row_idx}:{cost_col}{row_idx}"
        self._validate_range(cost_range, cost_col, cost_col)
        logger.info("Writing calculated pack cost to row %s Column R: $%.2f", row_idx, cost)
        def _do_write():
            self.sheet.update(cost_range, [[round(float(cost), 2)]])
        self._retry_api_call(_do_write)

    def write_base_price(self, row_idx: int, price: float):
        """Write the ROI-tested base price to column N only."""
        if price <= 0:
            raise ValueError("Base price must be positive")
        range_name = f"{BASE_PRICE_COL}{row_idx}:{BASE_PRICE_COL}{row_idx}"
        self._validate_range(range_name, BASE_PRICE_COL, BASE_PRICE_COL)
        logger.info("Writing base price to row %s: $%.2f", row_idx, price)
        self.sheet.update(range_name, [[round(float(price), 2)]])

    def write_roi_base_price_formula(self, row_idx: int) -> str:
        """Write the fixed ROI formula to N, changing only its S-row reference."""
        range_name = f"{BASE_PRICE_COL}{row_idx}:{BASE_PRICE_COL}{row_idx}"
        self._validate_range(range_name, BASE_PRICE_COL, BASE_PRICE_COL)
        formula = f"=S{row_idx}*(0.9816+0.2184)"
        logger.info("Writing ROI base-price formula to row %s: %s", row_idx, formula)
        self.sheet.update(
            range_name,
            [[formula]],
            value_input_option="USER_ENTERED",
        )
        return formula

    def write_b2b_tiers(self, row_idx: int, tiers_data: List[Dict[str, Any]]):
        """
        Writes up to 5 collected offers (base first, then quantity tiers) and
        their sheet-calculated ROIs to the visible AI:BB blocks.
        """
        if not tiers_data:
            logger.info(f"Row {row_idx}: No new tier data collected; preserving existing AI:BB sheet logs.")
            return

        # Ensure we have exactly 5 tiers to write
        temp_tiers = list(tiers_data)
        while len(temp_tiers) < 5:
            temp_tiers.append({"qty": "", "price": "", "roi_pct": "", "desc": ""})
            
        row_values = []
        # Tier 1
        row_values.extend([temp_tiers[0]["desc"], temp_tiers[0]["qty"], temp_tiers[0]["price"], f"{temp_tiers[0]['roi_pct']:.2f}%" if isinstance(temp_tiers[0]['roi_pct'], (int, float)) else ""])
        # Tier 2
        row_values.extend([temp_tiers[1]["desc"], temp_tiers[1]["qty"], temp_tiers[1]["price"], f"{temp_tiers[1]['roi_pct']:.2f}%" if isinstance(temp_tiers[1]['roi_pct'], (int, float)) else ""])
        # Tier 3
        row_values.extend([temp_tiers[2]["desc"], temp_tiers[2]["qty"], temp_tiers[2]["price"], f"{temp_tiers[2]['roi_pct']:.2f}%" if isinstance(temp_tiers[2]['roi_pct'], (int, float)) else ""])
        # Tier 4
        row_values.extend([temp_tiers[3]["desc"], temp_tiers[3]["qty"], temp_tiers[3]["price"], f"{temp_tiers[3]['roi_pct']:.2f}%" if isinstance(temp_tiers[3]['roi_pct'], (int, float)) else ""])
        # Tier 5
        row_values.extend([temp_tiers[4]["desc"], temp_tiers[4]["qty"], temp_tiers[4]["price"], f"{temp_tiers[4]['roi_pct']:.2f}%" if isinstance(temp_tiers[4]['roi_pct'], (int, float)) else ""])
        
        # Convert any float/int to formatted string/formula for safety
        formatted_values = []
        for v in row_values:
            if isinstance(v, float):
                formatted_values.append(round(v, 2))
            elif isinstance(v, int):
                formatted_values.append(v)
            else:
                formatted_values.append(str(v))
                
        range_name = f"{TIER_WRITE_START_COL}{row_idx}:{TIER_WRITE_END_COL}{row_idx}"
        def _do_write():
            self._validate_range(
                range_name, TIER_WRITE_START_COL, TIER_WRITE_END_COL
            )
            populated = min(len(tiers_data), 5)
            logger.info(
                f"Writing {populated} collected offer tier(s) to row {row_idx} "
                f"(range: {range_name})..."
            )
            self.sheet.update(range_name, [formatted_values])
            logger.info(f"Successfully updated collected offers for row {row_idx}")

        try:
            self._retry_api_call(_do_write)
        except Exception as e:
            logger.error(f"Failed to write B2B tiers for row {row_idx}: {e}")
            raise

    def write_row_results(self, row_idx: int, output_data: Dict[str, Any]):
        """
        Writes run date, time, decision status, and Updated/Not Updated to BC:BF.
        """
        range_name = f"{START_WRITE_COL}{row_idx}:{END_WRITE_COL}{row_idx}"
        self._validate_range(range_name)
        row_values = output_data_to_row_updates(output_data)

        def _do_write():
            logger.info(f"Writing log results to row {row_idx} (range: {range_name})...")
            self.sheet.update(range_name, [row_values])
            logger.info(f"Successfully updated row {row_idx} logs")

        try:
            self._retry_api_call(_do_write)
        except Exception as e:
            logger.error(f"Unexpected error writing row {row_idx}: {e}")
            raise

    def batch_write_rows(self, updates: List[Dict[str, Any]]):
        """
        Performs batched writes for multiple rows to minimize API calls.
        """
        if not updates:
            return

        batch_data = []
        for update in updates:
            row_idx = update["row_idx"]
            output_data = update["output_data"]
            range_name = f"{START_WRITE_COL}{row_idx}:{END_WRITE_COL}{row_idx}"
            
            # Enforce range safety checks
            self._validate_range(range_name)
            
            row_values = output_data_to_row_updates(output_data)
            batch_data.append({
                'range': range_name,
                'values': [row_values]
            })

        try:
            logger.info(f"Performing batch update for {len(updates)} rows...")
            self.sheet.batch_update(batch_data)
            logger.info("Batch update completed successfully.")
        except APIError as e:
            logger.error(f"Google Sheets API Error during batch update: {e}")
            raise
        except Exception as e:
            logger.error(f"Unexpected error during batch update: {e}")
            raise

    def write_row_all_data(
        self,
        row_idx: int,
        output_data: Dict[str, Any],
        stock_status: str = None,
        original_stock_status: str = None,
        weight_lbs: float = None,
        cost: float = None,
        tiers_data: List[Dict[str, Any]] = None,
        expected_asin: str = None,
        expected_title: str = None,
    ):
        # Pre-write verification: relocate write row if rows shifted during scraping
        if expected_asin and hasattr(self.sheets_client, "verify_or_relocate_row"):
            verified_row = self.sheets_client.verify_or_relocate_row(
                expected_asin=expected_asin,
                preferred_row=row_idx,
                expected_title=expected_title or "",
            )
            if verified_row is None:
                logger.warning(
                    "Product ASIN %s was deleted from Google Sheets before writing results. Skipping write to prevent corrupting another product.",
                    expected_asin,
                )
                return None
            row_idx = verified_row
        """
        Batches all updates for a single row (Column I, M, R, Range AI:BB, and Range BC:BF)
        into EXACTLY ONE Google Sheets API call to prevent rate-limit quota issues.
        Column I is ONLY written if stock_status explicitly changed from original_stock_status!
        """
        payload = []

        # 1. Column I (Stock / BuyBox / Discounts / Preserved Status)
        stock_col_idx = get_col_idx("stock_status") or col_letter_to_index(STOCK_STATUS_COL)
        stock_col_letter = index_to_col_letter(stock_col_idx)
        if stock_status is not None:
            if is_column_read_only(stock_col_letter) or is_column_read_only("stock_status"):
                logger.info(f"Row {row_idx}: Stock status column ({stock_col_letter}) is marked Read Only; preserving existing cell.")
            else:
                new_val = str(stock_status or "").strip()
                orig_val = str(original_stock_status or "").strip() if original_stock_status is not None else None
                changed = orig_val is None or new_val.casefold() != orig_val.casefold()
                if changed:
                    range_i = f"{stock_col_letter}{row_idx}:{stock_col_letter}{row_idx}"
                    self._validate_range(range_i, stock_col_letter, stock_col_letter)
                    payload.append({"range": range_i, "values": [[new_val]]})
                    logger.info(f"Row {row_idx}: Updating Column {stock_col_letter} status {orig_val!r} -> {new_val!r}")
                else:
                    logger.info(f"Row {row_idx}: Column {stock_col_letter} status {orig_val!r} is unchanged; preserving existing cell.")

        # 2. Column M (Weight)
        weight_col_idx = get_col_idx("weight") or col_letter_to_index(SOURCE_WEIGHT_COL)
        weight_col_letter = index_to_col_letter(weight_col_idx)
        if weight_lbs is not None and float(weight_lbs) >= 0:
            if is_column_read_only(weight_col_letter) or is_column_read_only("weight"):
                logger.info(f"Row {row_idx}: Weight column ({weight_col_letter}) is marked Read Only; preserving existing sheet cell.")
            else:
                range_m = f"{weight_col_letter}{row_idx}:{weight_col_letter}{row_idx}"
                self._validate_range(range_m, weight_col_letter, weight_col_letter)
                payload.append({"range": range_m, "values": [[round(float(weight_lbs), 4)]]})

        # 3. Column R (Cost)
        cost_col_idx = get_col_idx("cost") or col_letter_to_index(SOURCE_COST_COL)
        cost_col_letter = index_to_col_letter(cost_col_idx)
        if cost is not None and float(cost) > 0:
            if is_column_read_only(cost_col_letter) or is_column_read_only("cost"):
                logger.info(f"Row {row_idx}: Cost column ({cost_col_letter}) is marked Read Only; preserving existing sheet cell.")
            else:
                range_r = f"{cost_col_letter}{row_idx}:{cost_col_letter}{row_idx}"
                self._validate_range(range_r, cost_col_letter, cost_col_letter)
                payload.append({"range": range_r, "values": [[round(float(cost), 2)]]})

        # 4. Range AI:BB (B2B Tiers)
        if tiers_data is not None and len(tiers_data) > 0:
            temp_tiers = list(tiers_data)
            while len(temp_tiers) < 5:
                temp_tiers.append({"qty": "", "price": "", "roi_pct": "", "desc": ""})
            row_values = []
            for t in temp_tiers[:5]:
                row_values.extend([
                    t.get("desc", ""),
                    t.get("qty", ""),
                    t.get("price", ""),
                    f"{t['roi_pct']:.2f}%" if isinstance(t.get('roi_pct'), (int, float)) else "",
                ])
            formatted_values = [
                round(v, 2) if isinstance(v, float) else (v if isinstance(v, int) else str(v))
                for v in row_values
            ]
            range_aibb = f"{TIER_WRITE_START_COL}{row_idx}:{TIER_WRITE_END_COL}{row_idx}"
            self._validate_range(range_aibb, TIER_WRITE_START_COL, TIER_WRITE_END_COL)
            payload.append({"range": range_aibb, "values": [formatted_values]})

        # 5. Range BC:BF (Run Date, Time, Reason, Update Status)
        range_bcbf = f"{START_WRITE_COL}{row_idx}:{END_WRITE_COL}{row_idx}"
        self._validate_range(range_bcbf, START_WRITE_COL, END_WRITE_COL)
        log_values = output_data_to_row_updates(output_data)
        payload.append({"range": range_bcbf, "values": [log_values]})

        def _do_write():
            logger.info("Writing all row %s data in 1 API call (ranges: %s)...", row_idx, [p['range'] for p in payload])
            self.sheet.batch_update(payload)
            logger.info("Successfully updated row %s data in 1 API call.", row_idx)

        try:
            self._retry_api_call(_do_write)
        except Exception as e:
            logger.error("Failed single-call write for row %s: %s", row_idx, e)
            raise
