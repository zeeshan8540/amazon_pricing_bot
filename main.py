import os
import sys
import time
import argparse
import logging
from datetime import datetime
import json

from config.settings import settings
from core.sheets.sheets_client import SheetsClient
from core.sheets.writer import SheetsWriter
from core.sheets.column_map import is_column_read_only
from core.browser.gologin_session import GoLoginSession
from core.browser.chrome_profile import ChromeProfileSession
from core.scraper.business_prime import BusinessPrimeScraper
from core.browser.extension_bridge import ExtensionBridgeSession
from core.scraper.business_prime_extension import BusinessPrimeExtensionScraper
from core.scraper.spr_stock_extension import SprStockExtensionScraper
from core.inventory.stock_rules import calculate_seller_quantity
from core.inventory.restrictions import (
    restriction_status_from_values,
    stock_status_requires_zero,
)
from core.browser.seller_extension_bridge import SellerCentralExtensionBridgeSession
from core.browser.seller_native_bridge import SellerCentralNativeBridgeSession
from core.seller_central.extension_updater import SellerCentralExtensionUpdater
from core.pricing.roi_calculator import (
    calculate_pricing_metrics,
    calculate_quantity_tier_roi,
    update_sheet_formulas,
)
from core.ai.hf_helper import HuggingFaceAIHelper
from core.pricing.rules_engine import evaluate_pricing_decision
from core.pricing.quantity_limits import business_quantity_limit
from core.pricing.quantity_runs import (
    choose_profitable_candidate,
    choose_roi_candidate,
    group_quantity_observations,
    is_own_seller,
    get_own_seller_name,
)
from core.seller_central.update_listing import SellerCentralUpdater
from state.checkpoint import init_run_id, load_checkpoint, save_checkpoint

# Create logs directory
os.makedirs("logs", exist_ok=True)

# Generate a unique run ID for logging and checkpoints
RUN_ID = init_run_id()

# Setup logging to both file and stdout
log_format = "%(asctime)s [%(levelname)s] %(name)s: %(message)s"
logging.basicConfig(level=logging.INFO, format=log_format)

logger = logging.getLogger("bot.main")


def seller_product_not_found(result_or_error):
    """Return True only for an explicit Seller Central no-result outcome."""
    if isinstance(result_or_error, dict):
        if str(result_or_error.get("status", "")).upper() == "NOT_LISTED":
            return True
        value = result_or_error.get("error_msg", "")
    else:
        value = result_or_error
    message = " ".join(str(value or "").casefold().split())
    return "no product found in seller central" in message


def mark_seller_product_not_listed(sheets_writer, row):
    """Log a Seller Central no-result outcome and continue safely without overwriting column I."""
    logger.warning(
        "No product found in Seller Central for %s (row %s). Leaving column I status unchanged and moving to next product.",
        row.get("asin"),
        row.get("row_idx"),
    )


def product_restriction_status(row):
    """Return the sheet's original restriction/status text when a row must be skipped."""
    return restriction_status_from_values(
        row.get("restriction_status", ""), row.get("stock_status", "")
    )


def log_restricted_product(row, status):
    logger.info(
        "Skipping row %s (%s) without opening SPR, Business Prime, or Seller "
        "Central. Sheet restriction/status: %s",
        row["row_idx"],
        row["asin"],
        status,
    )


# Add file handler for this specific run
file_handler = logging.FileHandler(f"logs/run_{RUN_ID}.log", encoding="utf-8")
file_handler.setFormatter(logging.Formatter(log_format))
logging.getLogger().addHandler(file_handler)

def parse_args():
    parser = argparse.ArgumentParser(description="Amazon Business Prime to Seller Central Repricing Bot")
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Run without modifying Seller Central listings (will still write to Google Sheets)"
    )
    parser.add_argument(
        "--resume",
        action="store_true",
        help="Resume processing from the last saved row checkpoint"
    )
    parser.add_argument(
        "--limit",
        type=int,
        default=None,
        help="Limit the number of rows to process during this run"
    )
    parser.add_argument(
        "--start-row",
        type=int,
        default=4,
        help="The Google Sheet row index to start processing from (default: 4)"
    )
    parser.add_argument(
        "--seller-only",
        action="store_true",
        help=(
            "Skip Business Prime and apply the already-written AI:BB quantity "
            "discounts through the Seller Central extension"
        ),
    )
    parser.add_argument(
        "--spr-sync",
        dest="spr_sync",
        action="store_true",
        help=(
            "Synchronize SPR stock, multiplied cost/weight, ROI-based base "
            "price, and Seller Central FBM/Business values"
        ),
    )
    parser.add_argument(
        "--sheet-only",
        dest="sheet_only",
        action="store_true",
        help=(
            "Check SPR and Amazon Business, write calculated source metrics and "
            "discount tiers to Google Sheets, and never update Seller Central"
        ),
    )
    parser.add_argument(
        "--spr-price-sync",
        dest="spr_price_sync",
        action="store_true",
        help=(
            "Compare SPR item numbers against a secondary price sheet and reprice "
            "only products whose SPR price has increased"
        ),
    )
    parser.add_argument(
        "--buybox-discounts-only",
        dest="buybox_discounts_only",
        action="store_true",
        help=(
            "Check Amazon Business BuyBox on quantity 1 and quantity discounts "
            "without opening or checking SPR source stock/price"
        ),
    )
    parser.add_argument(
        "--price-sheet-id",
        dest="price_sheet_id",
        type=str,
        default=None,
        help="Google Spreadsheet ID or URL of the secondary SPR price sheet",
    )
    parser.add_argument(
        "--price-sheet-tab",
        dest="price_sheet_tab",
        type=str,
        default=None,
        help="Worksheet tab name for the secondary Source price sheet",
    )
    parser.add_argument(
        "--loop",
        dest="loop",
        action="store_true",
        help="Continuously recheck products from start row to limit in a loop until stopped",
    )
    return parser.parse_args()


def run_seller_only(worklist, sheets_client, sheets_writer, dry_run=False):
    """Apply previously reviewed sheet tiers without running a new scrape."""
    if settings.SELLER_CENTRAL_MODE != "extension":
        logger.error("--seller-only currently requires SELLER_CENTRAL_MODE=extension")
        return 2

    bridge = SellerCentralNativeBridgeSession()
    try:
        bridge.start()
        updater = SellerCentralExtensionUpdater(bridge=bridge, dry_run=dry_run)
        failed = False
        for row in worklist:
            # Live row refresh & relocation check
            live_row = sheets_client.get_live_row_data(row)
            if live_row is None:
                logger.warning("Seller-only: skipping row %s (ASIN %s was deleted from Google Sheets).", row.get("row_idx"), row.get("asin"))
                continue
            row = live_row
            row_idx = row["row_idx"]
            asin = row["asin"]
            restriction = product_restriction_status(row)
            if restriction:
                log_restricted_product(row, restriction)
                continue

            if stock_status_requires_zero(row.get("stock_status", "")):
                logger.info(
                    "Seller-only row %s: column I is %r; setting Seller Central "
                    "FBM inventory to 0 and skipping price/discount changes.",
                    row_idx,
                    row.get("stock_status", ""),
                )
                if dry_run:
                    result = {
                        "status": "DRY_RUN_SKIPPED", "qty_after": 0, "error_msg": ""
                    }
                else:
                    result = bridge.submit_inventory_update(asin, 0)
                if seller_product_not_found(result):
                    try:
                        mark_seller_product_not_listed(sheets_writer, row)
                    except Exception as exc:
                        failed = True
                        logger.error(
                            "Row %s was not listed, but column I could not be updated: %s",
                            row_idx,
                            exc,
                        )
                    continue
                if result.get("status") not in ("SUCCESS", "DRY_RUN_SKIPPED"):
                    failed = True
                    logger.error(
                        "Seller-only inventory update failed for row %s: %s",
                        row_idx,
                        result.get("error_msg") or result.get("status"),
                    )
                    continue
                if not dry_run:
                    try:
                        sync_sheet_stock_status(sheets_writer, row, 0)
                    except Exception as exc:
                        failed = True
                        logger.error(
                            "Seller-only row %s set inventory to 0 but failed to "
                            "synchronize column I: %s",
                            row_idx,
                            exc,
                        )
                        continue
                logger.info(
                    "Seller-only inventory update completed for row %s with status %s.",
                    row_idx,
                    result.get("status"),
                )
                continue

            current_price = row["current_price"]
            sheet_tiers = sheets_client.read_written_offer_tiers(row_idx)
            eligible = []
            for tier in sheet_tiers:
                if tier.get("qty", 0) <= 1:
                    continue
                if (
                    is_own_seller(tier.get("desc", ""))
                    and tier.get("roi_pct", float("-inf")) >= settings.TARGET_ROI
                ):
                    exact_tier = dict(tier)
                    exact_tier["reapply_exact"] = True
                    eligible.append(exact_tier)
                elif tier.get("roi_pct", float("-inf")) >= settings.TARGET_ROI:
                    eligible.append(tier)
                if len(eligible) >= 5:
                    break

            unit_cost_val = float(row.get("cost") or row.get("source_cost") or row.get("prime_cost") or 0.0)
            weight_val = float(row.get("weight_lbs") or row.get("weight") or 0.0)

            if not eligible:
                logger.info(
                    "Seller-only row %s: no required sheet discounts; opening Seller Central "
                    "to audit existing Business Price and discounts against 2%% floor ROI on %s.",
                    row_idx,
                    asin,
                )
            else:
                logger.info(
                    "Seller-only row %s: keeping Standard Price at $%.2f and "
                    "replacing old discounts with %s sheet discount(s) on %s.",
                    row_idx,
                    current_price,
                    len(eligible),
                    asin,
                )
            result = updater.update_listing(
                asin,
                current_price,
                tiers_to_apply=eligible,
                update_price=False,
                unit_cost=unit_cost_val,
                weight_lbs=weight_val,
            )
            if result.get("status") not in ("SUCCESS", "DRY_RUN_SKIPPED"):
                if seller_product_not_found(result):
                    try:
                        mark_seller_product_not_listed(sheets_writer, row)
                    except Exception as exc:
                        failed = True
                        logger.error(
                            "Row %s was not listed, but column I could not be updated: %s",
                            row_idx,
                            exc,
                        )
                    continue
                failed = True
                logger.error(
                    "Seller-only update failed for row %s: %s",
                    row_idx,
                    result.get("error_msg") or result.get("status"),
                )
            else:
                logger.info(
                    "Seller-only update completed for row %s with status %s.",
                    row_idx,
                    result.get("status"),
                )
        return 1 if failed else 0
    finally:
        bridge.stop()


