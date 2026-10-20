import unittest
from unittest.mock import patch
from gspread.exceptions import APIError
from requests import Response
from core.sheets.column_map import row_to_input_data, output_data_to_row_updates, parse_multiplier
from core.sheets.writer import SheetsWriter
from core.sheets.sheets_client import QuotaRetryHTTPClient
from gspread.http_client import HTTPClient

class MockSheetsClient:
    def __init__(self):
        self.sheet = MockSheet()

class MockSheet:
    def __init__(self):
        self.updates = []
        self.batch_updates = []

    def update(self, range_name, values, **_kwargs):
        self.updates.append((range_name, values))

    def batch_update(self, data, **_kwargs):
        self.batch_updates.append(data)

    def get(self, range_name):
        if range_name == "X7:Y7":
            return [["1", "$42.15"]]
        if range_name == "AI7:BB7":
            return [[
                "QTY 1 | $42.25 | Amazon", "1", "$42.15", "-0.92%",
                "QTY 5+ | $40.00 | Seller", "5", "$39.90", "3.25%",
            ]]
        if range_name == "U7:U7":
            return [["1.75%"]]
        if range_name == "N7:N7":
            return [["$99.95"]]
        return [[]]

class TestSheetsIntegration(unittest.TestCase):
    def test_google_quota_error_is_retried_with_backoff(self):
        response = Response()
        response.status_code = 429
        response._content = (
            b'{"error":{"code":429,"message":"Quota exhausted",'
            b'"status":"RESOURCE_EXHAUSTED"}}'
        )
        quota_error = APIError(response)
        success = object()
        client = QuotaRetryHTTPClient.__new__(QuotaRetryHTTPClient)

        with patch.object(
            HTTPClient,
            "request",
            side_effect=[quota_error, success],
        ) as request, patch(
            "core.sheets.sheets_client.time.sleep"
        ) as sleep:
            result = client.request("get", "https://example.invalid")

        self.assertIs(result, success)
        self.assertEqual(request.call_count, 2)
        sleep.assert_called_once_with(2)

    def test_row_parsing(self):
        # We need a list representing columns A to N (14 items)
        row_vals = [""] * 14
        row_vals[2] = "B012345678"          # Col C (3): ASIN
        row_vals[4] = "HAM104604"            # Col E (5): Source item
        row_vals[5] = "x6"                  # Col F (6): Multiplier
        row_vals[6] = "Do not add inventory" # Col G (7): Restriction
        row_vals[8] = "In Stock"            # Col I (9): Stock status
        row_vals[9] = "Sample Product"      # Col J (10): Title
        row_vals[12] = "12.78"              # Col M (13): Weight LB
        row_vals[13] = " 90.80 "            # Col N (14): Price
        
        data = row_to_input_data(row_idx=4, row_values=row_vals)
        
        self.assertEqual(data["row_idx"], 4)
        self.assertEqual(data["asin"], "B012345678")
        self.assertEqual(data["item_number"], "HAM104604")
        self.assertEqual(data["restriction_status"], "Do not add inventory")
        self.assertEqual(data["stock_status"], "In Stock")
        self.assertEqual(data["title"], "Sample Product")
        self.assertEqual(data["weight_lbs"], 12.78)
        self.assertEqual(data["multiplier"], 6)
        self.assertEqual(data["current_price"], 90.80)

    def test_worklist_skips_out_of_stock_and_low_stock_rows(self):
        from core.sheets.sheets_client import SheetsClient

        def make_row(asin, status, restriction=""):
            values = [""] * 14
            values[2] = asin
            values[6] = restriction
            values[8] = status
            values[13] = "10.00"
            return values

        client = SheetsClient.__new__(SheetsClient)
        client.get_all_rows = lambda: [
            [], [], [],
            make_row("B000000001", "Out of Stock"),
            make_row("B000000002", " LOW_STOCK "),
            make_row("B000000003", "In Stock"),
            make_row("B000000004", "Not Listed"),
            make_row("B000000005", "In Stock", "Do not add inventory"),
        ]

        worklist = client.get_worklist(start_row=4)

        self.assertEqual([row["asin"] for row in worklist], ["B000000003"])

    def test_worklist_limit_is_physical_range_before_filtering(self):
        from core.sheets.sheets_client import SheetsClient

        def make_row(asin, status="In Stock", restriction=""):
            values = [""] * 14
            values[2] = asin
            values[6] = restriction
            values[8] = status
            values[13] = "10.00"
            return values

        client = SheetsClient.__new__(SheetsClient)
        client.get_all_rows = lambda: [
            [], [], [],
            make_row("B000000001", restriction="Restricted"),  # row 4
            make_row("B000000002"),                            # row 5
            make_row("B000000003", status="Not Listed"),      # row 6
            make_row("B000000004"),                            # row 7
            make_row("B000000005"),                            # row 8, outside range
        ]

        worklist = client.get_worklist(start_row=4, limit=4)

        self.assertEqual(
            [row["asin"] for row in worklist],
            ["B000000002", "B000000004"],
        )

    def test_stock_worklist_includes_out_of_stock_and_low_stock_rows(self):
        from core.sheets.sheets_client import SheetsClient

        def make_row(asin, status, restriction=""):
            values = [""] * 14
            values[2] = asin
            values[6] = restriction
            values[8] = status
            values[13] = "10.00"
            return values

        client = SheetsClient.__new__(SheetsClient)
        client.get_all_rows = lambda: [
            [], [], [],
            make_row("B000000001", "Out of Stock"),
            make_row("B000000002", "Low Stock"),
            make_row("B000000003", "In Stock"),
            make_row("B000000004", "Not Listed"),
            make_row("B000000005", "In Stock", "Restricted"),
        ]

        worklist = client.get_worklist(
            start_row=4, skip_stock_statuses=False
        )

        self.assertEqual(
            [row["asin"] for row in worklist],
            ["B000000001", "B000000002", "B000000003"],
        )

    def test_multiplier_parsing(self):
        self.assertEqual(parse_multiplier("x6"), 6)
        self.assertEqual(parse_multiplier("X1"), 1)
        self.assertEqual(parse_multiplier("x12"), 12)
        self.assertEqual(parse_multiplier(""), 1)

    def test_output_mapping(self):
        output_data = {
            "bot_run_date": "2026-07-17",
            "bot_run_time": "19:32:49",
            "decision_reason": (
                "Keep Standard Price at $40.87; apply 1 profitable "
                "quantity discount(s) read back from the sheet."
            ),
            "update_status": "SUCCESS",
            # These legacy details must not be written into the compact audit.
            "bot_run_id": "r_12345",
            "scraped_price": 10.99,
        }
        row_values = output_data_to_row_updates(output_data)

        self.assertEqual(len(row_values), 4)
        self.assertEqual(row_values[0], "2026-07-17")
        self.assertEqual(row_values[1], "19:32:49")
        self.assertEqual(
            row_values[2],
            "Keep Standard Price at $40.87; apply 1 profitable "
            "quantity discount(s) read back from the sheet.",
        )
        self.assertEqual(row_values[3], "Updated")

    def test_range_protection_enforcement(self):
        client = MockSheetsClient()
        writer = SheetsWriter(client)

        # 1. BC:BF on row 10 -> Should succeed
        writer._validate_range("BC10:BF10")

        # 2. Any wider or multi-row audit write must fail.
        with self.assertRaises(PermissionError):
            writer._validate_range("BB2:BF2")

        with self.assertRaises(PermissionError):
            writer._validate_range("BC2:BF3")

    def test_row_audit_writes_only_date_time_and_status(self):
        client = MockSheetsClient()
        writer = SheetsWriter(client)
        writer.write_row_results(3997, {
            "bot_run_date": "2026-07-17",
            "bot_run_time": "19:32:49",
            "decision_reason": "Keep Standard Price at $40.87.",
            "update_status": "NO_CHANGE",
            "error_message": "must not be written",
        })
        self.assertEqual(
            client.sheet.updates,
            [("BC3997:BF3997", [[
                "2026-07-17", "19:32:49", "Keep Standard Price at $40.87.",
                "Updated"
            ]])],
        )

        # Failure/error status must write 'Not Updated'
        writer.write_row_results(3998, {
            "bot_run_date": "2026-07-17",
            "bot_run_time": "19:32:50",
            "decision_reason": "Update failed",
            "update_status": "FAILED",
            "error_message": "Inventory failure",
        })
        self.assertEqual(
            client.sheet.updates[-1],
            ("BC3998:BF3998", [[
                "2026-07-17", "19:32:50", "Update failed",
                "Not Updated"
            ]]),
        )

    def test_pricing_inputs_are_atomic_and_allowlisted(self):
        client = MockSheetsClient()
        writer = SheetsWriter(client)
        writer.write_pricing_inputs(7, 3, 19.9)
        self.assertEqual(client.sheet.updates, [("X7:Y7", [[3, 19.9]])])

    def test_stock_status_write_is_limited_to_column_i(self):
        client = MockSheetsClient()
        writer = SheetsWriter(client)
        writer.write_stock_status(7, "out of stock")
        writer.write_stock_status(8, "")
        writer.write_stock_status(9, "Not Listed")
        self.assertEqual(
            client.sheet.updates,
            [
                ("I7:I7", [["out of stock"]]),
                ("I8:I8", [[""]]),
                ("I9:I9", [["Not Listed"]]),
            ],
        )
        with self.assertRaises(ValueError):
            writer.write_stock_status(10, "low stock")

    def test_source_metrics_and_base_price_use_only_authorized_cells(self):
        client = MockSheetsClient()
        writer = SheetsWriter(client)
        writer.write_source_metrics(7, 12.78, 238.86)
        writer.write_base_price(7, 99.95)
        self.assertEqual(
            client.sheet.updates,
            [("N7:N7", [[99.95]])],
        )
        self.assertEqual(
            client.sheet.batch_updates,
            [[
                {
                    "range": "M7:M7",
                    "values": [[12.78]],
                },
                {
                    "range": "R7:R7",
                    "values": [[238.86]],
                },
            ]],
        )

    def test_roi_formula_changes_only_the_row_number_and_keeps_column_s(self):
        client = MockSheetsClient()
        writer = SheetsWriter(client)
        formula = writer.write_roi_base_price_formula(3997)
        self.assertEqual(formula, "=S3997*(0.9816+0.2184)")
        self.assertEqual(
            client.sheet.updates,
            [("N3997:N3997", [["=S3997*(0.9816+0.2184)"]])],
        )

    def test_base_roi_is_read_from_column_u(self):
        client = MockSheetsClient()
        from core.sheets.sheets_client import SheetsClient
        client.read_base_roi = SheetsClient.read_base_roi.__get__(
            client, MockSheetsClient
        )
        self.assertEqual(client.read_base_roi(7), 1.75)

    def test_calculated_base_price_is_read_from_column_n(self):
        client = MockSheetsClient()
        from core.sheets.sheets_client import SheetsClient
        client.read_base_price = SheetsClient.read_base_price.__get__(
            client, MockSheetsClient
        )
        self.assertEqual(client.read_base_price(7), 99.95)

    def test_visible_offer_blocks_include_base_offer(self):
        client = MockSheetsClient()
        writer = SheetsWriter(client)
        writer.write_b2b_tiers(7, [{
            "desc": "QTY 1 | $42.25 | Amazon",
            "qty": 1,
            "price": 42.15,
            "roi_pct": -0.92,
        }])
        range_name, rows = client.sheet.updates[0]
        self.assertEqual(range_name, "AI7:BB7")
        self.assertEqual(rows[0][0:4], [
            "QTY 1 | $42.25 | Amazon", 1, 42.15, "-0.92%"
        ])
        self.assertEqual(len(rows[0]), 20)

    def test_written_offer_blocks_are_read_back_for_updates(self):
        client = MockSheetsClient()
        # Use the real method without connecting to Google.
        from core.sheets.sheets_client import SheetsClient
        client.read_written_offer_tiers = SheetsClient.read_written_offer_tiers.__get__(
            client, MockSheetsClient
        )
        tiers = client.read_written_offer_tiers(7)
        self.assertEqual(tiers[0]["qty"], 1)
        self.assertEqual(tiers[0]["price"], 42.15)
        self.assertEqual(tiers[0]["roi_pct"], -0.92)
        self.assertEqual(tiers[1]["qty"], 5)
        self.assertEqual(tiers[1]["roi_pct"], 3.25)

    def test_pricing_inputs_are_read_back(self):
        client = MockSheetsClient()
        from core.sheets.sheets_client import SheetsClient
        client.read_pricing_inputs = SheetsClient.read_pricing_inputs.__get__(
            client, MockSheetsClient
        )
        self.assertEqual(
            client.read_pricing_inputs(7), {"qty": 1, "price": 42.15}
        )

if __name__ == "__main__":
    unittest.main()
