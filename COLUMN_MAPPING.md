# Google Sheet column contract

The bot uses the existing `Mega SP Richard` layout. Every write is checked
against one of the three exact, single-row ranges below before the Google
Sheets API is called.

## Read-only inputs and formulas

| Column | Meaning |
|---|---|
| C | ASIN |
| D | Amazon product link |
| F | Quantity multiplier, such as `x6` |
| J | Product title |
| N | Current Seller Central price |
| AF:AH | Recalculated profit, margin, and ROI |

## Bot-owned calculation inputs (`X:Y`)

| Column | Meaning |
|---|---|
| X | Quantity used to trigger the row formulas |
| Y | Candidate unit price used to trigger the row formulas |

These cells are updated together in one request. After evaluating all tiers,
the bot restores them to the first evaluated tier.

## Bot-owned tier output (`AI:BB`)

Five groups of four columns are written: description, selected quantity,
candidate price, and calculated ROI. Each group represents a constant buy-box
price/seller run. Terminal runs use `QTY N++`; every description includes the
seller. The bot checks at most five consecutive quantities per run and stores
the earliest quantity reaching the target ROI, or the best checked ROI when
none qualifies. Mega Mercato runs are shown without an undercut or ROI check.
They still count as one of the five runs. Their presence also activates the
Seller Central preserve-existing-discounts guard for that product.
The bot reads these cells back and uses only persisted, profitable quantities
and prices for the Seller Central discount payload.

## Compact bot audit output (`BC:BF`)

| Column | Field |
|---|---|
| BC | Run date (`YYYY-MM-DD`) |
| BD | Run time (`HH:MM:SS`, local machine time) |
| BE | Decision/status reason |
| BF | `Updated` when Seller Central accepted a change; otherwise `Not Updated` |

The bot no longer writes new audit details to `BH:BX`. Existing values in
those cells are not cleared or modified. The pricing, SPR, stock-status, and
offer-tier ranges documented above remain unchanged.

If the live spreadsheet layout changes, update `config/constants.py`,
`core/sheets/column_map.py`, this document, and the range tests together.
