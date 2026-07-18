# Amazon Business repricer

Python automation that reads a Google Sheets worklist, scrapes Amazon Business
prices and quantity breaks, uses the sheet's formulas to evaluate ROI, and can
apply verified price updates in Seller Central.

## Safety model

- Dry-run is enabled by default. It never opens or changes Seller Central, but
  it does update bot-owned Google Sheet calculation and audit cells.
- `SKIP` and review decisions never mutate Seller Central.
- Live updates require one unambiguous inventory row, controls scoped to that
  row and its Business Price panel, a save confirmation, and price read-back.
- Checkpoints advance only after the row's audit output is written successfully.
- Google Sheets writes are allowlisted as documented in `COLUMN_MAPPING.md`.

## Setup

1. Create a virtual environment and install `requirements.txt`.
2. Copy `.env.example` to `.env` and fill in the values.
3. Put the Google service-account JSON at the configured credentials path and
   share the spreadsheet with that service account.
4. In Chrome Profile 1, open `chrome://extensions`, enable Developer mode,
   choose **Load unpacked**, and select the project's
   `amazon_business_extension` folder. Keep Profile 1 open and signed in to
   Amazon Business. The extension has no proxy permission and communicates
   only with the local bot on `127.0.0.1:8765`.
5. Set `BUSINESS_BROWSER_MODE=extension` in `.env`.
6. Run the tests, then start with a one-row dry run.

```powershell
python -m unittest discover -v
python main.py --dry-run --limit 1
```

For a live run, set `DRY_RUN=False`. When `USE_GOLOGIN=True`, the bot launches
the configured GoLogin profile through the official GoLogin API, then attaches
Selenium to the returned local Orbita debugging address. A valid GoLogin API
subscription, token, and profile ID are required. Monitor the first live row
manually before processing a larger batch.

Click the extension toolbar icon while `main.py` is running to verify that its
popup says **Connected**. Amazon Business scraping uses Profile 1; Seller
Central continues to use the separate GoLogin profile.

Amazon Business quantity scanning runs from 1 through 30 and stops early after
five buy-box price/seller changes. For a constant-price run, no more than five
quantities are sent through the sheet ROI formulas; the earliest result at or
above `TARGET_ROI` is selected. Mega Mercato offers are recorded with the
seller name but are never undercut or ROI-tested. Quantity 1 alone controls
the Standard Price decision, while up to five profitable sheet-read-back tiers
can be applied as fixed-price Business discounts.

Mega Mercato runs remain visible in the five sheet blocks and count toward the
five-run limit. If any recorded run belongs to Mega Mercato, the Seller Central
extension preserves every existing quantity-discount row and suppresses the
delete/rebuild operation for that product. This prevents a winning discount
from being removed accidentally.

The active `.env` uses `BUSINESS_BROWSER_MODE=selenium` with a lightweight copy
of Chrome Profile 1. Close normal Chrome and run `sync_business_profile.ps1`
whenever the Amazon Business login needs to be refreshed. Cache directories
are excluded so this copy stays small.

## Seller Central without the GoLogin API

Set `SELLER_CENTRAL_MODE=extension`, manually launch the existing Seller
Central profile from the GoLogin desktop app, then load the separate
`seller_central_extension` folder from that Orbita profile's
`chrome://extensions` page. Do not install it in Profile 1. It communicates
only with `127.0.0.1:8766`, has no proxy permission, and verifies the saved
standard price before reporting success. To restore API launching later, set
`SELLER_CENTRAL_MODE=gologin`; the existing Python GoLogin integration remains
available.

## Useful options

```text
--dry-run       Force Seller Central mutations off
--limit N       Process at most N valid sheet rows
--start-row N   Start at a specific sheet row (default 4)
--resume        Continue after the last durably audited row
--sheet-only    Check SPR and Amazon Business and write results only to Google Sheets
```

`--sheet-only` performs real sheet writes (including SPR-derived metrics and
the AI:BB offer tiers) but does not initialize or update Seller Central. It is
a separate workflow from `--dry-run`, and cannot be combined with
`--seller-only` or `--spr-sync`.

```powershell
python main.py --sheet-only --start-row 4 --limit 10
```

`--seller-only` also includes rows whose column-I status is `Out of Stock` or
`Low Stock`. For those rows it sets Seller Central FBM inventory to zero and
does not apply price or discount changes. Other rows retain their existing
Seller Central inventory quantity.

Logs are written under `logs/`; resume state is stored in
`state/run_state.json`. Neither should be committed.
