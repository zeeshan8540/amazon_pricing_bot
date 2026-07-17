import os
import sys
import time
import argparse
import logging
from datetime import datetime
import json

from config.settings import settings
from config.constants import START_WRITE_COL, END_WRITE_COL
from core.sheets.sheets_client import SheetsClient
from core.sheets.writer import SheetsWriter
from core.browser.gologin_session import GoLoginSession
from core.browser.chrome_profile import ChromeProfileSession
from core.scraper.business_prime import BusinessPrimeScraper
from core.browser.extension_bridge import ExtensionBridgeSession
from core.scraper.business_prime_extension import BusinessPrimeExtensionScraper
from core.scraper.spr_stock_extension import SprStockExtensionScraper
from core.inventory.stock_rules import calculate_seller_quantity
from core.browser.seller_extension_bridge import SellerCentralExtensionBridgeSession
from core.browser.seller_native_bridge import SellerCentralNativeBridgeSession
from core.seller_central.extension_updater import SellerCentralExtensionUpdater
from core.pricing.rules_engine import evaluate_pricing_decision
from core.pricing.roi_price_solver import find_minimum_price_for_roi
from core.pricing.quantity_runs import (
    choose_roi_candidate,
    group_quantity_observations,
    is_own_seller,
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
    return parser.parse_args()


def run_seller_only(worklist, sheets_client, dry_run=False):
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
            row_idx = row["row_idx"]
            asin = row["asin"]
            current_price = row["current_price"]
            sheet_tiers = sheets_client.read_written_offer_tiers(row_idx)
            eligible = [
                tier
                for tier in sheet_tiers
                if tier.get("qty", 0) > 1
                and tier.get("roi_pct", float("-inf")) >= settings.TARGET_ROI
            ][:5]
            preserve_existing = any(
                is_own_seller(tier.get("desc", "")) for tier in sheet_tiers
            )

            if not eligible and not preserve_existing:
                logger.error(
                    "Seller-only row %s was not sent: AI:BB has no profitable "
                    "quantity discounts to apply.",
                    row_idx,
                )
                failed = True
                continue

            tiers_to_apply = list(eligible)
            if preserve_existing:
                tiers_to_apply.append({"preserve_existing_discounts": True})

            logger.info(
                "Seller-only row %s: keeping Standard Price at $%.2f and "
                "applying %s sheet discount(s) to %s%s.",
                row_idx,
                current_price,
                len(eligible),
                asin,
                " (existing discounts preserved)" if preserve_existing else "",
            )
            result = updater.update_listing(
                asin,
                current_price,
                tiers_to_apply=tiers_to_apply,
            )
            if result.get("status") not in ("SUCCESS", "DRY_RUN_SKIPPED"):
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


def sync_sheet_stock_status(sheets_writer, row, seller_quantity):
    """Mirror a verified FBM quantity into the sheet's column-I status."""
    current = " ".join(
        str(row.get("stock_status", "")).replace("_", " ").replace("-", " ").casefold().split()
    )
    if seller_quantity == 0:
        if current != "out of stock":
            sheets_writer.write_stock_status(row["row_idx"], "out of stock")
            row["stock_status"] = "out of stock"
    elif current in {"out of stock", "low stock"}:
        sheets_writer.write_stock_status(row["row_idx"], "")
        row["stock_status"] = ""


def refresh_spr_financials(sheets_client, sheets_writer, row, stock, dry_run=False):
    """Write SPR pack metrics and raise N only enough to reach 2% in U."""
    multiplier = row["multiplier"]
    weight_lbs = round(stock["weight_lbs"] * multiplier, 4)
    cost = round(stock["unit_price"] * multiplier, 2)
    current_price = float(row["current_price"])
    if dry_run:
        logger.info(
            "[DRY RUN] Would write row %s M=%.4f LB and R=$%.2f; "
            "column-N price goal would be evaluated from column U.",
            row["row_idx"], weight_lbs, cost,
        )
        return {"price": current_price, "price_changed": False, "weight_lbs": weight_lbs, "cost": cost}

    sheets_writer.write_source_metrics(row["row_idx"], weight_lbs, cost)
    time.sleep(2.5)
    current_roi = sheets_client.read_base_roi(row["row_idx"])
    if current_roi >= 2.0:
        logger.info(
            "Row %s column U ROI is %.4f%%; column N remains $%.2f.",
            row["row_idx"], current_roi, current_price,
        )
        return {"price": current_price, "price_changed": False, "roi_pct": current_roi, "weight_lbs": weight_lbs, "cost": cost}

    def evaluate(candidate_price):
        sheets_writer.write_base_price(row["row_idx"], candidate_price)
        time.sleep(2.5)
        return sheets_client.read_base_roi(row["row_idx"])

    try:
        solved = find_minimum_price_for_roi(
            current_price, current_roi, evaluate, target_roi=2.0
        )
        sheets_writer.write_base_price(row["row_idx"], solved["price"])
        time.sleep(2.5)
        verified_roi = sheets_client.read_base_roi(row["row_idx"])
        if verified_roi < 2.0:
            raise RuntimeError(
                f"Column U verification remained below 2% ({verified_roi:.4f}%)"
            )
    except Exception:
        sheets_writer.write_base_price(row["row_idx"], current_price)
        raise

    row["current_price"] = solved["price"]
    logger.info(
        "Row %s base price raised from $%.2f to $%.2f; column U ROI=%.4f%%.",
        row["row_idx"], current_price, solved["price"], verified_roi,
    )
    return {
        "price": solved["price"], "price_changed": True,
        "roi_pct": verified_roi, "weight_lbs": weight_lbs, "cost": cost,
    }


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
            row_idx = row["row_idx"]
            asin = row["asin"]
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
            try:
                financials = refresh_spr_financials(
                    sheets_client, sheets_writer, row, stock, dry_run=dry_run
                )
            except Exception as exc:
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
                    "[DRY RUN] Would update Seller Central %s FBM inventory to %s.",
                    asin,
                    quantity,
                )
                continue

            try:
                result = seller_bridge.submit_inventory_update(asin, quantity)
            except Exception as exc:
                failed = True
                logger.error("SPR-sync row %s update failed: %s", row_idx, exc)
                continue
            if result.get("status") != "SUCCESS":
                failed = True
                logger.error(
                    "SPR-sync row %s update failed: %s",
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
                if financials["price_changed"]:
                    price_result = price_updater.update_listing(
                        asin,
                        financials["price"],
                        tiers_to_apply=[{"preserve_existing_discounts": True}],
                    )
                    if price_result.get("status") != "SUCCESS":
                        failed = True
                        logger.error(
                            "SPR-sync row %s inventory succeeded, but base/business "
                            "price update failed: %s",
                            row_idx,
                            price_result.get("error_msg") or price_result.get("status"),
                        )
                        continue
                    logger.info(
                        "SPR-sync row %s updated Standard and Business Price to $%.2f "
                        "without changing existing discounts.",
                        row_idx,
                        financials["price"],
                    )
        return 1 if failed else 0
    finally:
        source_bridge.stop()
        seller_bridge.stop()

def main():
    args = parse_args()
    if args.seller_only and args.spr_sync:
        logger.error("Use either --seller-only or --spr-sync, not both.")
        return 2
    
    # Resolve dry-run setting
    dry_run = True if args.dry_run else settings.DRY_RUN
    logger.info(f"Starting repricer bot run: {RUN_ID} (Dry-Run: {dry_run})")

    try:
        settings.validate(dry_run=dry_run)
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

    # Fetch worklist from Google Sheet starting from start_row
    try:
        worklist = sheets_client.get_worklist(
            limit=args.limit,
            start_row=start_row,
            skip_stock_statuses=not args.spr_sync,
        )
        if not worklist:
            logger.info("No rows to process. Exiting.")
            return 0
    except Exception as e:
        logger.critical(f"Failed to fetch worklist from Google Sheets: {e}. Aborting run.")
        return 1

    if args.seller_only:
        logger.info("Seller-only mode: skipping Business Prime scraping.")
        return run_seller_only(worklist, sheets_client, dry_run=dry_run)
    if args.spr_sync:
        logger.info(
            "SPR-sync mode: synchronizing source stock, cost, weight, ROI price, "
            "and Seller Central values without checking Business Prime discounts."
        )
        return run_spr_sync(
            worklist, sheets_client, sheets_writer, dry_run=dry_run
        )

    # 2. Connect to Browser Sessions
    scraper_session = None
    source_session = None
    sc_session = None
    try:
        source_scraper = None
        if settings.SOURCE_STOCK_ENABLED:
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
        if settings.SELLER_CENTRAL_MODE == "extension":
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
            dry_run=dry_run,
        )
    else:
        updater = SellerCentralUpdater(dry_run=dry_run)

    # 4. Processing Loop
    try:
        for idx, row in enumerate(worklist):
            row_idx = row["row_idx"]
            asin = row["asin"]
            multiplier = row["multiplier"]
            current_sc_price = row["current_price"]
            row_pipeline_complete = False

            from datetime import timezone
            output_data = {
                "bot_last_run_ts": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
                "bot_run_id": RUN_ID,
                "dry_run_flag": dry_run,
                "notes": ""
            }
            
            logger.info(f"--- Processing row {row_idx} | ASIN: {asin} | Current SC Price: ${current_sc_price:.2f} | Multiplier: x{multiplier} ---")

            seller_inventory_qty = None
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
                    stock_plan = calculate_seller_quantity(
                        stock_result["total_stock"], multiplier
                    )
                    seller_inventory_qty = stock_plan["seller_quantity"]
                    output_data["notes"] = (
                        f"SPR {item_number}: total={stock_plan['total_stock']}; "
                        f"after x{multiplier}={stock_plan['source_units']}; "
                        f"Seller Central FBM={seller_inventory_qty}"
                    )
                    logger.info(
                        "SPR stock plan for row %s: total=%s / x%s = %s; FBM quantity=%s.",
                        row_idx,
                        stock_plan["total_stock"],
                        multiplier,
                        stock_plan["source_units"],
                        seller_inventory_qty,
                    )

            if source_error:
                scrape_res = {
                    "status": "FAILED",
                    "error_msg": f"SPR stock check failed: {source_error}",
                    "screenshot_path": "",
                }
            else:
                # Scrape details from Amazon Business Prime using link parameter.
                logger.info("Row %s phase 2/4: checking Business Prime discounts...", row_idx)
                link = row.get("link", "")
                scrape_res = scraper.scrape_asin_details(asin, link)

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
                quantity_groups = group_quantity_observations(
                    observations,
                    scan_complete=bool(scrape_res.get("scan_complete")),
                )

                output_data["scraped_price"] = scraped_price
                output_data["scraped_qty_tier_1..n"] = json.dumps(observations)

                # B. For each constant-price run, test no more than five
                # consecutive quantities. Stop ROI checks as soon as the first
                # quantity reaches the configured target. Mega Mercato offers
                # are recorded but never undercut or sent through ROI formulas.
                evaluation_cache = {}

                def evaluate_observation(observation, desc):
                    qty = observation["qty"]
                    competitor_price = observation["price"]
                    seller = observation.get("seller", "Amazon")
                    if is_own_seller(seller):
                        return {
                            "qty": qty,
                            "price": competitor_price,
                            "roi_pct": "",
                            "margin_pct": "",
                            "desc": desc,
                            "seller": seller,
                            "own_seller": True,
                        }
                    cache_key = (qty, round(competitor_price, 2), seller.casefold())
                    if cache_key in evaluation_cache:
                        cached = dict(evaluation_cache[cache_key])
                        cached["desc"] = desc
                        return cached
                    target_price = round(competitor_price - 0.10, 2)
                    try:
                        sheets_writer.write_pricing_inputs(row_idx, qty, target_price)
                        logger.info(
                            f"Checking ROI for Qty={qty}, competitor={competitor_price:.2f}, "
                            f"target={target_price:.2f}. Waiting 2.5 seconds..."
                        )
                        time.sleep(2.5)
                        recalc = sheets_client.read_recalculated_row_metrics(row_idx)
                        evaluated = {
                            "qty": qty,
                            "price": target_price,
                            "roi_pct": recalc["roi_pct"],
                            "margin_pct": recalc["margin_pct"],
                            "desc": desc,
                            "seller": seller,
                            "own_seller": False,
                        }
                        logger.info(
                            f"Recalculated ROI for Qty {qty}: {recalc['roi_pct']:.2f}%"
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
                            "own_seller": False,
                        }
                    evaluation_cache[cache_key] = dict(evaluated)
                    return evaluated

                selected_runs = []
                base_result = None
                for group_index, group in enumerate(quantity_groups):
                    if is_own_seller(group["seller"]):
                        selected = evaluate_observation(
                            group["observations"][0], group["desc"]
                        )
                    else:
                        evaluated_run = []
                        for observation in group["observations"][:5]:
                            evaluated = evaluate_observation(observation, group["desc"])
                            evaluated_run.append(evaluated)
                            if (
                                isinstance(evaluated.get("roi_pct"), (int, float))
                                and evaluated["roi_pct"] >= settings.TARGET_ROI
                            ):
                                break
                        selected = choose_roi_candidate(
                            evaluated_run, settings.TARGET_ROI
                        )
                    if group_index == 0:
                        # Standard price is always decided from quantity 1,
                        # never from a later profitable bulk quantity.
                        base_result = evaluate_observation(
                            group["observations"][0], group["desc"]
                        )
                        # If the same price only becomes profitable at qty > 1,
                        # that candidate is a valid quantity discount.
                        if selected:
                            selected_runs.append(selected)
                    elif selected:
                        selected_runs.append(selected)

                # C. AI:BB contains at most five selected price runs. Every
                # description includes its seller and terminal constant runs use ++.
                sheet_tiers = []
                sheet_sync_ok = False
                try:
                    logger.info(
                        "Row %s phase 3/4: writing collected discounts to Google Sheets...",
                        row_idx,
                    )
                    sheets_writer.write_b2b_tiers(row_idx, selected_runs[:5])
                    sheet_tiers = sheets_client.read_written_offer_tiers(row_idx)
                    sheet_sync_ok = True
                except Exception as sheet_tier_error:
                    logger.error(
                        "Failed to persist/read collected offers in Google Sheets: "
                        f"{sheet_tier_error}"
                    )

                profitable_b2b_results = [
                    tier for tier in sheet_tiers
                    if tier["qty"] > 1 and tier["roi_pct"] >= settings.TARGET_ROI
                ][:5]
                preserve_existing_discounts = any(
                    is_own_seller(tier.get("desc", "")) for tier in sheet_tiers
                )
                b2b_results = list(profitable_b2b_results)
                if preserve_existing_discounts:
                    b2b_results.append({"preserve_existing_discounts": True})
                    logger.info(
                        "Mega Mercato is present in a recorded price run; existing "
                        "Seller Central quantity discounts will not be deleted or rewritten."
                    )

                # D. Restore and read back X:Y for quantity 1. This persisted
                # sheet value is the only candidate allowed to change Standard Price.
                base_sheet_input = None
                if base_result and not base_result.get("own_seller"):
                    try:
                        sheets_writer.write_pricing_inputs(
                            row_idx, 1, base_result["price"]
                        )
                        time.sleep(1.0)
                        base_sheet_input = sheets_client.read_pricing_inputs(row_idx)
                    except Exception as restore_err:
                        logger.error(f"Failed to restore/read quantity 1 inputs: {restore_err}")

                # E. Decide Standard Price from quantity 1. Profitable bulk
                # tiers may still be applied while leaving Standard Price unchanged.
                if base_result and base_result.get("own_seller"):
                    first_roi = 0.0
                    sheet_margin = 0.0
                    decision = "SKIP"
                    reason = (
                        f"Quantity 1 Buy Box is {base_result['seller']} (our account); "
                        "Standard Price will not be decreased."
                    )
                    price_to_push = current_sc_price
                    output_data["computed_cost_total"] = ""
                    output_data["computed_margin_pct"] = ""
                    output_data["computed_roi_pct"] = ""
                elif (
                    base_result
                    and base_sheet_input
                    and base_sheet_input["qty"] == 1
                    and base_sheet_input["price"] > 0
                ):
                    first_roi = base_result["roi_pct"] if isinstance(base_result["roi_pct"], (int, float)) else 0.0
                    sheet_margin = base_result["margin_pct"] if isinstance(base_result["margin_pct"], (int, float)) else 0.0
                    first_target = base_sheet_input["price"]
                    output_data["computed_cost_total"] = round(first_target * multiplier, 2)
                    output_data["computed_margin_pct"] = sheet_margin / 100.0
                    output_data["computed_roi_pct"] = first_roi / 100.0
                    decision, reason, price_to_push = evaluate_pricing_decision(
                        scraped_price, current_sc_price, first_roi, sheet_margin, first_target
                    )
                else:
                    decision = "FLAG_FOR_REVIEW"
                    reason = "Quantity 1 candidate was not safely persisted and read back from X:Y"
                    price_to_push = current_sc_price
                    output_data["computed_cost_total"] = ""
                    output_data["computed_margin_pct"] = ""
                    output_data["computed_roi_pct"] = ""

                if (
                    decision != "UPDATE"
                    and profitable_b2b_results
                    and not preserve_existing_discounts
                ):
                    decision = "UPDATE"
                    price_to_push = current_sc_price
                    reason = (
                        f"Keep Standard Price at ${current_sc_price:.2f}; apply "
                        f"{len(profitable_b2b_results)} profitable quantity discount(s) "
                        "read back from the sheet."
                    )

                if decision == "UPDATE" and preserve_existing_discounts:
                    reason += (
                        " Mega Mercato owns a recorded quantity run, so all existing "
                        "Seller Central discounts will be preserved unchanged."
                    )

                logger.info(
                    "Pricing decision for %s: %s — %s", asin, decision, reason
                )

                output_data["decision"] = decision
                output_data["decision_reason"] = reason
                output_data["seller_central_price_before"] = current_sc_price

                inventory_ok = True
                inventory_result = None
                if seller_inventory_qty is not None:
                    logger.info(
                        "Row %s phase 4/4: setting Seller Central FBM inventory to %s...",
                        row_idx,
                        seller_inventory_qty,
                    )
                    if dry_run:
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
                    if inventory_ok and not dry_run:
                        try:
                            sync_sheet_stock_status(
                                sheets_writer,
                                row,
                                int(output_data["seller_central_qty_after"]),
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
                    output_data["update_status"] = "FAILED"
                    output_data["error_message"] = str(
                        inventory_result.get("error_msg") or "FBM inventory update failed"
                    )
                    row_pipeline_complete = False
                elif decision == "UPDATE":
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
                        logger.info(
                            "Row %s phase 4/4: applying verified sheet discounts in Seller Central...",
                            row_idx,
                        )
                        update_res = updater.update_listing(
                            asin, price_to_push, driver=sc_driver, tiers_to_apply=b2b_results
                        )
                    output_data["seller_central_price_after"] = update_res["price_after"]
                    if seller_inventory_qty is None:
                        output_data["seller_central_qty_after"] = update_res["qty_after"]
                    output_data["update_status"] = update_res["status"]
                    output_data["error_message"] = update_res["error_msg"]
                    row_pipeline_complete = update_res["status"] in (
                        "SUCCESS", "DRY_RUN_SKIPPED", "QUEUED_FLAT_FILE"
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

            # F. Write log results back to the configured bot log range.
            try:
                sheets_writer.write_row_results(row_idx, output_data)
            except Exception as sheet_err:
                logger.error(f"Failed to write log results for row {row_idx} to Google Sheets: {sheet_err}")
                logger.error(
                    "Checkpoint was not advanced; --resume will retry this row."
                )
                break
            else:
                # Only checkpoint a row after its audit result is durable.
                if row_pipeline_complete:
                    save_checkpoint(RUN_ID, row_idx)
                    logger.info(
                        "Row %s pipeline completed; moving to the next product.",
                        row_idx,
                    )
                else:
                    logger.error(
                        "Row %s pipeline did not complete. Stopping before the next "
                        "product so this row can be retried safely.",
                        row_idx,
                    )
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
