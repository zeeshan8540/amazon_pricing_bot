import json
import tempfile
import threading
import time
import unittest
from pathlib import Path

from core.browser.seller_native_bridge import SellerCentralNativeBridgeSession


class SellerNativeBridgeTests(unittest.TestCase):
    def test_native_file_round_trip(self):
        with tempfile.TemporaryDirectory() as directory:
            state_dir = Path(directory)
            bridge = SellerCentralNativeBridgeSession(
                state_dir=state_dir, timeout=5
            ).start()

            def fake_native_host():
                deadline = time.monotonic() + 3
                while time.monotonic() < deadline:
                    if bridge.job_path.is_file():
                        job = json.loads(bridge.job_path.read_text(encoding="utf-8"))
                        bridge._atomic_json(
                            bridge.result_path,
                            {
                                "id": job["id"],
                                "result": {
                                    "status": "SUCCESS",
                                    "price_after": job["price"],
                                },
                            },
                        )
                        return
                    time.sleep(0.02)

            worker = threading.Thread(target=fake_native_host)
            worker.start()
            try:
                result = bridge.submit_update(
                    "B012345678",
                    21.5,
                    qty=67,
                    tiers=[{"qty": 5, "price": 20.0}],
                )
                self.assertEqual(result["status"], "SUCCESS")
                self.assertEqual(result["price_after"], 21.5)
            finally:
                worker.join(timeout=2)
                bridge.stop()

    def test_inventory_file_round_trip(self):
        with tempfile.TemporaryDirectory() as directory:
            bridge = SellerCentralNativeBridgeSession(
                state_dir=Path(directory), timeout=5
            ).start()

            def fake_native_host():
                deadline = time.monotonic() + 3
                while time.monotonic() < deadline:
                    if bridge.job_path.is_file():
                        job = json.loads(bridge.job_path.read_text(encoding="utf-8"))
                        bridge._atomic_json(bridge.result_path, {
                            "id": job["id"],
                            "result": {"status": "SUCCESS", "qty_after": job["quantity"]},
                        })
                        return
                    time.sleep(0.02)

            worker = threading.Thread(target=fake_native_host)
            worker.start()
            try:
                result = bridge.submit_inventory_update("B012345678", 67)
                self.assertEqual(result["status"], "SUCCESS")
                self.assertEqual(result["qty_after"], 67)
            finally:
                worker.join(timeout=2)
                bridge.stop()


if __name__ == "__main__":
    unittest.main()
