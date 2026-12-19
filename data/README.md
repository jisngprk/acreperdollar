# AcrePerDollar data

`products.csv` (specs, one row per model) + `prices.csv` (one row per
model x region offer, split out 2026-12-19 in phase 0 of the regional link
split) are the source of truth for acreperdollar.com. `build.py` turns them
into the static site; `fixture.csv` + `fixture-prices.csv` are fake data for
build tests only (fixture builds get a banner, `noindex`, and a disallow-all
robots.txt).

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
| `status` | Availability label when not a current US model: discontinued/older, EU-only, sold out. Blank = current. |
| `notes` | Caveats: price-blank reasons, conversion notes, stock ambiguity. |

## prices.csv columns

One row per model x region:
`model_id,region,currency,price,price_source,price_url,price_checked_at,in_stock,affiliate_url,awin_mid,local_model_name,spec_note,notes`.
Only `us` is published today; other regions (`uk de fr nl es it ca au`) exist
in the schema so approvals can add rows without touching US prices/links.

| Column | Meaning |
|---|---|
| `model_id` | Joins to `products.csv`. Region-only models get their own products row plus only that region's prices row. |
| `region` | Lowercase country code: `us de uk fr nl ca au es it`. |
| `currency` | ISO 4217 (`USD EUR GBP CAD AUD`), must match the region. |
| `price` | Manufacturer brand-store price in the region currency. Blank if not confirmed (record the reason in products `notes`). EU/UK prices are recorded VAT-inclusive as displayed. |
| `price_source` | Store name, e.g. `Mammotion US store`. |
| `price_url` | Product page URL the price was read from (tracking parameters stripped). |
| `price_checked_at` | ISO 8601 UTC timestamp of the price/spec check. Freshness is per offer. |
| `in_stock` | `true` / `false` / blank when the store signal was ambiguous. |
| `affiliate_url` | Affiliate link once that region's program is approved; blank until then (builder falls back to `price_url`). |
| `awin_mid` | Awin advertiser ID, recorded alongside `affiliate_url` for audit/replacement. |
| `local_model_name`, `spec_note` | Regional sales name / spec differences (e.g. 230V), when they differ. |

## Rules

- **Brand-store prices only.** Never record an Amazon or other retailer price.
- Every price needs `price_url` + `price_checked_at`. Freshness applies per
  region offer: checked more than 72 hours ago renders with a stale badge;
  after 7 days the price and $/acre are hidden automatically.
- Specs are manufacturer-published only. Unknown values stay blank — no estimates.
- Coverage conversion is always 1 acre = 4,046.8564224 m², both directions; the
  published figure is never overwritten (`coverage_basis` records it).
- Append every price check to `price-history.csv`
  (`model_id,region,currency,price,checked_at,in_stock`) so price movement
  stays auditable.
- The published dataset (`/data/products.json`, `/llms-full.txt`) is CC BY 4.0
  with attribution to AcrePerDollar and the price check date.
