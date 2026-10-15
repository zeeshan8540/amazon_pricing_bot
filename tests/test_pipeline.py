import unittest
from unittest.mock import MagicMock
import time

from core.pipeline.pipelined_worker import PipelinedSellerCentralWorker


class MockSheetsWriter:
    def __init__(self):
        self.written_rows = []
        self.written_results = []

    def write_row_results(self, row_idx, output_data):
        self.written_results.append((row_idx, output_data))

    def write_row_all_data(self, **kwargs):
        self.written_rows.append(kwargs)


class MockUpdater:
    def __init__(self):
        self.updates = []

    def update_listing(self, asin, price, **kwargs):
        self.updates.append((asin, price, kwargs))
        return {
            "status": "SUCCESS",
            "price_before": price,
            "price_after": price,
            "qty_after": kwargs.get("qty"),
            "error_msg": "",
        }


class TestPipelineWorker(unittest.TestCase):
    def setUp(self):
        self.sheets_writer = MockSheetsWriter()
        self.updater = MockUpdater()
        self.checkpoints = []

    def save_checkpoint(self, run_id, row_idx):
        self.checkpoints.append((run_id, row_idx))

    def test_pipeline_submits_and_drains(self):
        worker = PipelinedSellerCentralWorker(
            updater=self.updater,
            sc_driver=None,
            sc_session=None,
            sheets_writer=self.sheets_writer,
            dry_run=False,
            args=MagicMock(buybox_discounts_only=False, sheet_only=False),
            run_id="test_run",
            save_checkpoint_fn=self.save_checkpoint,
            is_column_read_only_fn=lambda x: False,
            seller_product_not_found_fn=lambda x: False,
            mark_seller_product_not_listed_fn=MagicMock(),
            queue_size=2,
        )

        task1 = {
            "row": {"row_idx": 2, "asin": "B011111111", "current_price": 25.0},
            "row_idx": 2,
            "asin": "B011111111",
            "current_sc_price": 25.0,
            "output_data": {},
            "decision": "UPDATE",
            "price_to_push": 24.50, # Price changed! Needs update
            "b2b_results": [],
            "sheet_sync_ok": True,
            "unit_cost": 15.0,
            "weight": 1.0,
        }

        task2 = {
            "row": {"row_idx": 3, "asin": "B022222222", "current_price": 40.0},
            "row_idx": 3,
            "asin": "B022222222",
            "current_sc_price": 40.0,
            "output_data": {},
            "decision": "UPDATE",
            "price_to_push": 40.00, # Price IDENTICAL -> Smart Skip!
            "b2b_results": [],
            "sheet_sync_ok": True,
            "unit_cost": 25.0,
            "weight": 1.0,
        }

        worker.submit(task1)
        worker.submit(task2)
        worker.drain()
        worker.stop()

        # Task 1 changed price -> updater.update_listing called
        self.assertEqual(len(self.updater.updates), 1)
        self.assertEqual(self.updater.updates[0][0], "B011111111")
        self.assertEqual(self.updater.updates[0][1], 24.50)

        # Both tasks logged to sheets
        self.assertEqual(len(self.sheets_writer.written_rows), 2)
        # Checkpoints saved for row 2 and row 3
        self.assertEqual(self.checkpoints, [("test_run", 2), ("test_run", 3)])

        # Task 2 triggered Smart Skip
        self.assertEqual(task2["output_data"]["update_status"], "NO_CHANGE")
        self.assertIn("already matches", task2["output_data"]["decision_reason"])


if __name__ == "__main__":
    unittest.main()