def sync_sheet_stock_status(
    sheets_writer,
    row,
    seller_quantity,
    is_buybox_qty1=False,
    has_mega_discounts=False,
    is_unprofitable=False,
):
    """
    Updates Column I (stock_status) strictly adhering to status rules:
    1. If seller_quantity == 0 -> "out of stock"
    2. If is_buybox_qty1 (BuyBox on 1 quantity) -> "BuyBox"
    3. If has_mega_discounts (quantity discounts on Mega Mercato) -> "Discounts"
    4. If is_unprofitable (non-profitable product) -> "Random"
    5. If seller_quantity > 0 and status is "out of stock":
       remove "out of stock" -> set to ""
    6. Otherwise -> Preserve existing written status as-is (NEVER remove or clear written status!)
    """
    original = str(row.get("original_stock_status", row.get("stock_status", ""))).strip()
    current = str(row.get("stock_status", original)).strip()

    if seller_quantity == 0:
        target_status = "out of stock"
    elif is_buybox_qty1:
        target_status = "BuyBox"
    elif has_mega_discounts:
        target_status = "Discounts"
    elif is_unprofitable:
        target_status = "Random"
    elif original.casefold() == "out of stock" or current.casefold() == "out of stock":
        # Out of stock resolved because inventory is now present
        target_status = ""
    else:
        # Preserve whatever status was already written in Column I (never clear written status!)
        target_status = original if original else current

    row["stock_status"] = target_status
    return target_status


def refresh_spr_financials(sheets_client, sheets_writer, row, stock, dry_run=False):
    """Write SPR pack metrics (M and R) to the sheet for logging. Price and ROI are
    computed entirely in memory and never written to column N; the sheet formula
    in N is intentionally left untouched so the bot never triggers recalculations."""
    multiplier = row["multiplier"]
    weight_lbs = round(stock["weight_lbs"] * multiplier, 4)
    cost = round(stock["unit_price"] * multiplier, 2)
    current_price = float(row["current_price"])
    if dry_run:
        logger.info(
            "[DRY RUN] Would write row %s M=%.4f LB and R=$%.2f to sheet "
            "(logging only; column N is not modified).",
            row["row_idx"], weight_lbs, cost,
        )
        return {"price": current_price, "price_changed": False, "weight_lbs": weight_lbs, "cost": cost}

    # Record source weight (M) and cost (R) in memory to batch in 1 single API call per row.
    row["cost"] = cost
    row["source_cost"] = cost
    row["weight_lbs"] = weight_lbs
    logger.info(
        "Row %s source metrics recorded in memory: weight=%.4f lbs, cost=$%.2f (will be batched in 1 API call).",
        row["row_idx"], weight_lbs, cost,
    )

    # All ROI and price decisions are made fully in memory.
    metrics = calculate_pricing_metrics(cost, current_price, weight_lbs)
    current_roi = metrics["computed_roi_pct"]

    if current_roi >= 2.0:
        logger.info(
            "Row %s ROI is %.2f%% (in-memory); price $%.2f is kept as-is.",
            row["row_idx"], current_roi, current_price,
        )
        return {"price": current_price, "price_changed": False, "roi_pct": current_roi, "weight_lbs": weight_lbs, "cost": cost}

    # ROI below target: solve minimum profitable price in memory (column N is NOT written).
    solved_price = metrics["suggested_sc_price"]
    if solved_price > 0 and solved_price != current_price:
        row["current_price"] = solved_price
        verified_metrics = calculate_pricing_metrics(cost, solved_price, weight_lbs)
        verified_roi = verified_metrics["computed_roi_pct"]
        logger.info(
            "Row %s in-memory price adjusted from $%.2f to $%.2f (ROI=%.2f%%). "
            "Column N is NOT modified; sheet formulas are untouched.",
            row["row_idx"], current_price, solved_price, verified_roi,
        )
        return {
            "price": solved_price,
            "price_changed": True,
            "roi_pct": verified_roi,
            "weight_lbs": weight_lbs,
            "cost": cost,
        }

    return {"price": current_price, "price_changed": False, "roi_pct": current_roi, "weight_lbs": weight_lbs, "cost": cost}


def refresh_secondary_sheet_financials(sheets_client, sheets_writer, row, new_pack_cost, dry_run=False):
    """
    For SPR Price Increase Sync: Uses the new pack cost from the secondary sheet
    and existing weight from the primary sheet (Column M). No SPR Advantage extension is needed.
    """
    row_idx = row["row_idx"]
    weight_lbs = float(row.get("weight_lbs") or row.get("weight") or 0.0)
    current_price = float(row.get("current_price") or 0.0)
    cost = float(new_pack_cost)

    row["cost"] = cost
    row["source_cost"] = cost
    row["prime_cost"] = cost
    row["weight_lbs"] = weight_lbs
    logger.info(
        "Row %s secondary pack cost recorded in memory: $%.2f (will be batched in 1 API call).",
        row_idx, cost,
    )

    metrics = calculate_pricing_metrics(cost, current_price, weight_lbs)
    current_roi = metrics["computed_roi_pct"]

    if current_roi >= 2.0:
        logger.info(
            "Row %s ROI is %.2f%% (in-memory); price $%.2f is kept as-is.",
            row_idx, current_roi, current_price,
        )
        return {"price": current_price, "price_changed": False, "roi_pct": current_roi, "weight_lbs": weight_lbs, "cost": cost}

    solved_price = metrics["suggested_sc_price"]
    if solved_price > 0 and solved_price != current_price:
        row["current_price"] = solved_price
        verified_metrics = calculate_pricing_metrics(cost, solved_price, weight_lbs)
        verified_roi = verified_metrics["computed_roi_pct"]
        logger.info(
            "Row %s in-memory price adjusted from $%.2f to $%.2f (ROI=%.2f%%). "
            "Column N is NOT modified; sheet formulas are untouched.",
            row_idx, current_price, solved_price, verified_roi,
        )
        return {
            "price": solved_price,
            "price_changed": True,
            "roi_pct": verified_roi,
            "weight_lbs": weight_lbs,
            "cost": cost,
        }

    return {"price": current_price, "price_changed": False, "roi_pct": current_roi, "weight_lbs": weight_lbs, "cost": cost}


