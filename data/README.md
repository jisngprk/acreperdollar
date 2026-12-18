# AcrePerDollar data

`products.csv` is the single source of truth for acreperdollar.com. `build.py`
turns it into the static site; `fixture.csv` is fake data for build tests only
(fixture builds get a banner, `noindex`, and a disallow-all robots.txt).

## Columns

| Column | Meaning |
|---|---|
| `model_id` | Stable slug, used in URLs (`/models/<model_id>/`). Never rename after launch. |
| `brand`, `model` | Display names. |
| `coverage_acres`, `coverage_m2` | Manufacturer rated maximum coverage. Fill in the unit the manufacturer published; the builder derives the other at 1 acre = 4,046.8564224 m². |
| `coverage_basis` | Which unit/source the manufacturer published (e.g. `manufacturer acres`, `manufacturer m2`). |
| `wire_free` | `true` if no perimeter boundary wire is required, else `false`. |
| `nav_type` | Navigation description as published (RTK, network RTK, vision, LiDAR, boundary wire...). |
| `max_slope_pct` | Manufacturer maximum slope in percent (rise/run). Blank if not published. |
| `cutting_width_in` | Cutting width in inches. Convert cm at 1 in = 2.54 cm and note it in `notes`. |
| `battery_ah`, `battery_wh` | Battery as published. Do not invent watt-hours from amp-hours without a published voltage. |
| `runtime_min` | Manufacturer runtime per charge in minutes. Ranges stay blank with a note. |
| `warranty_years`, `weight_lb` | As published. |
| `price_usd` | Manufacturer brand-store price in USD. Blank if not confirmed (record the reason in `notes`). |
| `price_source` | Store name, e.g. `Mammotion US store`. |
| `price_url` | Product page URL the price was read from (tracking parameters stripped). |
| `price_checked_at` | ISO 8601 UTC timestamp of the price/spec check. |
| `in_stock` | `true` / `false` / blank when the store signal was ambiguous. |
| `affiliate_url` | Affiliate link once a program is approved; blank until then (builder falls back to `price_url`). |
| `status` | Availability label when not a current US model: discontinued/older, EU-only, sold out. Blank = current. |
| `notes` | Caveats: price-blank reasons, conversion notes, stock ambiguity. |

## Rules

- **Brand-store prices only.** Never record an Amazon or other retailer price.
- Every price needs `price_url` + `price_checked_at`. A price checked more than
  72 hours ago renders with a stale badge; after 7 days the price and $/acre are
  hidden automatically.
- Specs are manufacturer-published only. Unknown values stay blank — no estimates.
- Coverage conversion is always 1 acre = 4,046.8564224 m², both directions; the
  published figure is never overwritten (`coverage_basis` records it).
- Append every price check to `price-history.csv`
  (`model_id,price_usd,checked_at,in_stock`) so price movement stays auditable.
- The published dataset (`/data/products.json`, `/llms-full.txt`) is CC BY 4.0
  with attribution to AcrePerDollar and the price check date.
