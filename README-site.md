# AcrePerDollar (acreperdollar.com)

Robot lawn mowers ranked by **dollars per rated acre** of coverage
(brand-store price ÷ manufacturer rated coverage), with wire-free navigation,
maximum slope, cutting width and battery/runtime. Sibling of whperdollar.com;
same builder pattern, stdlib-only Python, no dependencies.

**Status (2026-12-18): built and locally verified, NOT deployed.** Domain
purchase and Cloudflare Pages deployment are handled separately; do not deploy
from this repo without that go-ahead.

## Build

```sh
python3 build.py                     # data/products.csv + data/prices.csv -> site/
python3 build.py --csv data/fixture.csv --out /tmp/fixture-site --now 2026-12-18T01:00:00Z
python3 -m http.server -d site 8000  # local preview
```

Fixture builds (CSV filename contains `fixture`) get a test-data banner,
`noindex`, disallow-all robots.txt and stub llms files, so fake data can never
be indexed or cited.

## What the build produces

- Home ranking (sortable/filterable table), 6 use-case pages under `/for/`
  (small yard, half acre, large yard 1 acre+, steep slopes, wire-free,
  budget under $1,500 — criterion stated on each page), one page per model,
  8 head-to-head comparisons, `/key-figures/`, `/methodology/`, `/disclosure/`.
- JSON-LD: WebSite, ItemList, Product+Offer, FAQPage, BreadcrumbList, Dataset.
- `/data/products.json` (CC BY 4.0, `citation_required`), `/llms.txt`,
  `/llms-full.txt`, `/openapi.json`, sitemap.xml, robots.txt allowing AI
  crawlers, IndexNow key file.
- Price freshness: stale badge after 72 hours, price + $/acre hidden after
  7 days without re-verification.

## Data

See `data/README.md`. Short version: specs in `data/products.csv`, prices in
`data/prices.csv` (one row per model x region; only `us` published today),
manufacturer brand-store prices only (never Amazon), every price carries
source URL + check timestamp, specs are
manufacturer-published with unknowns left blank, coverage converts at
1 acre = 4,046.8564224 m².

## After deployment (later, separate step)

1. Point acreperdollar.com at the static host serving `site/`.
2. Submit sitemap to Search Console; run `python3 tools/indexnow_submit.py`.
3. Weekly price/stock re-check: update `data/prices.csv` +
   `data/price-history.csv`, rebuild, redeploy.