def run_spr_sync(worklist, sheets_client, sheets_writer, dry_run=False):
    """Update SPR metrics, safe price floor, and FBM inventory without Business Prime."""
    if not settings.SOURCE_STOCK_ENABLED:
        logger.error("--spr-sync requires SOURCE_STOCK_ENABLED=True")
        return 2
    if settings.SELLER_CENTRAL_MODE != "extension":
        logger.error("--spr-sync requires SELLER_CENTRAL_MODE=extension")
        return 2

    source_bridge = ExtensionBridgeSession(
        host=settings.SOURCE_EXTENSION_HOST,
        port=settings.SOURCE_EXTENSION_PORT,
        timeout=settings.SOURCE_EXTENSION_TIMEOUT,
    )
    seller_bridge = SellerCentralNativeBridgeSession()
    failed = False
    try:
        source_bridge.start()
        seller_bridge.start()
        source = SprStockExtensionScraper(source_bridge)
        price_updater = SellerCentralExtensionUpdater(
            bridge=seller_bridge, dry_run=dry_run
        )
        for row in worklist:
            # Live row refresh & relocation check
            live_row = sheets_client.get_live_row_data(row)
            if live_row is None:
                logger.warning("SPR-sync: skipping row %s (ASIN %s was deleted from Google Sheets).", row.get("row_idx"), row.get("asin"))
                continue
            row = live_row
            row_idx = row["row_idx"]
            asin = row["asin"]
            restriction = product_restriction_status(row)
            if restriction:
                log_restricted_product(row, restriction)
                continue
            item_number = row.get("item_number", "")
            multiplier = row["multiplier"]
            logger.info(
                "SPR-sync row %s: checking SPR item %s for %s...",
                row_idx,
                item_number or "(missing)",
                asin,
            )
            stock = source.check_stock(item_number)
            if stock.get("status") != "SUCCESS":
                failed = True
                logger.error(
                    "SPR-sync row %s failed source lookup: %s",
                    row_idx,
                    stock.get("error_msg"),
                )
                continue

            plan = calculate_seller_quantity(stock["total_stock"], multiplier)
            quantity = plan["seller_quantity"]
            if plan["source_units"] < 50:
                logger.info(
                    "SPR-sync row %s: %s sellable source units after x%s (< 50). "
                    "Skipping cost, weight, ROI, and price work; setting FBM to 0.",
                    row_idx,
                    plan["source_units"],
                    multiplier,
                )
                if dry_run:
                    continue
                result = seller_bridge.submit_inventory_update(asin, 0)
                if seller_product_not_found(result):
                    try:
                        mark_seller_product_not_listed(sheets_writer, row)
                    except Exception as exc:
                        failed = True
                        logger.error(
                            "Row %s was not listed, but column I could not be updated: %s",
                            row_idx,
                            exc,
                        )
                    continue
                if result.get("status") == "SUCCESS":
                    try:
                        sync_sheet_stock_status(sheets_writer, row, 0)
                    except Exception as exc:
                        failed = True
                        logger.error(
                            "SPR-sync row %s set FBM to 0 but failed column-I sync: %s",
                            row_idx,
                            exc,
                        )
                    continue
                failed = True
                logger.error(
                    "SPR-sync row %s low-stock inventory update failed: %s",
                    row_idx,
                    result.get("error_msg") or result.get("status"),
                )
                continue
            try:
                financials = refresh_spr_financials(
                    sheets_client, sheets_writer, row, stock, dry_run=dry_run
                )
            except Exception as exc:
                if seller_product_not_found(exc):
                    try:
                        mark_seller_product_not_listed(sheets_writer, row)
                    except Exception as sheet_exc:
                        failed = True
                        logger.error(
                            "Row %s was not listed, but column I could not be updated: %s",
                            row_idx,
                            sheet_exc,
                        )
                    continue
                failed = True
                logger.error(
                    "SPR-sync row %s failed SPR cost/weight/ROI processing: %s",
                    row_idx,
                    exc,
                )
                continue
            logger.info(
                "SPR-sync row %s: SPR total=%s / x%s = %s; Seller FBM=%s.",
                row_idx,
                plan["total_stock"],
                multiplier,
                plan["source_units"],
                quantity,
            )
            if dry_run:
                logger.info(
                    "[DRY RUN] Would update Seller Central %s FBM inventory to %s "
                    "and ensure Standard/Business Price is $%.2f in one ASIN search.",
                    asin,
                    quantity,
                    financials["price"],
                )
                continue

            # SPR sync always verifies both prices against column N. Existing
            # discounts are deliberately preserved because this mode does not
            # perform a new Business Prime discount analysis.
            tiers_to_apply = [{"preserve_existing_discounts": True}]
            unit_cost_val = float(row.get("cost") or row.get("source_cost") or row.get("prime_cost") or 0.0)
            weight_val = float(row.get("weight_lbs") or row.get("weight") or 0.0)
            try:
                result = price_updater.update_listing(
                    asin,
                    financials["price"],
                    qty=quantity,
                    tiers_to_apply=tiers_to_apply,
                    update_price=True,
                    unit_cost=unit_cost_val,
                    weight_lbs=weight_val,
                )
            except Exception as exc:
                failed = True
                logger.error("SPR-sync row %s combined update failed: %s", row_idx, exc)
                continue
            if result.get("status") != "SUCCESS":
                if seller_product_not_found(result):
                    try:
                        mark_seller_product_not_listed(sheets_writer, row)
                    except Exception as exc:
                        failed = True
                        logger.error(
                            "Row %s was not listed, but column I could not be updated: %s",
                            row_idx,
                            exc,
                        )
                    continue
                failed = True
                logger.error(
                    "SPR-sync row %s combined update failed: %s",
                    row_idx,
                    result.get("error_msg") or result.get("status"),
                )
            else:
                verified_quantity = int(result.get("qty_after", quantity))
                try:
                    sync_sheet_stock_status(
                        sheets_writer, row, verified_quantity
                    )
                except Exception as exc:
                    failed = True
                    logger.error(
                        "SPR-sync row %s updated Seller Central but failed to "
                        "synchronize column I: %s",
                        row_idx,
                        exc,
                    )
                    continue
                logger.info(
                    "SPR-sync row %s completed: Seller Central FBM quantity=%s.",
                    row_idx,
                    verified_quantity,
                )
                logger.info(
                    "SPR-sync row %s updated FBM inventory and ensured Standard/Business "
                    "Price is $%.2f in one ASIN search without changing existing discounts.",
                    row_idx,
                    financials["price"],
                )
        return 1 if failed else 0
    finally:
        source_bridge.stop()
        seller_bridge.stop()

