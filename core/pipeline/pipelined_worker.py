"""
Pipelined Producer-Consumer Worker for Amazon Repricer.
Decouples Amazon Business Prime scraping from Seller Central updates and Google Sheets logging.
"""

import logging
import queue
import threading
from typing import Any, Dict, Optional

logger = logging.getLogger("bot.pipeline")


class PipelinedSellerCentralWorker:
    """Background worker that consumes scraped pricing tasks and executes Seller Central updates + sheet writes."""

    def __init__(
        self,
        updater: Any,
        sc_driver: Any,
        sc_session: Any,
        sheets_writer: Any,
        dry_run: bool,
        args: Any,
        run_id: str,
        save_checkpoint_fn: Any,
        is_column_read_only_fn: Any,
        seller_product_not_found_fn: Any,
        mark_seller_product_not_listed_fn: Any,
        queue_size: int = 1,
    ):
        self.updater = updater
        self.sc_driver = sc_driver
        self.sc_session = sc_session
        self.sheets_writer = sheets_writer
        self.dry_run = dry_run
        self.args = args
        self.run_id = run_id
        self.save_checkpoint_fn = save_checkpoint_fn
        self.is_column_read_only_fn = is_column_read_only_fn
        self.seller_product_not_found_fn = seller_product_not_found_fn
        self.mark_seller_product_not_listed_fn = mark_seller_product_not_listed_fn

        self.queue = queue.Queue(maxsize=queue_size)
        self.abort_event = threading.Event()
        self.thread = threading.Thread(
            target=self._worker_loop, daemon=True, name="SellerCentralPipelineWorker"
        )
        self.thread.start()
        logger.info("Parallel Pipelining Worker started (queue_size=%d).", queue_size)

    def submit(self, task: Dict[str, Any]) -> bool:
        """Submit a task to the pipeline. Blocks automatically if Seller Central is currently busy."""
        if self.abort_event.is_set():
            return False
        self.queue.put(task)
        return True

    def drain(self):
        """Wait until all queued tasks are fully processed and logged to Google Sheets."""
        self.queue.join()

    def stop(self):
        """Signal worker to stop and wait for thread termination."""
        self.abort_event.set()
        try:
            self.queue.put_nowait(None)
        except (queue.Full, Exception):
            pass
        self.thread.join(timeout=5.0)

    def _worker_loop(self):
        while not self.abort_event.is_set():
            try:
                task = self.queue.get(timeout=0.5)
            except queue.Empty:
                continue

            if task is None:
                self.queue.task_done()
                break

            try:
                self._process_task(task)
            except Exception as exc:
                logger.error(
                    "Pipeline worker error on row %s (ASIN %s): %s",
                    task.get("row_idx"),
                    task.get("asin"),
                    exc,
                    exc_info=True,
                )
            finally:
                self.queue.task_done()

    def _process_task(self, task: Dict[str, Any]):
        row = task["row"]
        row_idx = task["row_idx"]
        asin = task["asin"]
        current_sc_price = float(task.get("current_sc_price", 0.0) or 0.0)
        output_data = task["output_data"]

        # Case 1: Restricted row / pre-scrape skip
        if task.get("is_restricted"):
            try:
                self.sheets_writer.write_row_results(row_idx, output_data)
            except Exception as sheet_err:
                logger.error("Failed to write restricted-row status for row %s: %s", row_idx, sheet_err)
            self.save_checkpoint_fn(self.run_id, row_idx)
            return

        # Case 2: Scrape failed
        if task.get("scrape_failed"):
            self._write_final_row(task)
            return

        # Case 3: Normal evaluation ready for Seller Central & Sheets
        decision = task.get("decision")
        price_to_push = float(task.get("price_to_push", current_sc_price) or current_sc_price)
        b2b_results = task.get("b2b_results", [])
        sheet_sync_ok = task.get("sheet_sync_ok", True)
        combined_seller_update = task.get("combined_seller_update", False)
        seller_inventory_qty = task.get("seller_inventory_qty")
        inventory_ok = task.get("inventory_ok", True)
        inventory_result = task.get("inventory_result")
        dry_run = self.dry_run
        args = self.args

        # Determine whether Seller Central update is needed
        should_update_price = bool(task.get("update_price", (decision == "UPDATE" and not str(task.get("reason", "")).startswith("Keep Standard Price"))))
        has_tier_mutations = bool(b2b_results) or bool(task.get("unprofitable_mega_discount_seen"))
        has_inventory_mutation = (seller_inventory_qty is not None and combined_seller_update)

        needs_seller_update = should_update_price or has_tier_mutations or has_inventory_mutation

        if not inventory_ok:
            output_data["seller_central_price_after"] = current_sc_price
            if self.seller_product_not_found_fn(inventory_result):
                self.mark_seller_product_not_listed_fn(self.sheets_writer, row)
                output_data["decision"] = "NOT_LISTED"
                output_data["decision_reason"] = "No product found"
                output_data["update_status"] = "NOT_LISTED"
                output_data["updated_result"] = "Not Updated"
                output_data["error_message"] = "No product found"
            else:
                output_data["update_status"] = "FAILED"
                output_data["updated_result"] = "Not Updated"
                output_data["error_message"] = str(
                    inventory_result.get("error_msg") if isinstance(inventory_result, dict) else "FBM inventory update failed"
                )
                output_data["decision_reason"] = f"Seller Central inventory update failed: {output_data['error_message']}"
                logger.error("Row %s Seller Central inventory update failed: %s", row_idx, output_data["error_message"])
        elif not needs_seller_update:
            logger.info("Row %s (%s): Standard Price, discounts, and inventory unchanged; skipping Seller Central update.", row_idx, asin)
            output_data["seller_central_price_after"] = current_sc_price
            output_data["update_status"] = "DRY_RUN_SKIPPED" if dry_run else ("SUCCESS" if inventory_result else "NO_CHANGE")
            output_data["updated_result"] = "Updated"
            output_data["error_message"] = ""
        elif decision in ("UPDATE", "SKIP"):
            if not sheet_sync_ok:
                update_res = {
                    "status": "FAILED",
                    "price_after": current_sc_price,
                    "qty_after": None,
                    "error_msg": "Seller Central update was not attempted because collected discounts were not safely written",
                }
            elif args.sheet_only:
                logger.info("Sheet-only row %s: skipping Seller Central update.", row_idx)
                update_res = {
                    "status": "DRY_RUN_SKIPPED",
                    "price_before": current_sc_price,
                    "price_after": current_sc_price,
                    "qty_after": seller_inventory_qty,
                    "error_msg": "",
                }
            else:
                if combined_seller_update:
                    logger.info("Row %s phase 4/4: updating FBM quantity, Price, and discounts in Seller Central...", row_idx)
                else:
                    logger.info("Row %s phase 4/4: applying Standard/Business Price and discounts in Seller Central...", row_idx)
                update_res = self.updater.update_listing(
                    asin,
                    price_to_push,
                    qty=seller_inventory_qty if combined_seller_update else None,
                    driver=self.sc_driver,
                    tiers_to_apply=b2b_results,
                    update_price=should_update_price,
                    unit_cost=task.get("unit_cost"),
                    weight_lbs=task.get("weight"),
                    target_roi=task.get("target_roi", 2.0),
                    can_get_buybox=task.get("can_get_buybox", False),
                    undercut_price=task.get("undercut_price"),
                    floor_price=task.get("floor_price"),
                    competitor_price=task.get("competitor_price"),
                )

            if combined_seller_update:
                output_data["seller_central_qty_after"] = update_res.get("qty_after", seller_inventory_qty)

            if self.seller_product_not_found_fn(update_res):
                self.mark_seller_product_not_listed_fn(self.sheets_writer, row)
                output_data["decision"] = "NOT_LISTED"
                output_data["decision_reason"] = "No product found"
                output_data["seller_central_price_after"] = current_sc_price
                output_data["seller_central_qty_after"] = None
                output_data["update_status"] = "NOT_LISTED"
                output_data["updated_result"] = "Not Updated"
                output_data["error_message"] = "No product found"
            else:
                output_data["seller_central_price_after"] = update_res["price_after"]
                if seller_inventory_qty is None:
                    output_data["seller_central_qty_after"] = update_res.get("qty_after")
                output_data["update_status"] = update_res["status"]
                output_data["error_message"] = update_res["error_msg"]
                if update_res["status"] not in ("SUCCESS", "DRY_RUN_SKIPPED", "QUEUED_FLAT_FILE", "NO_CHANGE"):
                    output_data["updated_result"] = "Not Updated"
                    output_data["decision_reason"] = f"Seller Central update failed: {update_res.get('error_msg') or update_res.get('status')}"
                    logger.error("Row %s Seller Central update failed [%s]: %s", row_idx, update_res.get("status"), update_res.get("error_msg"))
                else:
                    output_data["updated_result"] = "Updated"
        else:
            # SKIP and review decisions
            output_data["seller_central_price_after"] = current_sc_price
            output_data["update_status"] = "DRY_RUN_SKIPPED" if dry_run else ("SUCCESS" if inventory_result else "NO_CHANGE")
            output_data["updated_result"] = "Updated"
            output_data["error_message"] = ""

        self._write_final_row(task)

    def _write_final_row(self, task: Dict[str, Any]):
        row = task["row"]
        row_idx = task["row_idx"]
        asin = task["asin"]
        output_data = task["output_data"]
        row["output_data"] = output_data

        cost_to_write = None
        weight_to_write = None
        if not self.args.buybox_discounts_only and not self.is_column_read_only_fn("cost"):
            cost_to_write = row.get("cost") or row.get("source_cost")
        if not self.args.buybox_discounts_only and not self.is_column_read_only_fn("weight"):
            weight_to_write = row.get("weight_lbs")

        try:
            self.sheets_writer.write_row_all_data(
                row_idx=row_idx,
                output_data=output_data,
                stock_status=row.get("stock_status"),
                original_stock_status=row.get("original_stock_status"),
                weight_lbs=weight_to_write,
                cost=cost_to_write,
                tiers_data=task.get("sheet_tiers"),
                expected_asin=asin,
                expected_title=row.get("title"),
            )
            self.save_checkpoint_fn(self.run_id, row_idx)
            logger.info(
                "Row %s pipeline completed [%s] in 1 API call; logged to Google Sheets.",
                row_idx, output_data.get("update_status", "COMPLETED"),
            )
        except Exception as sheet_err:
            logger.error("Failed to write log results for row %s to Google Sheets: %s", row_idx, sheet_err)
            self.save_checkpoint_fn(self.run_id, row_idx)
