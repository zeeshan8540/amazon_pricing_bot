import json
import threading
import unittest
from urllib.request import Request, urlopen

from core.browser.extension_bridge import ExtensionBridgeSession


class ExtensionBridgeTests(unittest.TestCase):
    def setUp(self):
        self.bridge = ExtensionBridgeSession(port=0, timeout=5).start()
        self.base = f"http://127.0.0.1:{self.bridge.port}"

    def tearDown(self):
        self.bridge.stop()

    def test_job_round_trip(self):
        output = {}

        def submit():
            output["result"] = self.bridge.submit_scrape(
                "B012345678",
                "https://www.amazon.com/dp/B012345678",
                max_quantity=7,
            )

        thread = threading.Thread(target=submit)
        thread.start()

        with urlopen(f"{self.base}/job", timeout=2) as response:
            job = json.load(response)
        self.assertEqual(job["max_quantity"], 7)
        payload = json.dumps({
            "id": job["id"],
            "result": {"status": "SUCCESS", "price": 12.99},
        }).encode("utf-8")
        request = Request(
            f"{self.base}/result",
            data=payload,
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urlopen(request, timeout=2) as response:
            self.assertEqual(response.status, 200)

        thread.join(timeout=2)
        self.assertFalse(thread.is_alive())
        self.assertEqual(output["result"]["price"], 12.99)

    def test_source_stock_round_trip(self):
        output = {}

        thread = threading.Thread(
            target=lambda: output.update(
                result=self.bridge.submit_source_stock("HAM104604")
            )
        )
        thread.start()
        with urlopen(f"{self.base}/job", timeout=2) as response:
            job = json.load(response)
        self.assertEqual(job["type"], "SCRAPE_SPR_STOCK")
        self.assertEqual(job["item_number"], "HAM104604")
        payload = json.dumps({
            "id": job["id"],
            "result": {"status": "SUCCESS", "total_stock": 808},
        }).encode("utf-8")
        request = Request(
            f"{self.base}/result", data=payload,
            headers={"Content-Type": "application/json"}, method="POST",
        )
        with urlopen(request, timeout=2):
            pass
        thread.join(timeout=2)
        self.assertEqual(output["result"]["total_stock"], 808)


if __name__ == "__main__":
    unittest.main()