def main():
    args = parse_args()
    selected_modes = sum(
        bool(value) for value in (
            args.seller_only,
            args.spr_sync,
            args.sheet_only,
            args.spr_price_sync,
            args.buybox_discounts_only,
        )
    )
    if selected_modes > 1:
        logger.error(
            "Use only one workflow mode: --seller-only, --spr-sync, --sheet-only, "
            "--spr-price-sync, or --buybox-discounts-only."
        )
        return 2
    if args.sheet_only and args.dry_run:
        logger.error(
            "--sheet-only already disables Seller Central while keeping real sheet "
            "writes; do not combine it with --dry-run."
        )
        return 2
    if args.sheet_only and not settings.SOURCE_STOCK_ENABLED:
        logger.error("--sheet-only requires SOURCE_STOCK_ENABLED=True.")
        return 2
    
    # Resolve dry-run setting
    # Sheet-only must perform real Google Sheets writes even when the general
    # environment default is DRY_RUN=True. Seller Central is independently
    # disabled for this mode below.
    dry_run = False if args.sheet_only else (True if args.dry_run else settings.DRY_RUN)
    logger.info(
        "Starting repricer bot run: %s (Dry-Run: %s, Sheet-Only: %s, SPR-Price-Sync: %s, BuyBox-Discounts-Only: %s)",
        RUN_ID,
        dry_run,
        args.sheet_only,
        args.spr_price_sync,
        args.buybox_discounts_only,
    )

    try:
        # Sheet-only performs real Google Sheets writes but has the same
        # Seller Central credential requirements as a non-mutating run.
        settings.validate(dry_run=(dry_run or args.sheet_only))
    except ValueError as exc:
        logger.critical(str(exc))
        return 2

    # Load checkpoint
    checkpoint = load_checkpoint()
    start_row = args.start_row
    if args.resume and checkpoint.get("last_processed_row"):
        start_row = checkpoint["last_processed_row"] + 1
        logger.info(f"Resuming run from row {start_row}")
    else:
        logger.info(f"Starting run from row {start_row}")

    # 1. Connect to Google Sheets
    try:
        sheets_client = SheetsClient()
        sheets_writer = SheetsWriter(sheets_client)
    except Exception as e:
        logger.critical(f"Failed to initialize Google Sheets client: {e}. Aborting run.")
        return 1

    # Fetch active formulas directly from Google Sheet and cache them in memory for the run
    try:
        from core.sheets.column_map import get_mapped_columns_count
        sheet_formulas = sheets_client.fetch_sheet_formulas(sample_row=start_row)
        logger.info(
            "Active column mapping: %d mapped columns from sheet/config. Verified and cached %d formulas in memory.",
            get_mapped_columns_count(),
            len(sheet_formulas or {}),
        )
        if sheet_formulas:
            update_sheet_formulas(sheet_formulas)
            if os.getenv("HUGGINGFACE_API_TOKEN"):
                hf_helper = HuggingFaceAIHelper()
                ai_parsed = hf_helper.parse_sheet_formulas(sheet_formulas)
                if ai_parsed and ai_parsed.get("formula_summary"):
                    logger.info("Hugging Face AI Formula Summary: %s", ai_parsed.get("formula_summary"))
    except Exception as formula_exc:
        logger.warning(f"Could not load dynamic formulas from sheet: {formula_exc}")

    secondary_price_map = {}
    if args.spr_price_sync:
        price_sheet_id = args.price_sheet_id or getattr(settings, "SECONDARY_PRICE_SHEET_ID", None) or os.getenv("SECONDARY_PRICE_SHEET_ID")
        price_sheet_tab = args.price_sheet_tab or getattr(settings, "SECONDARY_PRICE_SHEET_TAB", None) or os.getenv("SECONDARY_PRICE_SHEET_TAB") or "Sheet1"
        if not price_sheet_id:
            logger.error("--spr-price-sync requires --price-sheet-id (or SECONDARY_PRICE_SHEET_ID in settings/env).")
            return 2
        try:
            logger.info(f"Loading secondary price map from spreadsheet {price_sheet_id} (tab: {price_sheet_tab})...")
            secondary_price_map = sheets_client.fetch_secondary_price_map(price_sheet_id, price_sheet_tab)
            logger.info(f"Loaded {len(secondary_price_map)} items from secondary price sheet.")
            if not secondary_price_map:
                logger.error("No valid prices could be loaded from the secondary price sheet.")
                return 1
        except Exception as exc:
            logger.error(f"Failed to load secondary price sheet: {exc}")
            return 1

    # Fetch worklist from Google Sheet starting from start_row
    try:
        worklist = sheets_client.get_worklist(
            limit=args.limit,
            start_row=start_row,
            # Normal/SPR runs recheck these rows at SPR. Seller-only and BuyBox-discounts-only
            # skip SPR source checks.
            skip_stock_statuses=not (
                args.spr_sync
                or args.seller_only
                or (settings.SOURCE_STOCK_ENABLED and not args.seller_only and not args.buybox_discounts_only)
            ),
        )
        if not worklist:
            logger.info("No rows to process. Exiting.")
            return 0
    except Exception as e:
        logger.critical(f"Failed to fetch worklist from Google Sheets: {e}. Aborting run.")
        return 1

    if args.seller_only:
        logger.info("Seller-only mode: skipping Business Prime scraping.")
        return run_seller_only(
            worklist, sheets_client, sheets_writer, dry_run=dry_run
        )
    if args.spr_sync:
        logger.info(
            "SPR-sync mode: synchronizing source stock, cost, weight, ROI price, "
            "and Seller Central values without checking Business Prime discounts."
        )
        return run_spr_sync(
            worklist, sheets_client, sheets_writer, dry_run=dry_run
        )

    if args.sheet_only:
        logger.info(
            "Sheet-only mode: checking SPR and Amazon Business and writing "
            "results to Google Sheets; Seller Central will not be opened or updated."
        )

    if args.buybox_discounts_only:
        logger.info(
            "BuyBox and Discounts Only mode: checking Amazon Business Prime BuyBox on quantity 1 "
            "and discounts without opening or checking SPR source stock/price."
        )

    # 2. Connect to Browser Sessions
    scraper_session = None
    source_session = None
    sc_session = None
    try:
        source_scraper = None
        if settings.SOURCE_STOCK_ENABLED and not args.spr_price_sync and not args.buybox_discounts_only:
            logger.info("Initializing SPR Stock Bridge extension...")
            source_session = ExtensionBridgeSession(
                host=settings.SOURCE_EXTENSION_HOST,
                port=settings.SOURCE_EXTENSION_PORT,
                timeout=settings.SOURCE_EXTENSION_TIMEOUT,
            )
            source_session.start()
            source_scraper = SprStockExtensionScraper(source_session)

        # A. Amazon Business Prime scraper session. Extension mode uses the
        # already-open Profile 1 without Selenium or a copied user-data folder.
        scraper_driver = None
        if settings.BUSINESS_BROWSER_MODE == "extension":
            logger.info("Initializing Profile 1 extension for Business Prime...")
            scraper_session = ExtensionBridgeSession()
            scraper_session.start()
            scraper = BusinessPrimeExtensionScraper(scraper_session)
        else:
            logger.info("Initializing Selenium Chrome session for Business Prime...")
            scraper_session = ChromeProfileSession()
            scraper_driver = scraper_session.start()
            scraper = BusinessPrimeScraper(scraper_driver)
        
        # B. Seller Central Session (uses GoLoginSession if settings.USE_GOLOGIN is True, else local Chrome)
        # Note: We only need to start the Seller Central session if it is NOT a dry run!
        # If it is a dry run, we don't push any updates, so we don't open the Seller Central browser!
        sc_driver = None
        if args.sheet_only:
            logger.info("Sheet-only mode: skipping Seller Central session initialization.")
        elif settings.SELLER_CENTRAL_MODE == "extension":
            logger.info(
                "Initializing manually launched GoLogin extension for Seller Central..."
            )
            sc_session = SellerCentralNativeBridgeSession()
            sc_session.start()
            if dry_run:
                logger.info(
                    "Dry-run check: Seller extension bridge is available for its "
                    "connection check, but no update jobs will be sent."
                )
        elif not dry_run:
            if settings.SELLER_CENTRAL_MODE == "gologin":
                logger.info("Initializing GoLogin profile session for Seller Central...")
                sc_session = GoLoginSession()
                sc_driver = sc_session.start()
            else:
                if scraper_driver is None:
                    raise RuntimeError(
                        "Seller Central needs GoLogin when Business Prime uses extension mode"
                    )
                # Chrome cannot safely open the same user-data profile twice.
                # Reuse the scraper session; the next scrape navigates back to
                # its Amazon product URL after each Seller Central update.
                logger.info(
                    "Reusing the local Chrome profile session for Seller Central..."
                )
                sc_driver = scraper_driver
        else:
            logger.info("Dry-run check: skipping Seller Central browser launch.")
            
    except Exception as e:
        logger.critical(f"Failed to launch browser sessions: {e}. Aborting run.")
        if scraper_session:
            try: scraper_session.stop()
            except: pass
        if sc_session:
            try: sc_session.stop()
            except: pass
        if source_session:
            try: source_session.stop()
            except: pass
        return 1

    # 3. Initialize Seller Central Updater
    if settings.SELLER_CENTRAL_MODE == "extension":
        updater = SellerCentralExtensionUpdater(
            bridge=sc_session,
            dry_run=(dry_run or args.sheet_only),
        )
    else:
        updater = SellerCentralUpdater(dry_run=(dry_run or args.sheet_only))

    # 4. Processing Loop
    loop_cycle = 0
    login_required_abort = False
    try:
        while True:
            loop_cycle += 1
            if loop_cycle > 1:
                if seller_bridge and hasattr(seller_bridge, "reload_extension"):
                    try:
                        logger.info("[Loop Mode] Requesting clean Seller Central extension reload for cycle #%d...", loop_cycle)
                        seller_bridge.reload_extension()
                    except Exception as loop_reload_err:
                        logger.warning("[Loop Mode] Failed to reload extension for cycle #%d: %s", loop_cycle, loop_reload_err)
                logger.info(
                    "=== [Loop Mode] Completed commanded products. Restarting immediately from row %d (Total %d products) ===",
                    start_row,
                    len(worklist),
                )
                try:
                    worklist = sheets_client.get_worklist(
                        limit=args.limit,
                        start_row=start_row,
                        skip_stock_statuses=not (
                            args.spr_sync
                            or args.seller_only
                            or (settings.SOURCE_STOCK_ENABLED and not args.seller_only and not args.buybox_discounts_only)
                        ),
                    )
                    if not worklist:
                        logger.info("[Loop Mode] No rows returned from Google Sheet. Ending loop.")
                        break
                except Exception as sheet_refresh_exc:
                    logger.error("[Loop Mode] Failed to refresh worklist for cycle #%d: %s", loop_cycle, sheet_refresh_exc)
                    break

            for idx, row in enumerate(worklist):
                # 1. Live row refresh & relocation check (Cost, Multiplier, LB, Status, Row shifts)
                live_row = sheets_client.get_live_row_data(row)
                if live_row is None:
                    logger.warning(
                        "Skipping row %s: ASIN %s was deleted or removed from Google Sheets.",
                        row.get("row_idx"), row.get("asin"),
                    )
                    continue
                row = live_row
                row_idx = row["row_idx"]
                asin = row["asin"]
                multiplier = row["multiplier"]
                current_sc_price = row["current_price"]
                row_pipeline_complete = False

                run_started_at = datetime.now()
                output_data = {
                    "bot_run_date": run_started_at.strftime("%Y-%m-%d"),
                    "bot_run_time": run_started_at.strftime("%I:%M:%S %p"),
                    "decision_reason": "",
                }

                try:
                    restriction = product_restriction_status(row)
                    if restriction:
                        log_restricted_product(row, restriction)
                        output_data["decision"] = "SKIP"
                        output_data["decision_reason"] = restriction
                        output_data["update_status"] = "NO_CHANGE"
                        output_data["error_message"] = ""
                        try:
                            sheets_writer.write_row_results(row_idx, output_data)
                        except Exception as sheet_err:
                            logger.error(
                                "Failed to write restricted-row status for row %s: %s",
                                row_idx,
                                sheet_err,
                            )
                            continue
                        save_checkpoint(RUN_ID, row_idx)
                        continue
                
                    logger.info(f"--- Processing row {row_idx} | ASIN: {asin} | Current SC Price: ${current_sc_price:.2f} | Multiplier: x{multiplier} ---")

                    if args.spr_price_sync:
                        spr_item_num = str(row.get("spr_item_num") or row.get("item_number") or "").strip().upper()
                        clean_spr_code = "".join(c for c in spr_item_num if c.isalnum() or c in "-_")
                    
                        new_spr_price = secondary_price_map.get(spr_item_num) or secondary_price_map.get(clean_spr_code)
                        if not new_spr_price or new_spr_price <= 0:
                            logger.warning(
                                "Row %s (%s): SPR item %s not found in secondary price sheet. Skipping row.",
                                row_idx, asin, spr_item_num or "(blank)"
                            )
                            output_data["decision"] = "SKIP"
                            output_data["decision_reason"] = f"SPR item {spr_item_num} not in secondary price sheet"
                            output_data["update_status"] = "NO_CHANGE"
                            save_checkpoint(RUN_ID, row_idx)
                            continue

                        mult = int(row.get("multiplier") or 1)
                        new_pack_cost = round(new_spr_price * mult, 2)
                        current_cost = float(row.get("cost") or row.get("source_cost") or row.get("prime_cost") or 0.0)

                        if new_pack_cost <= current_cost:
                            logger.info(
                                "Row %s (%s): New SPR pack cost $%.2f (Unit $%.2f x%s) is not greater than current cost $%.2f. Skipping row.",
                                row_idx, asin, new_pack_cost, new_spr_price, mult, current_cost
                            )
                            output_data["decision"] = "SKIP"
                            output_data["decision_reason"] = f"Price did not increase: ${new_pack_cost:.2f} <= ${current_cost:.2f}"
                            output_data["update_status"] = "NO_CHANGE"
                            save_checkpoint(RUN_ID, row_idx)
                            continue

                        logger.info(
                            "Row %s (%s): SPR cost INCREASED from $%.2f to $%.2f (New SPR Unit $%.2f x%s). Repricing product without SPR Advantage...",
                            row_idx, asin, current_cost, new_pack_cost, new_spr_price, mult
                        )
                        financials = refresh_secondary_sheet_financials(
                            sheets_client,
                            sheets_writer,
                            row,
                            new_pack_cost,
                            dry_run=dry_run,
                        )
                        current_sc_price = financials["price"]
                        row["current_price"] = current_sc_price
                        row["weight_lbs"] = financials["weight_lbs"]
                except Exception as row_init_exc:
                    logger.error("Unexpected error initializing row %s: %s", row_idx, row_init_exc)
                    output_data["update_status"] = "FAILED"
                    output_data["error_message"] = str(row_init_exc)
                    try:
                        sheets_writer.write_row_results(row_idx, output_data)
                    except Exception:
                        pass
                    save_checkpoint(RUN_ID, row_idx)
                    logger.info("Row %s pipeline completed [FAILED]; moving to the next product.", row_idx)
                    continue

                seller_inventory_qty = None
                low_stock_plan = None
                source_error = ""
                if source_scraper:
                    item_number = row.get("item_number", "")
                    logger.info(
                        "Row %s phase 1/4: checking SPR stock for item %s...",
                        row_idx,
                        item_number or "(missing)",
                    )
                    stock_result = source_scraper.check_stock(item_number)
                    if stock_result["status"] != "SUCCESS":
                        source_error = stock_result["error_msg"]
                    else:
                        try:
                            stock_plan = calculate_seller_quantity(
                                stock_result["total_stock"], multiplier,
                                minimum_source_units=settings.MIN_SOURCE_UNITS,
                                safety_divisor=settings.INVENTORY_SAFETY_DIVISOR,
                            )
                            seller_inventory_qty = stock_plan["seller_quantity"]
                            if stock_plan["source_units"] < settings.MIN_SOURCE_UNITS:
                                low_stock_plan = stock_plan
                                logger.info(
                                    "SPR row %s has only %s sellable source units after "
                                    "dividing total stock by x%s (< %s). Skipping cost, "
                                    "weight, ROI, and Business Prime discount checks.",
                                    row_idx,
                                    stock_plan["source_units"],
                                    multiplier,
                                    settings.MIN_SOURCE_UNITS,
                                )
                            else:
                            # Normal pricing runs use the same SPR financial sync as
                            # --spr-sync: M receives multiplied weight, R receives
                            # multiplied unit cost, and N is recalculated when U is
                            # below the configured 2% target.
                                financials = refresh_spr_financials(
                                    sheets_client,
                                    sheets_writer,
                                    row,
                                    stock_result,
                                    dry_run=dry_run,
                                )
                                current_sc_price = financials["price"]
                                row["current_price"] = current_sc_price
                                row["weight_lbs"] = financials["weight_lbs"]

                                output_data["notes"] = (
                                    f"SPR {item_number}: total={stock_plan['total_stock']}; "
                                    f"after x{multiplier}={stock_plan['source_units']}; "
                                    f"Seller Central FBM={seller_inventory_qty}"
                                )
                                logger.info(
                                    "SPR stock plan for row %s: total=%s / x%s = %s; "
                                    "FBM quantity=%s; M=%.4f LB; R=$%.2f.",
                                    row_idx,
                                    stock_plan["total_stock"],
                                    multiplier,
                                    stock_plan["source_units"],
                                    seller_inventory_qty,
                                    financials["weight_lbs"],
                                    financials["cost"],
                                )
                        except Exception as exc:
                            source_error = f"SPR financial sync failed: {exc}"

                if low_stock_plan is not None:
                    output_data["decision"] = "OUT_OF_STOCK"
                    output_data["decision_reason"] = (
                        f"SPR stock after x{multiplier} is {low_stock_plan['source_units']}, "
                        + (
                            f"below {settings.MIN_SOURCE_UNITS}; recorded Out of Stock in Google Sheets; "
                            "Seller Central was not changed."
                            if args.sheet_only
                            else f"below {settings.MIN_SOURCE_UNITS}; set Seller Central FBM quantity to 0."
                        )
                    )
                    output_data["seller_central_price_before"] = current_sc_price
                    output_data["seller_central_price_after"] = current_sc_price
                    if args.sheet_only:
                        logger.info(
                            "Sheet-only row %s: SPR stock is below %s; recording the "
                            "result without changing Seller Central inventory.",
                            row_idx,
                            settings.MIN_SOURCE_UNITS,
                        )
                        inventory_result = {
                            "status": "DRY_RUN_SKIPPED", "qty_after": 0, "error_msg": ""
                        }
                        # In this workflow column I reflects the calculated source
                        # availability even though Seller Central is untouched.
                        sync_sheet_stock_status(sheets_writer, row, 0)
                    elif dry_run:
                        inventory_result = {
                            "status": "DRY_RUN_SKIPPED", "qty_after": 0, "error_msg": ""
                        }
                    else:
                        inventory_result = sc_session.submit_inventory_update(asin, 0)

                    if seller_product_not_found(inventory_result):
                        mark_seller_product_not_listed(sheets_writer, row)
                        output_data["decision"] = "NOT_LISTED"
                        output_data["decision_reason"] = "No product found"
                        output_data["update_status"] = "NOT_LISTED"
                        output_data["error_message"] = "No product found"
                        row_pipeline_complete = True
                    elif inventory_result.get("status") in ("SUCCESS", "DRY_RUN_SKIPPED"):
                        output_data["seller_central_qty_after"] = 0
                        output_data["update_status"] = inventory_result["status"]
                        output_data["error_message"] = ""
                        if not dry_run and not args.sheet_only:
                            sync_sheet_stock_status(sheets_writer, row, 0)
                        row_pipeline_complete = True
                    else:
                        output_data["seller_central_qty_after"] = None
                        output_data["update_status"] = "FAILED"
                        output_data["error_message"] = str(
                            inventory_result.get("error_msg") or "FBM inventory update failed"
                        )

                    try:
                        cost_to_write = None
                        weight_to_write = None
                        if not args.buybox_discounts_only and not is_column_read_only("cost"):
                            cost_to_write = row.get("cost") or row.get("source_cost")
                        if not args.buybox_discounts_only and not is_column_read_only("weight"):
                            weight_to_write = row.get("weight_lbs")

                        sheets_writer.write_row_all_data(
                            row_idx=row_idx,
                            output_data=output_data,
                            stock_status=row.get("stock_status"),
                            original_stock_status=row.get("original_stock_status"),
                            weight_lbs=weight_to_write,
                            cost=cost_to_write,
                            expected_asin=asin,
                            expected_title=row.get("title"),
                        )
                    except Exception as sheet_err:
                        logger.error(
                            "Failed to write low-stock result for row %s: %s", row_idx, sheet_err
                        )
                        continue
                    if row_pipeline_complete:
                        save_checkpoint(RUN_ID, row_idx)
                        logger.info(
                            "Row %s low-stock workflow completed; moving to the next product.",
                            row_idx,
                        )
                        continue
                    logger.error(
                        "Row %s low-stock Seller Central update failed; moving to the next product.",
                        row_idx,
                    )
                    continue

                if source_error:
                    scrape_res = {
                        "status": "FAILED",
                        "error_msg": f"SPR stock check failed: {source_error}",
                        "screenshot_path": "",
                    }
                else:
                    # Scrape details from Amazon Business Prime using link parameter.
                    max_business_qty = business_quantity_limit(
                        row.get("weight_lbs", 0),
                        absolute_max=settings.MAX_QUANTITY_CHECK,
                    )
                    logger.info(
                        "Row %s phase 2/4: column M weight is %.4f LB; checking "
                        "Business Prime only through quantity %s (floor(50 / LB), cap %s)...",
                        row_idx,
                        row.get("weight_lbs", 0),
                        max_business_qty,
                        settings.MAX_QUANTITY_CHECK,
                    )
                    link = row.get("link", "")
                    scrape_res = scraper.scrape_asin_details(
                        asin, link, max_quantity=max_business_qty
                    )

                if scrape_res["status"] == "SUCCESS":
                    scraped_price = scrape_res["price"]
                    b2b_tiers = scrape_res["b2b_tiers"]
                    observations = list(scrape_res.get("observations") or [])
                    if not observations:
                        observations = [{
                            "qty": 1,
                            "price": scraped_price,
                            "seller": scrape_res.get("seller", "Amazon"),
                        }]
                        observations.extend({
                            "qty": tier["qty"],
                            "price": tier["price"],
                            "seller": tier.get("seller", "Amazon"),
                        } for tier in b2b_tiers)

                    is_buybox_qty1 = False
                    has_mega_discounts = False
                    if observations:
                        first_obs = observations[0]
                        first_seller = str(first_obs.get("seller") or scrape_res.get("seller") or "")
                        if not first_seller or first_seller.lower() in ("details", "see details", "unknown", "unknown seller"):
                            first_seller = "Amazon" 
                        logger.info(f"Row {row_idx}: Scraped BuyBox offer on Qty 1: Price ${scraped_price:.2f}, Seller: '{first_seller}'")
                        own_match = is_own_seller(first_seller)
                        # Also check if current SC price matches scraped price to prevent self-undercutting
                        if not own_match and current_sc_price > 0 and abs(current_sc_price - scraped_price) < 0.01:
                            own_match = True
                            first_seller = get_own_seller_name() or first_seller
                        if first_obs.get("qty", 1) == 1 and own_match:
                            is_buybox_qty1 = True
                            own_label = get_own_seller_name() or "Our store"
                            logger.info(f"Row {row_idx}: {own_label} is BuyBox seller on 1 quantity ({first_seller}).")

                        for obs in observations:
                            if obs.get("qty", 1) > 1 and is_own_seller(obs.get("seller", "")):
                                has_mega_discounts = True
                                own_label = get_own_seller_name() or "Our store"
                                logger.info(f"Row {row_idx}: Quantity discounts are on {own_label} for Qty {obs.get('qty')}.")
                                break

                    sync_sheet_stock_status(
                        sheets_writer,
                        row,
                        seller_inventory_qty if seller_inventory_qty is not None else 1,
                        is_buybox_qty1=is_buybox_qty1,
                        has_mega_discounts=has_mega_discounts,
                    )

                    quantity_groups = group_quantity_observations(
                        observations,
                        scan_complete=bool(scrape_res.get("scan_complete")),
                        max_quantity=max_business_qty,
                    )

                    output_data["scraped_price"] = scraped_price
                    output_data["scraped_qty_tier_1..n"] = json.dumps(observations)

                    # B. For each constant-price run, test no more than five
                    # consecutive quantities. Stop ROI checks as soon as the first
                    # quantity reaches the configured target. Mega Mercato is
                    # evaluated at its exact price (never undercut): keep the same
                    # tier if profitable, otherwise move its tier to the first
                    # higher profitable quantity or remove it when none qualifies.
                    evaluation_cache = {}

                    def evaluate_observation(observation, desc):
                        qty = observation["qty"]
                        competitor_price = observation["price"]
                        seller = observation.get("seller", "Amazon")
                        cache_key = (qty, round(competitor_price, 2), seller.casefold())
                        if cache_key in evaluation_cache:
                            cached = dict(evaluation_cache[cache_key])
                            cached["desc"] = desc
                            return cached
                        own_seller = is_own_seller(seller)
                        target_price = round(
                            competitor_price if own_seller else competitor_price - 0.10,
                            2,
                        )
                        try:
                            unit_cost = float(row.get("cost") or row.get("source_cost") or row.get("prime_cost") or 0.0)
                            # In BuyBox and discounts only process, bot has no concern with SPR unit cost;
                            # cost is strictly read from the sheet to calculate ROI%.
                            if unit_cost <= 0 and not args.buybox_discounts_only:
                                spr_unit_cost = float(row.get("unit_price") or row.get("source_unit_price") or 0.0)
                                if spr_unit_cost > 0:
                                    mult = int(row.get("multiplier") or 1)
                                    unit_cost = round(spr_unit_cost * mult, 2)
                                    row["cost"] = unit_cost
                                    row["source_cost"] = unit_cost
                                    logger.info(f"Row {row_idx}: Calculated cost=${unit_cost:.2f} from SPR unit price ${spr_unit_cost:.2f} * multiplier x{mult}")
                                    logger.info(f"Row {row_idx}: Stored cost=${unit_cost:.2f} in memory for single-call batch write.")
                            weight = float(row.get("weight_lbs") or row.get("weight") or 0.0)
                            if qty > 1:
                                metrics = calculate_quantity_tier_roi(target_price, unit_cost, weight, qty)
                            else:
                                metrics = calculate_pricing_metrics(unit_cost, target_price, weight)
                            evaluated = {
                                "qty": qty,
                                "price": target_price,
                                "roi_pct": metrics["computed_roi_pct"],
                                "margin_pct": metrics["computed_margin_pct"],
                                "desc": desc,
                                "seller": seller,
                                "own_seller": own_seller,
                            }
                            logger.info(
                                f"Calculated in-memory ROI for Qty {qty} (Price ${target_price:.2f}, Cost ${unit_cost:.2f}): {metrics['computed_roi_pct']:.2f}%"
                            )
                        except Exception as tier_err:
                            logger.error(f"Failed to calculate ROI for Qty={qty}: {tier_err}")
                            evaluated = {
                                "qty": qty,
                                "price": target_price,
                                "roi_pct": "",
                                "margin_pct": "",
                                "desc": desc,
                                "seller": seller,
                                "own_seller": own_seller,
                            }
                        evaluation_cache[cache_key] = dict(evaluated)
                        return evaluated

                    selected_runs = []
                    base_result = None
                    unprofitable_mega_discount_seen = False
                    for group_index, group in enumerate(quantity_groups):
                        own_run = is_own_seller(group["seller"])
                        evaluated_run = []
                        for observation in group["observations"][:5]:
                            evaluated = evaluate_observation(observation, group["desc"])
                            evaluated_run.append(evaluated)
                            if (
                                own_run
                                and observation["qty"] > 1
                                and isinstance(evaluated.get("roi_pct"), (int, float))
                                and evaluated["roi_pct"] < settings.TARGET_ROI
                            ):
                                unprofitable_mega_discount_seen = True
                            if (
                                isinstance(evaluated.get("roi_pct"), (int, float))
                                and evaluated["roi_pct"] >= settings.TARGET_ROI
                            ):
                                break
                        if own_run:
                            selected = choose_profitable_candidate(
                                evaluated_run, settings.TARGET_ROI
                            )
                        else:
                            selected = choose_roi_candidate(
                                evaluated_run, settings.TARGET_ROI
                            )
                        representative = selected or (evaluated_run[0] if evaluated_run else None)
                        if group_index == 0:
                            # Standard price is always decided from quantity 1,
                            # never from a later profitable bulk quantity.
                            base_result = evaluate_observation(
                                group["observations"][0], group["desc"]
                            )
                            if representative:
                                selected_runs.append(representative)
                        elif representative:
                            selected_runs.append(representative)
                    # Note: Already applied discounts are inspected and audited directly
                    # from LIVE Seller Central in memory (not from sheet columns).

                    # C. Keep collected price runs in memory. They will be batched into the 1 single API call at the end of the row.
                    sheet_tiers = selected_runs[:5]  # use in-memory values directly
                    sheet_sync_ok = True
                    logger.info(
                        "Row %s phase 3/4: %s collected discount tier(s) held in memory for single-call batch write.",
                        row_idx, len(sheet_tiers),
                    )

                    # D. Build b2b_results from in-memory evaluated runs (no sheet read-back).
                    b2b_results = []
                    for tier in sheet_tiers:
                        qty = tier.get("qty", 0)
                        if not isinstance(qty, int) or qty <= 1:
                            continue
                        roi = tier.get("roi_pct", "")
                        if not isinstance(roi, (int, float)):
                            continue
                        if (
                            is_own_seller(tier.get("desc", ""))
                            and roi >= settings.TARGET_ROI
                        ):
                            exact_tier = dict(tier)
                            exact_tier["reapply_exact"] = True
                            b2b_results.append(exact_tier)
                        elif roi >= settings.TARGET_ROI:
                            b2b_results.append(dict(tier))
                        if len(b2b_results) >= settings.MAX_DISCOUNT_TIERS:
                            break

                    # E. Decide Standard Price using rules engine (always enforces 2% ROI floor if unprofitable)
                    unit_cost = float(row.get("cost") or row.get("source_cost") or row.get("prime_cost") or 0.0)
                    weight = float(row.get("weight_lbs") or row.get("weight") or 0.0)

                    # Select lowest non-own competitor offer for Quantity 1 to undercut
                    qty1_obs = [obs for obs in observations if int(obs.get("qty", 1)) == 1]
                    non_own_qty1 = [obs for obs in qty1_obs if not is_own_seller(obs.get("seller", ""))]

                    if non_own_qty1:
                        lowest_comp = min(non_own_qty1, key=lambda x: float(x.get("price", 999999)))
                        target_scraped_price = float(lowest_comp["price"])
                        if current_sc_price > 0 and abs(current_sc_price - target_scraped_price) < 0.01 and (is_buybox_qty1 or is_own_seller(lowest_comp.get("seller", ""))):
                            own_seller_win = True
                        else:
                            own_seller_win = False
                    else:
                        target_scraped_price = scraped_price
                        own_seller_win = is_buybox_qty1

                    decision, reason, price_to_push = evaluate_pricing_decision(
                        target_scraped_price, current_sc_price, unit_cost, weight, own_seller=own_seller_win
                    )

                    push_metrics = calculate_pricing_metrics(unit_cost, price_to_push, weight)
                    output_data["computed_cost_total"] = push_metrics["computed_cost_total"]
                    output_data["computed_margin_pct"] = push_metrics["computed_margin_pct"] / 100.0
                    output_data["computed_roi_pct"] = push_metrics["computed_roi_pct"] / 100.0

                    # If competitor exists on Qty 1: we win BuyBox on Qty 1 ONLY if our pushed price
                    # strictly undercuts the competitor with healthy ROI (>= TARGET_ROI).
                    # If our price is higher than competitor (e.g. competitor is below 2% ROI floor and we
                    # set floor price), we do NOT have BuyBox and preserve the existing status.
                    if non_own_qty1:
                        is_buybox_qty1 = bool(
                            price_to_push < target_scraped_price
                            and (push_metrics["computed_roi_pct"]) >= settings.TARGET_ROI
                        )
                    elif is_buybox_qty1:
                        is_buybox_qty1 = True

                    # Amazon requires every fixed quantity-discount price to be
                    # strictly lower than the Business Price. Filter against the
                    # exact price that will be sent for this listing.
                    business_price_limit = (
                        price_to_push if decision == "UPDATE" else current_sc_price
                    )
                    valid_b2b_results = []
                    skipped_high_discount_count = 0
                    previous_tier_price = business_price_limit
                    previous_tier_qty = 1
                    for tier in sorted(
                        b2b_results, key=lambda item: int(item.get("qty", 0))
                    ):
                        try:
                            tier_qty = int(tier["qty"])
                            tier_price = float(tier["price"])
                        except (KeyError, TypeError, ValueError):
                            continue
                        if (
                            tier_qty <= previous_tier_qty
                            or tier_price >= previous_tier_price
                        ):
                            skipped_high_discount_count += 1
                            logger.info(
                                "Skipping Qty %s discount at $%.2f: quantity must "
                                "increase and price must be lower than the previous "
                                "Business/discount price $%.2f.",
                                tier_qty, tier_price, previous_tier_price,
                            )
                            continue
                        valid_b2b_results.append(tier)
                        previous_tier_qty = tier_qty
                        previous_tier_price = tier_price
                    b2b_results = valid_b2b_results
                    # has_mega_discounts is True ONLY when Mega Mercato is on BuyBox for >1 Quantity:
                    # 1. Mega Mercato was already on discounts on Amazon with healthy ROI, OR
                    # 2. Bot gets/wins the discounts after undercutting the competitor price with healthy ROI.
                    # Stale/old "Applied Discounts" preserved from the sheet do NOT trigger "Discounts" status
                    # if we are not winning BuyBox on Amazon for >1 Quantity.
                    has_mega_discounts = any(
                        tier.get("desc") and "Applied Discount" not in str(tier.get("desc", ""))
                        for tier in b2b_results
                    )
                    # Non-profitable product: competitor exists on Qty 1 selling below our 2% floor price,
                    # we do not win BuyBox on Qty 1, and we do not win BuyBox on >1 Quantity discounts.
                    is_unprofitable = bool(non_own_qty1 and not is_buybox_qty1 and not has_mega_discounts)

                    # Use is_buybox_qty1 (scraper or repriced winner) for status:
                    # BuyBox on Qty 1 takes priority over Discounts and Random.
                    sync_sheet_stock_status(
                        sheets_writer,
                        row,
                        seller_inventory_qty if seller_inventory_qty is not None else 1,
                        is_buybox_qty1=is_buybox_qty1,
                        has_mega_discounts=has_mega_discounts,
                        is_unprofitable=is_unprofitable,
                    )

                    if (
                        decision != "UPDATE"
                        and b2b_results
                    ):
                        decision = "UPDATE"
                        price_to_push = current_sc_price
                        reason = (
                            f"Keep Standard Price at ${current_sc_price:.2f}; apply "
                            f"{len(b2b_results)} profitable quantity discount(s) "
                            "read back from the sheet."
                        )

                    if decision != "UPDATE" and unprofitable_mega_discount_seen:
                        decision = "UPDATE"
                        price_to_push = current_sc_price
                        reason = (
                            f"Keep Standard Price at ${current_sc_price:.2f}; remove "
                            f"{get_own_seller_name() or 'Our store'} quantity discount(s) below 2% ROI"
                        )
                        if b2b_results:
                            reason += (
                                f" and apply {len(b2b_results)} profitable replacement "
                                "discount(s) read back from the sheet."
                            )
                        else:
                            reason += "; no profitable replacement quantity was found."
                            # Clearing Business Price in Seller Central removes all
                            # quantity discounts in one safe action. This marker is
                            # consumed by the extension and is never treated as a tier.
                            b2b_results.append({"remove_business_price": True})

                    if decision != "UPDATE" and skipped_high_discount_count:
                        decision = "UPDATE"
                        price_to_push = current_sc_price
                        reason = (
                            f"Keep Standard Price at ${current_sc_price:.2f}; skip "
                            f"{skipped_high_discount_count} quantity discount(s) whose "
                            "price was not lower than Business Price or the previous tier."
                        )

                    logger.info(
                        "Pricing decision for %s: %s — %s", asin, decision, reason
                    )

                    output_data["decision"] = decision
                    output_data["decision_reason"] = reason
                    output_data["seller_central_price_before"] = current_sc_price

                    inventory_ok = True
                    inventory_result = None
                    combined_seller_update = (
                        seller_inventory_qty is not None
                        and decision == "UPDATE"
                        and sheet_sync_ok
                    )
                    if seller_inventory_qty is not None and not combined_seller_update:
                        logger.info(
                            "Row %s phase 4/4: setting Seller Central FBM inventory to %s...",
                            row_idx,
                            seller_inventory_qty,
                        )
                        if args.sheet_only:
                            logger.info(
                                "Sheet-only row %s: calculated FBM quantity is %s; "
                                "Seller Central inventory remains unchanged.",
                                row_idx,
                                seller_inventory_qty,
                            )
                            inventory_result = {
                                "status": "DRY_RUN_SKIPPED",
                                "qty_after": seller_inventory_qty,
                                "error_msg": "",
                            }
                        elif dry_run:
                            inventory_result = {
                                "status": "DRY_RUN_SKIPPED",
                                "qty_after": seller_inventory_qty,
                                "error_msg": "",
                            }
                        else:
                            inventory_result = sc_session.submit_inventory_update(
                                asin, seller_inventory_qty
                            )
                        inventory_ok = inventory_result.get("status") in (
                            "SUCCESS", "DRY_RUN_SKIPPED"
                        )
                        output_data["seller_central_qty_after"] = inventory_result.get(
                            "qty_after", seller_inventory_qty
                        )
                        if inventory_ok and not dry_run and not args.sheet_only:
                            try:
                                sync_sheet_stock_status(
                                    sheets_writer,
                                    row,
                                    int(output_data["seller_central_qty_after"]),
                                    is_buybox_qty1=is_buybox_qty1,
                                    has_mega_discounts=has_mega_discounts,
                                    is_unprofitable=is_unprofitable,
                                )
                            except Exception as exc:
                                inventory_ok = False
                                inventory_result["status"] = "FAILED"
                                inventory_result["error_msg"] = (
                                    "Seller inventory updated, but column I status sync failed: "
                                    f"{exc}"
                                )

                    # F. Apply price/discount updates to Seller Central after inventory.
                    if not inventory_ok:
                        output_data["seller_central_price_after"] = current_sc_price
                        if seller_product_not_found(inventory_result):
                            mark_seller_product_not_listed(sheets_writer, row)
                            output_data["decision"] = "NOT_LISTED"
                            output_data["decision_reason"] = "No product found"
                            output_data["update_status"] = "NOT_LISTED"
                            output_data["error_message"] = "No product found"
                            row_pipeline_complete = True
                        else:
                            output_data["update_status"] = "FAILED"
                            output_data["error_message"] = str(
                                inventory_result.get("error_msg") or "FBM inventory update failed"
                            )
                            output_data["decision_reason"] = (
                                f"Seller Central inventory update failed: "
                                f"{output_data['error_message']}"
                            )
                            logger.error(
                                "Row %s Seller Central inventory update failed: %s",
                                row_idx,
                                output_data["error_message"],
                            )
                            row_pipeline_complete = False
                    elif decision in ("UPDATE", "SKIP"):
                        if not sheet_sync_ok:
                            update_res = {
                                "status": "FAILED",
                                "price_after": current_sc_price,
                                "qty_after": None,
                                "error_msg": (
                                    "Seller Central update was not attempted because the "
                                    "collected discounts were not safely written and read back"
                                ),
                            }
                        else:
                            if combined_seller_update:
                                logger.info(
                                    "Row %s phase 4/4: updating FBM quantity, Standard/Business "
                                    "Price, and verified discounts in one Seller Central ASIN search...",
                                    row_idx,
                                )
                            else:
                                logger.info(
                                    "Row %s phase 4/4: applying Standard/Business Price and "
                                    "verified sheet discounts in Seller Central...",
                                    row_idx,
                                )
                            if args.sheet_only:
                                logger.info(
                                    "Sheet-only row %s: sheet data is complete; skipping "
                                    "Standard Price, Business Price, inventory, and discount "
                                    "updates in Seller Central.",
                                    row_idx,
                                )
                                update_res = {
                                    "status": "DRY_RUN_SKIPPED",
                                    "price_before": current_sc_price,
                                    "price_after": current_sc_price,
                                    "qty_after": seller_inventory_qty,
                                    "error_msg": "",
                                }
                            else:
                                update_res = updater.update_listing(
                                    asin,
                                    price_to_push,
                                    qty=seller_inventory_qty if combined_seller_update else None,
                                    driver=sc_driver,
                                    tiers_to_apply=b2b_results,
                                    update_price=(decision == "UPDATE"),
                                    unit_cost=unit_cost,
                                    weight_lbs=weight,
                                    target_roi=getattr(settings, "TARGET_ROI", 2.0),
                                )
                        if combined_seller_update:
                            output_data["seller_central_qty_after"] = update_res.get(
                                "qty_after", seller_inventory_qty
                            )
                            if (
                                update_res.get("status") == "SUCCESS"
                                and not dry_run
                                and not args.sheet_only
                            ):
                                try:
                                    sync_sheet_stock_status(
                                        sheets_writer,
                                        row,
                                        int(output_data["seller_central_qty_after"]),
                                        is_buybox_qty1=is_buybox_qty1,
                                        has_mega_discounts=has_mega_discounts,
                                        is_unprofitable=is_unprofitable,
                                    )
                                except Exception as exc:
                                    update_res["status"] = "FAILED"
                                    update_res["error_msg"] = (
                                        "Combined Seller Central update succeeded, but "
                                        f"column I status sync failed: {exc}"
                                    )
                        if seller_product_not_found(update_res):
                            mark_seller_product_not_listed(sheets_writer, row)
                            output_data["decision"] = "NOT_LISTED"
                            output_data["decision_reason"] = "No product found"
                            output_data["seller_central_price_after"] = current_sc_price
                            output_data["seller_central_qty_after"] = None
                            output_data["update_status"] = "NOT_LISTED"
                            output_data["error_message"] = "No product found"
                            row_pipeline_complete = True
                        else:
                            output_data["seller_central_price_after"] = update_res["price_after"]
                            if seller_inventory_qty is None:
                                output_data["seller_central_qty_after"] = update_res["qty_after"]
                            output_data["update_status"] = update_res["status"]
                            output_data["error_message"] = update_res["error_msg"]
                            row_pipeline_complete = update_res["status"] in (
                                "SUCCESS", "DRY_RUN_SKIPPED", "QUEUED_FLAT_FILE"
                            )
                            if not row_pipeline_complete:
                                output_data["decision_reason"] = (
                                    "Seller Central update failed: "
                                    f"{update_res.get('error_msg') or update_res.get('status')}"
                                )
                                logger.error(
                                    "Row %s Seller Central update failed [%s]: %s",
                                    row_idx,
                                    update_res.get("status"),
                                    update_res.get("error_msg") or "No error message returned",
                                )
                    else:
                        # SKIP and review decisions are deliberately non-mutating.
                        output_data["seller_central_price_after"] = current_sc_price
                        output_data["update_status"] = (
                            "DRY_RUN_SKIPPED" if dry_run
                            else "SUCCESS" if inventory_result else "NO_CHANGE"
                        )
                        output_data["error_message"] = ""
                        unprofitable_no_change = (
                            decision == "FLAG_FOR_REVIEW"
                            and reason.startswith("Unprofitable:")
                        )
                        row_pipeline_complete = inventory_ok and sheet_sync_ok and (
                            decision in ("SKIP", "NO_CHANGE")
                            or unprofitable_no_change
                        )
                        if unprofitable_no_change:
                            logger.info(
                                "Row %s is not profitable; no Seller Central change is "
                                "needed. Continuing to the next product.",
                                row_idx,
                            )

                else:
                    # Scrape failed (Captcha, Login block, or product 404)
                    logger.error(f"Scraper failed for ASIN {asin}: {scrape_res['error_msg']}")
                    output_data["scraped_price"] = ""
                    output_data["scraped_qty_tier_1..n"] = ""
                    output_data["computed_cost_total"] = ""
                    output_data["computed_margin_pct"] = ""
                    output_data["computed_roi_pct"] = ""
                    output_data["decision"] = "FLAG_FOR_REVIEW"
                    output_data["decision_reason"] = f"Scrape failed: {scrape_res['error_msg']}"
                    output_data["seller_central_price_before"] = current_sc_price
                    output_data["seller_central_price_after"] = current_sc_price
                    output_data["update_status"] = "FAILED"
                    output_data["error_message"] = scrape_res["error_msg"]
                    output_data["screenshot_link"] = scrape_res["screenshot_path"]

                if args.sheet_only and row_pipeline_complete:
                    output_data["decision_reason"] = (
                        f"Sheet only: SPR data and {len(sheet_tiers)} collected Amazon "
                        "Business price run(s) were written to Google Sheets; Seller "
                        "Central was not changed."
                    )
                    output_data["update_status"] = "DRY_RUN_SKIPPED"

                # F. Write ALL row data in 1 SINGLE API Call!
                row["output_data"] = output_data
                try:
                    # In BuyBox and discounts only process, bot has no concern with cost or SPR metrics:
                    # cost is only read to calculate ROI%, never written or replaced!
                    cost_to_write = None
                    weight_to_write = None
                    if not args.buybox_discounts_only and not is_column_read_only("cost"):
                        cost_to_write = row.get("cost") or row.get("source_cost")
                    if not args.buybox_discounts_only and not is_column_read_only("weight"):
                        weight_to_write = row.get("weight_lbs")

                    sheets_writer.write_row_all_data(
                        row_idx=row_idx,
                        output_data=output_data,
                        stock_status=row.get("stock_status"),
                        original_stock_status=row.get("original_stock_status"),
                        weight_lbs=weight_to_write,
                        cost=cost_to_write,
                        tiers_data=sheet_tiers if 'sheet_tiers' in locals() else None,
                        expected_asin=asin,
                        expected_title=row.get("title"),
                    )
                    save_checkpoint(RUN_ID, row_idx)
                    logger.info(
                        "Row %s pipeline completed [%s] in 1 API call; moving to the next product.",
                        row_idx,
                        output_data.get("update_status", "COMPLETED"),
                    )
                except Exception as sheet_err:
                    logger.error(
                        f"Failed to write log results for row {row_idx} to Google Sheets: {sheet_err}"
                    )
                    save_checkpoint(RUN_ID, row_idx)
                    logger.info(
                        "Row %s pipeline completed (checkpoint saved); moving to the next product.",
                        row_idx,
                    )

            # Pass 1 completes. Automatically check for any Not Updated / Failed products and retry them (Pass 2 Retry)
            failed_rows = [
                r for r in worklist
                if r.get("output_data", {}).get("update_status") in ("FAILED", "Not Updated", "ERROR")
                and r.get("output_data", {}).get("decision") not in ("NOT_LISTED", "SKIP")
                and "No product found" not in str(r.get("output_data", {}).get("decision_reason", ""))
            ]

            if failed_rows:
                logger.info(
                    f"=== Pass 1 finished. Found {len(failed_rows)} product(s) that were Not Updated. "
                    f"Starting Automatic Pass 2 Retry on these products... ==="
                )
                for idx, row in enumerate(failed_rows):
                    row_idx = row["row_idx"]
                    asin = row["asin"]
                    multiplier = row["multiplier"]
                    current_sc_price = row["current_price"]

                    run_started_at = datetime.now()
                    output_data = dict(row.get("output_data", {}) or {})
                    output_data["bot_run_date"] = run_started_at.strftime("%Y-%m-%d")
                    output_data["bot_run_time"] = run_started_at.strftime("%I:%M:%S %p")
                    output_data["decision_reason"] = "[Pass 2 Retry] "
                    logger.info(f"--- [Pass 2 Retry] Row {row_idx} | ASIN: {asin} | Current SC Price: ${current_sc_price:.2f} ---")

                    try:
                        seller_inventory_qty = None
                        source_error = ""
                        if source_scraper:
                            item_number = row.get("item_number", "")
                            stock_result = source_scraper.check_stock(item_number)
                            if stock_result["status"] == "SUCCESS":
                                stock_plan = calculate_seller_quantity(
                                    stock_result["total_stock"], multiplier,
                                    minimum_source_units=settings.MIN_SOURCE_UNITS,
                                    safety_divisor=settings.INVENTORY_SAFETY_DIVISOR,
                                )
                                seller_inventory_qty = stock_plan["seller_quantity"]
                                if stock_plan["source_units"] >= settings.MIN_SOURCE_UNITS:
                                    financials = refresh_spr_financials(sheets_client, sheets_writer, row, stock_result, dry_run=dry_run)
                                    current_sc_price = financials["price"]

                        max_business_qty = business_quantity_limit(
                            row.get("weight_lbs", 0),
                            absolute_max=settings.MAX_QUANTITY_CHECK,
                        )
                        link = row.get("link", "")
                        scrape_res = scraper.scrape_asin_details(asin, link, max_quantity=max_business_qty)

                        if scrape_res["status"] == "SUCCESS":
                            scraped_price = scrape_res["price"]
                            b2b_tiers = scrape_res["b2b_tiers"]
                            observations = list(scrape_res.get("observations") or [])
                            if not observations:
                                observations = [{"qty": 1, "price": scraped_price, "seller": scrape_res.get("seller", "Amazon")}]
                                observations.extend({"qty": tier["qty"], "price": tier["price"], "seller": tier.get("seller", "Amazon")} for tier in b2b_tiers)

                            is_buybox_qty1 = False
                            has_mega_discounts = False
                            if observations:
                                first_obs = observations[0]
                                first_seller = str(first_obs.get("seller") or scrape_res.get("seller") or "")
                                if first_obs.get("qty", 1) == 1 and is_own_seller(first_seller):
                                    is_buybox_qty1 = True
                                for obs in observations:
                                    if obs.get("qty", 1) > 1 and is_own_seller(obs.get("seller", "")):
                                        has_mega_discounts = True
                                        break

                            is_unprofitable = bool(observations and not is_buybox_qty1 and not has_mega_discounts)
                            sync_sheet_stock_status(
                                sheets_writer,
                                row,
                                seller_inventory_qty if seller_inventory_qty is not None else 1,
                                is_buybox_qty1=is_buybox_qty1,
                                has_mega_discounts=has_mega_discounts,
                                is_unprofitable=is_unprofitable,
                            )

                            eligible_tiers = [{"qty": t["qty"], "price": t["price"]} for t in b2b_tiers if t.get("price")]
                            if updater:
                                up_res = updater.update_listing(
                                    asin,
                                    current_sc_price,
                                    qty=seller_inventory_qty,
                                    eligible_tiers=eligible_tiers,
                                    preserve_existing_discounts=(len(eligible_tiers) == 0),
                                    update_price=True,
                                    unit_cost=unit_cost,
                                    weight_lbs=weight,
                                    target_roi=getattr(settings, "TARGET_ROI", 2.0),
                                )
                                if up_res.get("status") == "SUCCESS":
                                    output_data["update_status"] = "SUCCESS"
                                    output_data["updated_result"] = "Updated"
                                    output_data["error_message"] = ""
                                    output_data["decision_reason"] += "Pass 2 retry succeeded."
                                    output_data["seller_central_price_after"] = up_res.get("price_after", current_sc_price)
                                else:
                                    output_data["update_status"] = "FAILED"
                                    output_data["updated_result"] = "Not Updated"
                                    output_data["decision_reason"] += f"Pass 2 retry failed: {up_res.get('error_msg')}"
                        else:
                            output_data["update_status"] = "FAILED"
                            output_data["updated_result"] = "Not Updated"
                            output_data["decision_reason"] += f"Pass 2 retry scrape failed: {scrape_res.get('error_msg')}"

                    except Exception as retry_exc:
                        logger.error(f"[Pass 2 Retry] Row {row_idx} failed: {retry_exc}")
                        output_data["update_status"] = "FAILED"
                        output_data["updated_result"] = "Not Updated"
                        output_data["decision_reason"] += f"Pass 2 retry error: {retry_exc}"

                    row["output_data"] = output_data
                    try:
                        cost_to_write = None
                        weight_to_write = None
                        if not args.buybox_discounts_only and not is_column_read_only("cost"):
                            cost_to_write = row.get("cost") or row.get("source_cost")
                        if not args.buybox_discounts_only and not is_column_read_only("weight"):
                            weight_to_write = row.get("weight_lbs")

                        sheets_writer.write_row_all_data(
                            row_idx=row_idx,
                            output_data=output_data,
                            stock_status=row.get("stock_status"),
                            original_stock_status=row.get("original_stock_status"),
                            weight_lbs=weight_to_write,
                            cost=cost_to_write,
                            expected_asin=asin,
                            expected_title=row.get("title"),
                        )
                        save_checkpoint(RUN_ID, row_idx)
                    except Exception:
                        pass

                    # Check if Seller Central or Amazon login prompt appeared
                    combined_err = (
                        str(output_data.get("error_message") or "")
                        + " "
                        + str(output_data.get("decision_reason") or "")
                    ).lower()
                    if any(
                        term in combined_err
                        for term in [
                            "seller central session expired",
                            "login session may have expired",
                            "login page",
                            "auth-portal",
                            "sign in required",
                            "signin required",
                        ]
                    ):
                        logger.critical(
                            "[CRITICAL] Seller Central or Amazon login prompt detected! Aborting loop mode immediately for safety."
                        )
                        login_required_abort = True
                        break

            if login_required_abort or not args.loop:
                break

    except KeyboardInterrupt:
        logger.warning("Interrupted by user. Cleaning up session...")
    finally:
        # Close browser sessions gracefully
        if scraper_session:
            try:
                scraper_session.stop()
            except Exception as e:
                logger.warning(f"Error stopping scraper session: {e}")
        if sc_session:
            try:
                sc_session.stop()
            except Exception as e:
                logger.warning(f"Error stopping Seller Central session: {e}")
        if source_session:
            try:
                source_session.stop()
            except Exception as e:
                logger.warning(f"Error stopping SPR stock extension session: {e}")
        logger.info(f"Repricer run {RUN_ID} complete.")

if __name__ == "__main__":
    sys.exit(main() or 0)
