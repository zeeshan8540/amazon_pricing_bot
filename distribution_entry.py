import json
import sys


def distribution_main():
    if "--version" in sys.argv:
        print("Amazon Repricer Engine 1.0.0")
        return 0
    if "--diagnose-sheet" in sys.argv:
        from core.sheets.sheets_client import SheetsClient
        client = SheetsClient()
        print(json.dumps({"sheet": client.sheet.title, "gid": getattr(client.sheet, "id", None)}))
        return 0
    from main import main
    return main() or 0


if __name__ == "__main__":
    raise SystemExit(distribution_main())
