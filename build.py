#!/usr/bin/env python3
"""AcrePerDollar static site builder (Python standard library only).

Reads data/products.csv (specs) + data/prices.csv (one row per
model x region offer; schema: data/README.md) and writes static HTML to site/.
Robot mowers ranked by dollars per rated acre of coverage.
Usage:
    python3 build.py
    python3 build.py --csv data/fixture.csv --now 2026-12-18T01:00:00Z
"""
import argparse, csv, html, json, os, re, sys
from datetime import datetime, timedelta, timezone

BASE_URL = "https://acreperdollar.com"
INDEXNOW_KEY = "cd2cb197c09d94477ce66e22c1c6dbc3"
M2_PER_ACRE = 4046.8564224
STALE_AFTER = timedelta(hours=72)
HIDE_AFTER = timedelta(days=7)

# Regional offers (regional link split, 2026-12-19):
# prices.csv holds one row per model x region. "us" (root URLs) and
# "uk" (/uk/ section, published 2026-12-19 ahead of affiliate approval
# per Park's instruction; links go to price_url until approval) are
# published. Other regions exist in the schema so approvals can add
# rows without touching US/UK prices/links; their sections are built
# only once a region meets the publication bar (see
# regional-link-design-20261219.md). US keeps the root URLs.
DEFAULT_REGION = "us"
REGIONS = {
    "us": {"lang": "en", "hreflang": "en-US", "currency": "USD", "symbol": "$",
           "prefix": "", "label": "US", "locale": "en_US"},
    "uk": {"lang": "en-GB", "hreflang": "en-GB", "currency": "GBP", "symbol": "£",
           "prefix": "/uk", "label": "UK", "locale": "en_GB"},
    "de": {"lang": "de", "hreflang": "de-DE", "currency": "EUR", "symbol": "€"},
    "fr": {"lang": "fr", "hreflang": "fr-FR", "currency": "EUR", "symbol": "€"},
    "nl": {"lang": "nl", "hreflang": "nl-NL", "currency": "EUR", "symbol": "€"},
    "es": {"lang": "es", "hreflang": "es-ES", "currency": "EUR", "symbol": "€"},
    "it": {"lang": "it", "hreflang": "it-IT", "currency": "EUR", "symbol": "€"},
    "ca": {"lang": "en-CA", "hreflang": "en-CA", "currency": "CAD", "symbol": "$"},
    "au": {"lang": "en-AU", "hreflang": "en-AU", "currency": "AUD", "symbol": "$"},
}
PUBLISHED_REGIONS = ["us", "uk"]

USE_CASES = [
    {"slug": "small-yard", "name": "Small Yard (1/4 Acre)",
     "title": "Robot Mowers for a Small Yard (1/4 Acre), Ranked by $ per Acre",
     "criterion": "Rated coverage of at least 0.25 acre and at most 0.5 acre (right-sized for a quarter-acre lawn; larger models are excluded as oversized, not as incapable).",
     "filter": lambda p: p.coverage_acres is not None and 0.25 <= p.coverage_acres <= 0.5,
     "assumption": "Measure the grass you actually mow, not the whole lot: house, driveway and beds do not need mowing. A mower rated exactly at your lawn size has no headroom for a complex shape, heavy growth or a missed day, so the top of this range (0.37-0.5 acre rated) is the safer pick for a full quarter acre of grass.",
     "safety": "Keep people and pets clear while any robot mower runs, and check the manufacturer's slope and passage-width limits for your yard before buying."},
    {"slug": "half-acre", "name": "Half-Acre Yard",
     "title": "Robot Mowers for a Half-Acre Yard, Ranked by $ per Acre",
     "criterion": "Rated coverage of at least 0.5 acre and at most 1.0 acre (right-sized for a half-acre lawn).",
     "filter": lambda p: p.coverage_acres is not None and 0.5 <= p.coverage_acres <= 1.0,
     "assumption": "A half acre of grass is about 21,800 sq ft. Models rated 0.74-1.0 acre give headroom for shape complexity and growth; a model rated exactly 0.5 acre assumes an open, simple lawn mowed on schedule.",
     "safety": "Wire-free models still need satellite or RTK coverage at your address; check the brand's coverage tool before ordering."},
    {"slug": "large-yard", "name": "Large Yard (1 Acre+)",
     "title": "Robot Mowers for Large Yards (1 Acre and Up), Ranked by $ per Acre",
     "criterion": "Rated coverage of at least 1.0 acre.",
     "filter": lambda p: p.coverage_acres is not None and p.coverage_acres >= 1.0,
     "assumption": "At an acre or more, cutting width and daily throughput matter as much as the headline rating: a narrow deck rated for 1 acre may need to run most of every day. Compare cutting width and runtime alongside $ per acre, and prefer headroom (rated 1.25 acre+ for a full acre of grass).",
     "safety": "Large properties often have ditches, slopes and separated zones; confirm zone limits and passage widths in the manual."},
    {"slug": "steep-slopes", "name": "Steep Slopes",
     "title": "Robot Mowers for Steep Slopes (45% Grade and Up), Ranked by $ per Acre",
     "criterion": "Manufacturer maximum slope rating of at least 45% (about 24 degrees). Models with no published slope rating are excluded rather than guessed.",
     "filter": lambda p: p.max_slope_pct is not None and p.max_slope_pct >= 45,
     "assumption": "Slope percent is rise over run: 45% is about 24 degrees, 80% about 38.6 degrees, 84% about 40 degrees. Ratings are usually for inside the mowing area; the boundary itself often has a much lower limit. Wet grass reduces traction on every model.",
     "safety": "Do not mow slopes above the manufacturer's rating, and keep the area below a slope clear of people and pets."},
    {"slug": "wire-free", "name": "Wire-Free (No Boundary Wire)",
     "title": "Wire-Free Robot Mowers (RTK / GPS / Vision / LiDAR), Ranked by $ per Acre",
     "criterion": "No perimeter boundary wire required: navigation by RTK/GNSS, network RTK, vision, LiDAR, or a combination. Models that merely offer wire as an option are included and labelled.",
     "filter": lambda p: p.wire_free is True,
     "assumption": "Wire-free is not one technology. RTK with a yard reference station, network RTK corrections, camera vision and LiDAR fail in different places (tree cover, cellular coverage, darkness). The navigation column states which each model uses; check coverage at your address where the brand offers a checker.",
     "safety": "Virtual boundaries depend on positioning quality; supervise the first runs near pools, roads and drop-offs."},
    {"slug": "budget-under-1500", "name": "Under $1,500",
     "title": "Robot Mowers Under $1,500, Ranked by $ per Acre",
     "criterion": "Brand-store price verified within the last 7 days and at most $1,500. Models without a verified price are excluded, because a budget list built on stale prices is not a budget list.",
     "filter": lambda p: p.price_visible and p.price_usd <= 1500,
     "assumption": "At this budget you are mostly buying coverage for small lawns (0.125-0.37 acre rated) or a sale price on a larger model. Check what is in the box: RTK antennas, garages and 4G modules are sometimes separate purchases.",
     "safety": "Confirm warranty length and local service before buying a discounted or outgoing model."},
]

COMPARISONS = [
    ("mammotion-luba-2-awd-5000hx", "segway-navimow-x350"),
    ("mammotion-luba-3-awd-5000", "husqvarna-automower-420-iq"),
    ("segway-navimow-i105", "mammotion-yuka-mini-600h"),
    ("segway-navimow-i110", "worx-landroid-vision-cloud-wr310"),
    ("worx-landroid-vision-cloud-wr320", "segway-navimow-x315"),
    ("worx-landroid-vision-cloud-4wd-wr344", "segway-navimow-x330"),
    ("mammotion-luba-mini-2-awd-1500", "segway-navimow-h220"),
    ("mammotion-luba-2-awd-10000hx", "segway-navimow-x390"),
    ("ecovacs-goat-a3000-lidar-pro", "dreame-roboticmower-a2"),
    ("yarbo-lawn-mower", "mammotion-luba-2-awd-10000hx"),
    ("sunseeker-x7", "segway-navimow-x390"),
    ("stihl-imow-7-evo", "husqvarna-automower-450v-nera"),
    ("kress-eyepilot-4x4-kr282", "worx-landroid-vision-cloud-4wd-wr341"),
]

DISCLOSURE_SHORT = (
    "Disclosure: links to brand stores may be affiliate links. If you buy through "
    "one, we may earn a commission at no extra cost to you. Rankings are computed "
    "from the numbers on this page, not from commission rates. "
    '<a href="/disclosure/">Full disclosure</a>.')

# SEO content pages (question + guide). Every figure on these pages is
# computed from the CSVs at build time; no prices or rankings are
# hard-coded, and the usual freshness rules apply (stale badge after
# 72 hours, price and $/acre hidden after 7 days).
ANSWER_HALF_ACRE_PATH = "/answers/how-big-robot-mower-for-half-an-acre/"
GUIDE_CHEAPEST_PATH = "/guides/cheapest-robot-mower-per-acre/"
NOT_TESTED_NOTE = ("Rankings use published specs and manufacturer-store prices "
                   "with checked dates. Not hands-on tested.")

def esc(v):
    return html.escape("" if v is None else str(v), quote=True)

def parse_float(v):
    try:
        return float(str(v).strip().replace(",", "").replace("$", ""))
    except (ValueError, AttributeError):
        return None

def parse_bool(v):
    if v is None: return None
    v = str(v).strip().lower()
    if v in ("true", "yes", "y", "1"): return True
    if v in ("false", "no", "n", "0"): return False
    return None

def parse_time(v):
    if not v: return None
    try:
        dt = datetime.fromisoformat(str(v).strip().replace("Z", "+00:00"))
    except ValueError:
        return None
    if dt.tzinfo is None: dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)

def slugify(text, fallback="model"):
    return re.sub(r"[^a-z0-9]+", "-", str(text).lower()).strip("-") or fallback

class Offer:
    """One region's store offer for a model (a prices.csv row).

    Freshness (72h stale badge / 7d hidden) is computed per offer, so a
    stale price in one region never affects another region's page.
    """
    def __init__(self, row, now):
        self.model_id = (row.get("model_id") or "").strip()
        self.region = (row.get("region") or DEFAULT_REGION).strip().lower()
        self.currency = (row.get("currency") or "").strip().upper()
        self.price = parse_float(row.get("price"))
        self.price_source = (row.get("price_source") or "").strip()
        self.price_url = (row.get("price_url") or "").strip()
        self.price_checked_at = parse_time(row.get("price_checked_at"))
        self.in_stock = parse_bool(row.get("in_stock"))
        self.affiliate_url = (row.get("affiliate_url") or "").strip()
        self.awin_mid = (row.get("awin_mid") or "").strip()
        self.local_model_name = (row.get("local_model_name") or "").strip()
        self.spec_note = (row.get("spec_note") or "").strip()
        if self.price is None or self.price_checked_at is None:
            self.price_state = "hidden"
        else:
            age = now - self.price_checked_at
            self.price_state = "hidden" if age > HIDE_AFTER else ("stale" if age > STALE_AFTER else "fresh")
        self.price_visible = self.price_state != "hidden" and self.price is not None
    @property
    def store_url(self):
        return self.affiliate_url or self.price_url

class Product:
    def __init__(self, row, now, offers=None):
        self.raw = row
        self.model_id = (row.get("model_id") or "").strip()
        self.brand = (row.get("brand") or "").strip()
        self.model = (row.get("model") or "").strip()
        self.name = f"{self.brand} {self.model}".strip()
        self.slug = slugify(self.model_id or self.name)
        acres = parse_float(row.get("coverage_acres"))
        m2 = parse_float(row.get("coverage_m2"))
        self.coverage_basis = (row.get("coverage_basis") or "").strip()
        # Derive the missing unit; never overwrite a manufacturer figure.
        if acres is None and m2 is not None: acres = m2 / M2_PER_ACRE
        if m2 is None and acres is not None: m2 = acres * M2_PER_ACRE
        self.coverage_acres = acres
        self.coverage_m2 = m2
        self.wire_free = parse_bool(row.get("wire_free"))
        self.nav_type = (row.get("nav_type") or "").strip()
        self.max_slope_pct = parse_float(row.get("max_slope_pct"))
        self.cutting_width_in = parse_float(row.get("cutting_width_in"))
        self.battery_ah = parse_float(row.get("battery_ah"))
        self.battery_wh = parse_float(row.get("battery_wh"))
        self.runtime_min = parse_float(row.get("runtime_min"))
        self.warranty_years = parse_float(row.get("warranty_years"))
        self.weight_lb = parse_float(row.get("weight_lb"))
        self.notes = (row.get("notes") or "").strip()
        self.status = (row.get("status") or "").strip()
        # Regional offers from prices.csv. The published (US) offer is
        # exposed through the legacy price_* attributes below; ranking,
        # tables and schema read those, so US output is unchanged.
        self.offers = dict(offers or {})
        if DEFAULT_REGION not in self.offers and row.get("price_usd"):
            # Backward compat: pre-migration rows carried the US price
            # inline in products.csv.
            self.offers[DEFAULT_REGION] = Offer({
                "model_id": self.model_id, "region": DEFAULT_REGION,
                "currency": "USD", "price": row.get("price_usd"),
                "price_source": row.get("price_source"),
                "price_url": row.get("price_url"),
                "price_checked_at": row.get("price_checked_at"),
                "in_stock": row.get("in_stock"),
                "affiliate_url": row.get("affiliate_url"),
            }, now)
        offer = self.offers.get(DEFAULT_REGION)
        self.price_usd = offer.price if offer else None
        self.price_source = offer.price_source if offer else ""
        self.price_url = offer.price_url if offer else ""
        self.price_checked_at = offer.price_checked_at if offer else None
        self.in_stock = offer.in_stock if offer else None
        self.affiliate_url = offer.affiliate_url if offer else ""
        self.price_state = offer.price_state if offer else "hidden"
        self.price_visible = offer.price_visible if offer else False
        self.usd_per_acre = (self.price_usd / self.coverage_acres
                             if self.price_visible and self.coverage_acres else None)
        self.acres_per_1000usd = (self.coverage_acres / self.price_usd * 1000
                                  if self.price_visible and self.coverage_acres else None)
    @property
    def store_url(self):
        return self.affiliate_url or self.price_url
    def offer_for(self, region):
        return self.offers.get(region)

def default_prices_path(csv_path):
    base = os.path.basename(csv_path).lower()
    name = "fixture-prices.csv" if "fixture" in base else "prices.csv"
    return os.path.join(os.path.dirname(csv_path), name)

def load_prices(prices_path, now):
    """Return ({model_id: {region: Offer}}, warnings) from prices.csv."""
    offers, warnings = {}, []
    if not prices_path or not os.path.exists(prices_path):
        return offers, [f"prices CSV not found: {prices_path} "
                        "(building without prices)"]
    with open(prices_path, newline="", encoding="utf-8-sig") as f:
        lines = [ln for ln in f if not ln.lstrip().startswith("#")]
    for i, row in enumerate(csv.DictReader(lines), start=2):
        if not row or not any((v or "").strip() for v in row.values()): continue
        offer = Offer(row, now)
        if not offer.model_id:
            warnings.append(f"prices row {i}: missing model_id, skipped"); continue
        if offer.region not in REGIONS:
            warnings.append(f"prices row {i}: unknown region "
                            f"{offer.region!r} ({offer.model_id})")
        elif offer.currency and offer.currency != REGIONS[offer.region]["currency"]:
            warnings.append(f"prices row {i}: currency {offer.currency} does "
                            f"not match region {offer.region} ({offer.model_id})")
        if offer.affiliate_url and not offer.awin_mid:
            warnings.append(f"prices row {i}: affiliate_url without awin_mid "
                            f"({offer.model_id}/{offer.region})")
        by_region = offers.setdefault(offer.model_id, {})
        if offer.region in by_region:
            warnings.append(f"prices row {i}: duplicate offer "
                            f"{offer.model_id}/{offer.region}, skipped"); continue
        by_region[offer.region] = offer
    return offers, warnings

def load_products(csv_path, now, prices_path=None):
    products, warnings = [], []
    if not os.path.exists(csv_path):
        return products, [f"CSV not found: {csv_path} (building empty site)"]
    if prices_path is None:
        prices_path = default_prices_path(csv_path)
    offers_by_model, price_warnings = load_prices(prices_path, now)
    warnings.extend(price_warnings)
    with open(csv_path, newline="", encoding="utf-8-sig") as f:
        lines = [ln for ln in f if not ln.lstrip().startswith("#")]
    seen = set()
    seen_model_ids = set()
    for i, row in enumerate(csv.DictReader(lines), start=2):
        if not row or not any((v or "").strip() for v in row.values()): continue
        model_id = (row.get("model_id") or "").strip()
        seen_model_ids.add(model_id)
        p = Product(row, now, offers_by_model.get(model_id))
        if not p.name:
            warnings.append(f"row {i}: missing brand/model, skipped"); continue
        if p.slug in seen:
            warnings.append(f"row {i}: duplicate slug {p.slug}, skipped"); continue
        seen.add(p.slug)
        if p.price_usd is not None and p.price_checked_at is None:
            warnings.append(f"{p.slug}: price without price_checked_at, price hidden")
        products.append(p)
    # All models are returned; main() derives each published region's
    # list (a model appears in a region only if it has an offer there,
    # except offer-less models which stay on the US site as before).
    # Regional-only models for unpublished regions appear nowhere.
    for model_id in sorted(set(offers_by_model) - seen_model_ids):
        warnings.append(f"prices: model_id {model_id!r} not in products.csv")
    products.sort(key=lambda p: (p.usd_per_acre is None, p.usd_per_acre or 0, p.name.lower()))
    return products, warnings

def fmt_money(v): return f"${v:,.0f}" if v is not None else "—"
def fmt_money2(v): return f"${v:,.2f}" if v is not None else "—"
def fmt_num(v, d=0): return "—" if v is None else f"{v:,.{d}f}"
def fmt_acres(v):
    if v is None: return "—"
    return f"{v:.3f}".rstrip("0").rstrip(".") + " acre" + ("s" if v != 1 else "")
def checked_label(p):
    return p.price_checked_at.strftime("%Y-%m-%d %H:%M UTC") if p.price_checked_at else "not checked"
def latest_checked(products):
    d = [p.price_checked_at for p in products if p.price_checked_at]
    return max(d) if d else None
def sort_value(v): return "" if v is None else f"{v:.6g}"

def price_cell(p):
    url = esc(p.store_url)
    if not p.price_visible:
        if url:
            return (f'<a class="btn" href="{url}" rel="sponsored nofollow noopener" target="_blank">Check price</a>'
                    f'<div class="sub">price not verified in 7 days</div>')
        return '<span class="muted">Check price</span>'
    badge = ' <span class="badge stale">stale</span>' if p.price_state == "stale" else ""
    stock = ' <span class="badge oos">out of stock</span>' if p.in_stock is False else ""
    price = fmt_money(p.price_usd) if float(p.price_usd).is_integer() else fmt_money2(p.price_usd)
    main = (f'<a class="price" href="{url}" rel="sponsored nofollow noopener" target="_blank">{price}</a>'
            if url else f'<span class="price">{price}</span>')
    source = esc(p.price_source) if p.price_source else "brand store"
    return f'{main}{badge}{stock}<div class="sub">{source} · checked {checked_label(p)}</div>'

def data_attrs(p):
    return (f'data-brand="{esc(p.brand.lower())}" data-coverage="{sort_value(p.coverage_acres)}" '
            f'data-price="{sort_value(p.price_usd if p.price_visible else None)}" '
            f'data-wirefree="{1 if p.wire_free else 0}" data-stock="{1 if p.in_stock else 0}" '
            f'data-name="{esc(p.name.lower())}"')

# --- Regional (UK) helpers -------------------------------------------------
# UK metric: £ per 100 m² of rated coverage (UK models are rated in m²
# by their manufacturers). Computed inside GBP only; the only conversion
# is unit conversion (m²/acre, cm/in, kg/lb), never currency.

def region_prefix(region):
    return REGIONS[region].get("prefix", f"/{region}")

def region_products(products, region):
    """Models shown in a region: those with an offer there. Offer-less
    models stay on the US site only (legacy behaviour)."""
    if region == DEFAULT_REGION:
        return [p for p in products if not p.offers or region in p.offers]
    return [p for p in products if region in p.offers]

def display_name(p, region):
    offer = p.offer_for(region)
    if offer and offer.local_model_name:
        return f"{p.brand} {offer.local_model_name}".strip()
    return p.name

def gbp_per_100m2(p):
    offer = p.offer_for("uk")
    if offer and offer.price_visible and p.coverage_m2:
        return offer.price / (p.coverage_m2 / 100.0)
    return None

def sort_uk(products):
    return sorted(products,
                  key=lambda p: (gbp_per_100m2(p) is None,
                                 gbp_per_100m2(p) or 0, p.name.lower()))

def fmt_gbp(v):
    if v is None: return "—"
    return f"£{v:,.0f}" if float(v).is_integer() else f"£{v:,.2f}"

def fmt_date_gb(dt):
    return dt.strftime("%d %b %Y").lstrip("0") if dt else "not checked"

def checked_label_gb(offer):
    if not offer or not offer.price_checked_at: return "not checked"
    return (fmt_date_gb(offer.price_checked_at)
            + offer.price_checked_at.strftime(", %H:%M UTC"))

def latest_checked_region(products, region):
    d = [p.offers[region].price_checked_at for p in products
         if region in p.offers and p.offers[region].price_checked_at]
    return max(d) if d else None

def uk_price_cell(p):
    offer = p.offer_for("uk")
    url = esc(offer.store_url) if offer else ""
    if not offer or not offer.price_visible:
        if url:
            return (f'<a class="btn" href="{url}" rel="sponsored nofollow noopener" target="_blank">Check price</a>'
                    f'<div class="sub">price not verified in 7 days</div>')
        return '<span class="muted">Check price</span>'
    badge = ' <span class="badge stale">stale</span>' if offer.price_state == "stale" else ""
    stock = ' <span class="badge oos">out of stock</span>' if offer.in_stock is False else ""
    price = fmt_gbp(offer.price)
    main = (f'<a class="price" href="{url}" rel="sponsored nofollow noopener" target="_blank">{price}</a>'
            if url else f'<span class="price">{price}</span>')
    source = esc(offer.price_source) if offer.price_source else "brand store"
    return (f'{main}{badge}{stock}<div class="sub">{source} · incl. VAT · '
            f'checked {checked_label_gb(offer)}</div>')

def disclosure_short(region):
    if region == DEFAULT_REGION:
        return DISCLOSURE_SHORT
    return ("Disclosure: links to brand stores may be affiliate links. If you buy through "
            "one, we may earn a commission at no extra cost to you. Rankings are computed "
            "from the numbers on this page, not from commission rates. "
            f'<a href="{region_prefix(region)}/disclosure/">Full disclosure</a>.')

def alternates_for(region_paths):
    """hreflang alternates for the region counterparts that exist.
    region_paths: {region: path or None}. x-default is the US page."""
    out = []
    for region in PUBLISHED_REGIONS:
        path = region_paths.get(region)
        if path:
            out.append((REGIONS[region]["hreflang"], path))
    if region_paths.get(DEFAULT_REGION):
        out.append(("x-default", region_paths[DEFAULT_REGION]))
    return out

CSS = """
:root{--bg:#fff;--fg:#1a1d21;--muted:#5b6470;--line:#dfe3e8;--card:#f6f8fa;
--accent:#0b5cad;--badge:#fff3cd;--badge-fg:#664d03;--oos:#f8d7da;--oos-fg:#842029}
@media (prefers-color-scheme:dark){:root{--bg:#12161b;--fg:#e6eaef;--muted:#9aa6b2;
--line:#2a323c;--card:#1a2129;--accent:#6cb3f5;--badge:#4d3f07;--badge-fg:#ffe69c;
--oos:#4d1a20;--oos-fg:#f1aeb5}}
*{box-sizing:border-box}
body{margin:0;background:var(--bg);color:var(--fg);
font:16px/1.55 -apple-system,BlinkMacSystemFont,"Segoe UI",Roboto,Helvetica,Arial,sans-serif}
.wrap{max-width:1180px;margin:0 auto;padding:0 16px 48px}
header{border-bottom:1px solid var(--line);margin-bottom:20px}
header .wrap{padding-top:14px;padding-bottom:12px;display:flex;flex-wrap:wrap;
gap:8px 20px;align-items:baseline}
.logo{font-weight:700;font-size:20px;color:var(--fg);text-decoration:none}
.logo span{color:var(--accent)}
nav{display:flex;flex-wrap:wrap;gap:4px 14px;font-size:14px}
nav a{color:var(--muted);text-decoration:none}
nav a:hover{color:var(--accent);text-decoration:underline}
nav.regions{margin-left:auto;font-size:14px;color:var(--muted)}
nav.regions strong{color:var(--fg)}
h1{font-size:26px;line-height:1.25;margin:8px 0 10px}
h2{font-size:19px;margin:28px 0 8px}
p{margin:8px 0}
.lede{color:var(--muted);max-width:72ch}
.disclosure{font-size:13px;color:var(--muted);background:var(--card);
border:1px solid var(--line);border-radius:6px;padding:8px 12px;margin:14px 0}
.fixture-banner{background:var(--oos);color:var(--oos-fg);font-weight:700;
text-align:center;padding:10px}
.filters{display:flex;flex-wrap:wrap;gap:10px 16px;align-items:end;margin:16px 0 10px;
font-size:14px}
.filters label{display:flex;flex-direction:column;gap:3px;color:var(--muted)}
.filters select,.filters input{font:inherit;color:var(--fg);background:var(--bg);
border:1px solid var(--line);border-radius:6px;padding:6px 8px}
.filters .check{flex-direction:row;align-items:center;gap:6px;padding-bottom:7px}
.count{color:var(--muted);font-size:14px;margin:6px 0}
.table-scroll{overflow-x:auto;border:1px solid var(--line);border-radius:8px}
table{border-collapse:collapse;width:100%;min-width:920px;font-size:14px}
caption{text-align:left;font-size:13px;padding:8px 10px}
th,td{padding:8px 10px;border-bottom:1px solid var(--line);text-align:right;
white-space:nowrap;vertical-align:top}
th{background:var(--card);font-weight:600}
th:first-child,td:first-child,th:nth-child(2),td:nth-child(2){text-align:left}
tbody tr:hover{background:var(--card)}
th button{font:inherit;font-weight:600;background:none;border:0;color:inherit;
cursor:pointer;padding:0}
th button:hover{color:var(--accent)}
th .arrow{font-size:11px;color:var(--accent)}
td .sub{font-size:12px;color:var(--muted);white-space:normal;max-width:220px}
.model-name{font-weight:600;color:var(--fg);text-decoration:none}
.model-name:hover{color:var(--accent);text-decoration:underline}
.price{font-weight:700;color:var(--accent);text-decoration:none}
.btn{display:inline-block;border:1px solid var(--accent);color:var(--accent);
border-radius:6px;padding:3px 10px;text-decoration:none;font-weight:600}
.badge{font-size:11px;font-weight:700;border-radius:4px;padding:1px 5px;
background:var(--badge);color:var(--badge-fg);vertical-align:middle}
.badge.oos{background:var(--oos);color:var(--oos-fg)}
.badge.ok{background:var(--card);color:var(--muted);border:1px solid var(--line)}
.muted{color:var(--muted)}
.spec{max-width:640px}
.spec table{min-width:0}
.spec th,.spec td{text-align:left}
.spec th{width:46%}
.assump{background:var(--card);border:1px solid var(--line);border-radius:8px;
padding:12px 16px;margin:14px 0}
.assump ul{margin:6px 0;padding-left:20px}
footer{border-top:1px solid var(--line);margin-top:40px;padding-top:16px;
font-size:13px;color:var(--muted)}
footer a{color:var(--muted)}
.empty{border:1px dashed var(--line);border-radius:8px;padding:28px;text-align:center;
color:var(--muted)}
code{background:var(--card);padding:1px 5px;border-radius:4px}

.rank,.row-toggle,.mobile-sort{display:none}
@media (max-width:768px){
.wrap{padding:0 12px 40px}
h1{font-size:22px}
h2{font-size:17px}
nav{font-size:13px;gap:4px 10px}
.filters{display:grid;grid-template-columns:1fr 1fr;gap:10px}
.filters label{min-width:0}
.filters select,.filters input{width:100%;font-size:16px;padding:9px 8px}
.filters .check{padding-bottom:0;align-items:center}
.mobile-sort{display:block;margin:12px 0 10px;font-size:14px;color:var(--muted)}
.mobile-sort select{display:block;width:100%;margin-top:4px;font-size:16px;color:var(--fg);
background:var(--bg);border:1px solid var(--line);border-radius:6px;padding:10px 8px}
.ranking-scroll{border:0;overflow:visible;border-radius:0}
table.ranking{display:block;min-width:0;font-size:14px}
table.ranking caption{display:block;padding:0 2px 8px}
table.ranking thead{display:none}
table.ranking tbody,table.ranking tr{display:block}
table.ranking tr{border:1px solid var(--line);border-radius:10px;
padding:10px 12px;margin:0 0 10px;background:var(--bg)}
table.ranking tbody tr:hover{background:var(--bg)}
table.ranking td{display:flex;justify-content:space-between;align-items:baseline;
gap:16px;padding:5px 0;border-bottom:0;white-space:normal;text-align:right}
table.ranking td::before{content:attr(data-label);color:var(--muted);
font-size:12.5px;font-weight:600;text-align:left;flex:0 0 auto;padding-top:1px}
table.ranking td .cell-v{text-align:right;min-width:0;overflow-wrap:anywhere}
table.ranking td .sub{max-width:none;text-align:right}
table.ranking td.c-rank{display:none}
table.ranking td.c-model{display:block;text-align:left;padding:2px 0 8px;
border-bottom:1px solid var(--line);margin-bottom:6px}
table.ranking td.c-model::before{display:none}
table.ranking .model-name{font-size:16px}
table.ranking td.c-model .sub{clear:both;padding-top:4px}
.rank{display:inline-block;color:var(--accent);font-weight:700;margin-right:6px}
.row-toggle{display:inline-block;float:right;margin:0 0 4px 10px;border:1px solid var(--line);
background:var(--card);color:var(--accent);border-radius:999px;padding:7px 12px;
font:inherit;font-size:13px;font-weight:600;cursor:pointer;min-height:34px}
table.ranking td.c-more{display:none}
table.ranking tr.expanded td.c-more{display:flex}
.spec{max-width:none}
.spec th,.spec td{white-space:normal;padding:7px 8px;font-size:13.5px;overflow-wrap:anywhere}
.spec td .sub{max-width:none}
.btn{padding:7px 12px}
}
"""


JS = """
(function(){
  document.querySelectorAll('.row-toggle').forEach(function(btn){
    btn.addEventListener('click',function(){
      var tr=btn.closest('tr'), open=tr.classList.toggle('expanded');
      btn.setAttribute('aria-expanded',open?'true':'false');
      btn.textContent=open?'Hide details':'Details';
    });
  });
  document.querySelectorAll('table.ranking').forEach(function(table){
    var tbody=table.tBodies[0];
    var rows=Array.prototype.slice.call(tbody.rows);
    function sortBy(idx,dir,type){
      table.querySelectorAll('.arrow').forEach(function(a){a.textContent='';});
      var btn=table.querySelector('th button[data-sort="'+idx+'"]');
      if(btn) btn.querySelector('.arrow').textContent=dir==='asc'?' \\u25B2':' \\u25BC';
      var sorted=rows.slice().sort(function(a,b){
        var av=a.cells[idx].dataset.v, bv=b.cells[idx].dataset.v;
        var aEmpty=(av===''||av===undefined), bEmpty=(bv===''||bv===undefined);
        if(aEmpty&&bEmpty) return 0;
        if(aEmpty) return 1;
        if(bEmpty) return -1;
        var cmp=type==='text'?String(av).localeCompare(String(bv))
                             :parseFloat(av)-parseFloat(bv);
        return dir==='asc'?cmp:-cmp;
      });
      sorted.forEach(function(r){tbody.appendChild(r);});
      rows=sorted;
    }
    var sortState={};
    table.querySelectorAll('th button[data-sort]').forEach(function(btn){
      btn.addEventListener('click',function(){
        var idx=parseInt(btn.dataset.sort,10);
        var dir=sortState[idx]==='asc'?'desc':'asc';
        sortState={}; sortState[idx]=dir;
        sortBy(idx,dir,btn.dataset.type||'num');
      });
    });
    var wrap=table.parentElement;
    var sel=wrap&&wrap.previousElementSibling?
      wrap.previousElementSibling.querySelector('.m-sort'):null;
    if(sel) sel.addEventListener('change',function(){
      var parts=sel.value.split(':');
      sortState={}; sortState[parts[0]]=parts[1];
      sortBy(parseInt(parts[0],10),parts[1],parts[2]||'num');
    });
    if(table.id!=='ranking') return;
    var countEl=document.getElementById('row-count');
    var fCap=document.getElementById('f-coverage');
    var fBudget=document.getElementById('f-budget');
    var fBrand=document.getElementById('f-brand');
    var fExp=document.getElementById('f-wirefree');
    var fStock=document.getElementById('f-stock');
    var fSearch=document.getElementById('f-search');
    function applyFilters(){
      var cap=fCap.value, budget=parseFloat(fBudget.value),
          brand=fBrand.value, exp=fExp.checked, stock=fStock.checked,
          q=(fSearch.value||'').toLowerCase(), shown=0;
      rows.forEach(function(r){
        var c=parseFloat(r.dataset.coverage), p=parseFloat(r.dataset.price), ok=true;
        if(cap){var parts=cap.split('-'), lo=parseFloat(parts[0]),
                hi=parts[1]?parseFloat(parts[1]):Infinity;
                if(!(c>=lo&&c<hi)) ok=false;}
        if(!isNaN(budget)&&!(p<=budget)) ok=false;
        if(brand&&r.dataset.brand!==brand) ok=false;
        if(exp&&r.dataset.wirefree!=='1') ok=false;
        if(stock&&r.dataset.stock!=='1') ok=false;
        if(q&&r.dataset.name.indexOf(q)===-1) ok=false;
        r.style.display=ok?'':'none';
        if(ok) shown++;
      });
      if(countEl) countEl.textContent='Showing '+shown+' of '+rows.length+' models';
    }
    [fCap,fBudget,fBrand,fExp,fStock].forEach(function(el){
      el.addEventListener('change',applyFilters);});
    fSearch.addEventListener('input',applyFilters);
    applyFilters();
  });
})();
"""




def jsonld_blocks(blocks):
    if not blocks: return ""
    out = []
    for b in blocks:
        payload = json.dumps(b, ensure_ascii=False).replace("</", "<\\/")
        out.append(f'<script type="application/ld+json">{payload}</script>')
    return "\n".join(out) + "\n"

def website_schema():
    return {"@context": "https://schema.org", "@type": "WebSite",
            "@id": BASE_URL + "/#website", "url": BASE_URL + "/", "name": "AcrePerDollar",
            "description": ("Robot lawn mowers ranked by dollars per rated acre of coverage, "
                            "with wire-free navigation type, slope rating, cutting width, "
                            "battery/runtime and dated brand-store prices. Specs are "
                            "manufacturer-published; products are not hands-on tested."),
            "inLanguage": "en"}

def breadcrumb_schema(items):
    return {"@context": "https://schema.org", "@type": "BreadcrumbList",
            "itemListElement": [{"@type": "ListItem", "position": i + 1, "name": n,
                                 "item": BASE_URL + p} for i, (n, p) in enumerate(items)]}

def faq_schema(qas):
    return {"@context": "https://schema.org", "@type": "FAQPage",
            "mainEntity": [{"@type": "Question", "name": q,
                            "acceptedAnswer": {"@type": "Answer", "text": a}} for q, a in qas]}

def faq_html(qas):
    return "<h2>Frequently asked questions</h2>" + "".join(
        f"<h3>{esc(q)}</h3><p>{esc(a)}</p>" for q, a in qas)

def compare_slug(a, b): return f"{a.slug}-vs-{b.slug}"

def resolve_comparisons(products):
    by_id = {p.model_id: p for p in products}
    return [(by_id[a], by_id[b]) for a, b in COMPARISONS if a in by_id and b in by_id]

def page_shell(title, description, path, body, fixture=False, jsonld=None,
               updated_label=None, region=DEFAULT_REGION, region_paths=None):
    """region_paths maps each published region to this page's counterpart
    path there (or None/absent if it does not exist); it drives hreflang
    alternates and the US | UK country switcher. No IP redirect."""
    canonical = BASE_URL + path
    cfg = REGIONS[region]
    prefix = region_prefix(region)
    robots = '<meta name="robots" content="noindex">\n' if fixture else ""
    banner = ('<div class="fixture-banner">FIXTURE DATA — fake models for build testing. '
              'Do not publish.</div>') if fixture else ""
    if region_paths is None:
        region_paths = {region: path}
    hreflang = "".join(
        f'<link rel="alternate" hreflang="{hl}" href="{BASE_URL}{p}">\n'
        for hl, p in alternates_for(region_paths))
    switcher_parts = []
    for r in ([region] if fixture else PUBLISHED_REGIONS):
        label = REGIONS[r]["label"]
        if r == region:
            switcher_parts.append(f'<strong aria-current="true">{label}</strong>')
        else:
            target = region_paths.get(r) or (region_prefix(r) + "/")
            switcher_parts.append(f'<a href="{target}" hreflang="{REGIONS[r]["hreflang"]}">{label}</a>')
    switcher = ('<nav class="regions" aria-label="Country">'
                + " | ".join(switcher_parts) + "</nav>")
    if region == DEFAULT_REGION:
        nav_use = "".join(f'<a href="/for/{uc["slug"]}/">{esc(uc["name"])}</a>' for uc in USE_CASES)
        nav = (f'<a href="/">Ranking</a>\n{nav_use}\n'
               '<a href="/key-figures/">Key Figures</a>\n'
               '<a href="/methodology/">Methodology</a>\n'
               '<a href="/disclosure/">Disclosure</a>')
    else:
        nav = (f'<a href="{prefix}/">Ranking</a>\n'
               f'<a href="{prefix}/methodology/">Methodology</a>\n'
               f'<a href="{prefix}/disclosure/">Disclosure</a>')
    return f"""<!DOCTYPE html>
<html lang="{cfg["lang"]}">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{esc(title)}</title>
<meta name="description" content="{esc(description)}">
<link rel="canonical" href="{canonical}">
{hreflang}<meta property="og:type" content="website">
<meta property="og:site_name" content="AcrePerDollar">
<meta property="og:title" content="{esc(title)}">
<meta property="og:description" content="{esc(description)}">
<meta property="og:url" content="{canonical}">
<meta property="og:locale" content="{cfg["locale"]}">
<meta property="og:image" content="{BASE_URL}/og.png">
<meta name="twitter:card" content="summary_large_image">
<meta name="twitter:title" content="{esc(title)}">
<meta name="twitter:description" content="{esc(description)}">
<meta name="twitter:image" content="{BASE_URL}/og.png">
{robots}<link rel="stylesheet" href="/style.css">
{jsonld_blocks(jsonld)}</head>
<body>
{banner}
<header><div class="wrap">
<a class="logo" href="{prefix}/">Acre<span>Per</span>Dollar</a>
<nav>
{nav}
</nav>
{switcher}
</div></header>
<main class="wrap">
{body}
<footer>
{f'<p>Last updated: {esc(updated_label)}. Prices are brand-store snapshots; a price not verified within 7 days is hidden.</p>' if updated_label else ''}
<p>{disclosure_short(region)}</p>
<p>Prices are from manufacturer brand stores and are shown with the time they were last
checked. Prices change often; the store page is the final word. Specs come from
manufacturer spec sheets. We do not hands-on test these products — see
<a href="{prefix}/methodology/">methodology</a>.</p>
<p>© AcrePerDollar · <a href="/sitemap.xml">Sitemap</a> ·
<a href="/llms.txt">llms.txt</a> · <a href="/data/products.json">Data (JSON)</a></p>
</footer>
</main>
<script src="/app.js" defer></script>
</body>
</html>
"""

def wire_label(p):
    if p.wire_free is True: return "Wire-free"
    if p.wire_free is False: return "Boundary wire"
    return "—"

def ranking_table(products, caption="Robot mowers ranked by dollars per rated acre of coverage",
                  table_id="ranking", start_rank=1):
    headers = ["#", "Model", "Price (brand store)", "$ / acre", "Rated coverage",
               "Wire-free?", "Navigation", "Max slope", "Cutting width",
               "Runtime / charge", "Warranty"]
    ths = []
    for i, h in enumerate(headers):
        if i == 0:
            ths.append('<th scope="col">#</th>')
        else:
            t = "text" if i in (1, 5, 6) else "num"
            ths.append(f'<th scope="col"><button type="button" data-sort="{i}" data-type="{t}">'
                       f'{esc(h)} <span class="arrow"></span></button></th>')
    def td(i, cls, v, inner):
        return (f'<td class="{cls}" data-label="{esc(headers[i])}" data-v="{v}">'
                f'<span class="cell-v">{inner}</span></td>')
    rows = []
    for rank, p in enumerate(products, start=start_rank):
        cells = [td(0, "c-rank", rank, str(rank))]
        status = (f'<div class="sub"><span class="badge">{esc(p.status)}</span></div>'
                  if p.status else "")
        cells.append(td(1, "c-model", esc(p.name.lower()),
                        f'<span class="rank">#{rank}</span>'
                        f'<a class="model-name" href="/models/{p.slug}/">{esc(p.name)}</a>'
                        f'<button type="button" class="row-toggle" aria-expanded="false">Details</button>'
                        + status))
        cells.append(td(2, "c-core", sort_value(p.price_usd if p.price_visible else None),
                        price_cell(p)))
        cells.append(td(3, "c-core", sort_value(p.usd_per_acre),
                        fmt_money(p.usd_per_acre) if p.usd_per_acre else "—"))
        cov = fmt_acres(p.coverage_acres)
        if p.coverage_m2:
            cov += f'<div class="sub">{fmt_num(p.coverage_m2)} m²</div>'
        cells.append(td(4, "c-core", sort_value(p.coverage_acres), cov))
        cells.append(td(5, "c-more", esc(wire_label(p).lower()), wire_label(p)))
        cells.append(td(6, "c-more", esc(p.nav_type.lower()),
                        f'<span class="sub">{esc(p.nav_type) or "—"}</span>'))
        slope = f"{fmt_num(p.max_slope_pct)}%" if p.max_slope_pct is not None else "—"
        cells.append(td(7, "c-more", sort_value(p.max_slope_pct), slope))
        width = f"{fmt_num(p.cutting_width_in, 1)} in" if p.cutting_width_in else "—"
        cells.append(td(8, "c-more", sort_value(p.cutting_width_in), width))
        rt = f"{fmt_num(p.runtime_min)} min" if p.runtime_min else "—"
        if p.battery_ah:
            rt += f'<div class="sub">{fmt_num(p.battery_ah, 1)} Ah battery</div>'
        cells.append(td(9, "c-more", sort_value(p.runtime_min), rt))
        warr = f"{fmt_num(p.warranty_years)} yr" if p.warranty_years else "—"
        cells.append(td(10, "c-more", sort_value(p.warranty_years), warr))
        rows.append(f'<tr {data_attrs(p)}>' + "".join(cells) + "</tr>")
    id_attr = f' id="{table_id}"' if table_id else ""
    sort_opts = "".join(
        f'<option value="{v}">{esc(label)}</option>' for v, label in [
            ("3:asc:num", "$ per acre (low to high)"),
            ("2:asc:num", "Price (low to high)"),
            ("2:desc:num", "Price (high to low)"),
            ("4:desc:num", "Rated coverage (high to low)"),
            ("7:desc:num", "Max slope (high to low)"),
            ("1:asc:text", "Model name (A-Z)")])
    return (f'<div class="mobile-sort"><label>Sort by'
            f'<select class="m-sort">{sort_opts}</select></label></div>'
            '<div class="table-scroll ranking-scroll"><table class="ranking"' + id_attr + '>'
            f'<caption class="muted">{esc(caption)}</caption>'
            "<thead><tr>" + "".join(ths) + "</tr></thead><tbody>"
            + "".join(rows) + "</tbody></table></div>")

def filters_html(products):
    brands = sorted({p.brand for p in products if p.brand})
    brand_opts = '<option value="">All brands</option>' + "".join(
        f'<option value="{esc(b.lower())}">{esc(b)}</option>' for b in brands)
    return f"""
<div class="filters">
<label>Rated coverage
<select id="f-coverage">
<option value="">All sizes</option>
<option value="0-0.25">Under 0.25 acre</option>
<option value="0.25-0.5">0.25–0.5 acre</option>
<option value="0.5-1">0.5–1 acre</option>
<option value="1-">1 acre and up</option>
</select></label>
<label>Max budget (USD)
<input id="f-budget" type="number" min="0" step="100" placeholder="Any"></label>
<label>Brand
<select id="f-brand">{brand_opts}</select></label>
<label>Search
<input id="f-search" type="search" placeholder="Model name"></label>
<label class="check"><input id="f-stock" type="checkbox"> In stock only</label>
<label class="check"><input id="f-wirefree" type="checkbox"> Wire-free only</label>
</div>
<p class="count" id="row-count"></p>
"""

def item_list_schema(name, products):
    return {"@context": "https://schema.org", "@type": "ItemList", "name": name,
            "numberOfItems": len(products),
            "itemListOrder": "https://schema.org/ItemListOrderAscending",
            "itemListElement": [{"@type": "ListItem", "position": i + 1, "name": p.name,
                                 "url": f"{BASE_URL}/models/{p.slug}/"}
                                for i, p in enumerate(products)]}

def build_home(products, fixture, now):
    n = len(products)
    priced = [p for p in products if p.usd_per_acre]
    in_stock = [p for p in priced if p.in_stock]
    checked = latest_checked(products)
    summary = ""
    if priced:
        best = min(priced, key=lambda p: p.usd_per_acre)
        stock_txt = ""
        if in_stock:
            bs = min(in_stock, key=lambda p: p.usd_per_acre)
            stock_txt = (f' The cheapest in-stock model per acre is the '
                         f'<a href="/models/{bs.slug}/">{esc(bs.name)}</a> at '
                         f'{fmt_money(bs.price_usd)} ({fmt_money(bs.usd_per_acre)} per acre, '
                         f'rated {fmt_acres(bs.coverage_acres)}).')
        summary = f"""
<p class="lede"><strong>Short answer:</strong> of {n} robot mowers tracked, the lowest
cost per rated acre is the <a href="/models/{best.slug}/">{esc(best.name)}</a> at
{fmt_money(best.usd_per_acre)} per acre ({fmt_money(best.price_usd)} for
{fmt_acres(best.coverage_acres)} rated{", currently out of stock" if best.in_stock is False else ""}).{stock_txt}
Prices were last checked {checked.strftime('%Y-%m-%d') if checked else 'recently'} at
manufacturer brand stores. Specs are manufacturer-published; we do not hands-on test
these products, and rated coverage is a manufacturer claim, not a measured result.</p>
"""
    body = f"""
<h1>Robot Lawn Mowers Ranked by Dollars per Acre</h1>
{summary}
<p class="lede">Every model below is ranked by <strong>$ per rated acre</strong> — the
brand-store price divided by the manufacturer's rated coverage
(1 acre = 4,046.86 m²; see <a href="/methodology/">methodology</a> for unit conversion
and why rated coverage needs headroom). Wire-free navigation type, maximum slope,
cutting width and runtime are shown alongside, because the cheapest acre is not always
the right mower for a steep or complex yard. {n} models tracked,
{len(priced)} with a price verified in the last 7 days.</p>
<p class="lede">Buying for a specific yard? Start from the use case instead:
{", ".join(f'<a href="/for/{uc["slug"]}/">{esc(uc["name"].lower())}</a>' for uc in USE_CASES)}.
Each page states its inclusion criterion in full.</p>
<div class="disclosure">{DISCLOSURE_SHORT}</div>
"""
    if products:
        body += filters_html(products) + ranking_table(products)
        body += """
<p class="muted">Click a column header to sort (on mobile, use the Sort by menu and the Details button on each card). Models whose price has not been verified
within 7 days show "Check price" and sort last; their $ per acre is hidden rather than
shown stale. "Stale" means the price was checked more than 72 hours ago. A dash means the
manufacturer does not publish that figure in the sources we checked — we leave it blank
rather than estimate it.</p>
"""
    else:
        body += '<div class="empty">No models in the dataset yet. Check back soon.</div>'
    pairs = resolve_comparisons(products)
    if pairs:
        links = "".join(f'<li><a href="/compare/{compare_slug(a, b)}/">{esc(a.name)} vs {esc(b.name)}</a></li>'
                        for a, b in pairs)
        body += (f"<h2>Head-to-head comparisons</h2><ul>{links}</ul>"
                 '<p>Headline numbers in one place: <a href="/key-figures/">key figures</a>.</p>')
    body += f"""
<h2>Guides and answers</h2>
<ul>
<li><a href="{ANSWER_HALF_ACRE_PATH}">How big a robot mower do I need for half
an acre?</a> — what rated coverage means and how much headroom to buy.</li>
<li><a href="{GUIDE_CHEAPEST_PATH}">Cheapest robot mower per acre of
coverage</a> — the top 10 by $ per rated acre and how the figure is
computed.</li>
</ul>
"""
    qas = [
        ("How much does a robot mower cost per acre?",
         (f"Among {n} models tracked with brand-store prices checked "
          f"{checked.strftime('%Y-%m-%d') if checked else 'recently'}, the lowest cost per rated acre is "
          + (f"{fmt_money(min(priced, key=lambda p: p.usd_per_acre).usd_per_acre)} per acre "
             f"({min(priced, key=lambda p: p.usd_per_acre).name}). " if priced else "not currently shown. ")
          + "Small-lawn models usually cost far more per acre than large-lawn models, "
            "because navigation hardware is a fixed cost. See the ranking table for every model.")),
        ("Is rated coverage the same as the lawn it can maintain?",
         "Rated coverage is the manufacturer's maximum lawn size claim, usually assuming "
         "an open lawn mowed on schedule. Complex shapes, steep areas and heavy growth "
         "reduce effective capacity, so buying a model rated above your actual grass area "
         "is prudent. AcrePerDollar does not hands-on test mowers; ratings are "
         "manufacturer-published."),
        ("Do wire-free robot mowers need a boundary wire?",
         "No. Wire-free models navigate by RTK/GNSS satellite positioning, network RTK "
         "corrections, camera vision, LiDAR, or a combination, and use virtual boundaries "
         "set in an app. Boundary-wire models are labelled as such in the table."),
    ]
    body += faq_html(qas)
    dataset = {
        "@context": "https://schema.org", "@type": "Dataset",
        "name": "AcrePerDollar robot mower price and spec dataset",
        "description": (f"{n} robot lawn mowers with manufacturer-published specs, dated "
                        "manufacturer brand-store prices (USD), rated coverage in acres and "
                        "square metres (1 acre = 4046.8564224 m2), dollars per rated acre, "
                        "wire-free navigation type, maximum slope, cutting width, battery "
                        "and runtime. Prices are checked weekly; a price not verified within "
                        "7 days is withheld. Products are not hands-on tested."),
        "url": BASE_URL + "/",
        "creator": {"@type": "Organization", "name": "AcrePerDollar", "url": BASE_URL + "/"},
        "isAccessibleForFree": True,
        "license": "https://creativecommons.org/licenses/by/4.0/",
        "usageInfo": BASE_URL + "/methodology/",
        "dateModified": checked.strftime("%Y-%m-%d") if checked else None,
        "variableMeasured": ["rated coverage (acres)", "rated coverage (m2)",
                             "brand-store price (USD)", "dollars per rated acre",
                             "wire-free navigation type", "maximum slope (%)",
                             "cutting width (in)", "battery (Ah)", "runtime per charge (min)",
                             "warranty (years)", "stock status", "price checked date"],
        "distribution": [
            {"@type": "DataDownload", "encodingFormat": "application/json",
             "contentUrl": BASE_URL + "/data/products.json"},
            {"@type": "DataDownload", "encodingFormat": "text/markdown",
             "contentUrl": BASE_URL + "/llms-full.txt"}],
    }
    return page_shell(
        f"Robot Mower $ per Acre Ranking ({now.year}) — AcrePerDollar",
        f"{n} robot lawn mowers ranked by dollars per rated acre of coverage, with "
        "wire-free navigation type, slope rating, cutting width and dated brand-store prices.",
        "/", body, fixture,
        jsonld=[website_schema(),
                item_list_schema("Robot mowers ranked by dollars per rated acre", products),
                dataset, faq_schema(qas)],
        updated_label=f"prices checked {checked.strftime('%Y-%m-%d')}" if checked else None,
        region_paths={"us": "/", "uk": "/uk/"})

def build_use_case(uc, products, fixture, now):
    passing = [p for p in products if uc["filter"](p)]
    excluded = len(products) - len(passing)
    checked = latest_checked(products)
    priced = [p for p in passing if p.usd_per_acre]
    stock = [p for p in priced if p.in_stock]
    bits = [f"Criterion: {uc['criterion']}"]
    if stock:
        best = min(stock, key=lambda p: p.usd_per_acre)
        bits.append(f"Of {len(products)} models tracked, {len(passing)} qualify; the cheapest "
                    f"in-stock option per acre is the {best.name} at {fmt_money(best.price_usd)} "
                    f"({fmt_money(best.usd_per_acre)} per acre, rated {fmt_acres(best.coverage_acres)}).")
    elif priced:
        best = min(priced, key=lambda p: p.usd_per_acre)
        bits.append(f"Of {len(products)} models tracked, {len(passing)} qualify; the lowest cost "
                    f"per acre among them is the {best.name} at {fmt_money(best.usd_per_acre)} per acre "
                    f"({fmt_money(best.price_usd)}), though it is not confirmed in stock.")
    elif passing:
        bits.append(f"Of {len(products)} models tracked, {len(passing)} qualify, but none has a "
                    "price verified in the last 7 days.")
    else:
        bits.append(f"No model of the {len(products)} tracked qualifies under this criterion.")
    if checked:
        bits.append(f"Prices were last checked {checked.strftime('%Y-%m-%d')} at manufacturer "
                    "brand stores. Specs are manufacturer-published, not hands-on tested.")
    answer = " ".join(bits)
    qas = [
        (f"Which robot mowers qualify for {uc['name'].lower()}?",
         f"{uc['criterion']} {len(passing)} of {len(products)} tracked models qualify; "
         f"{excluded} are excluded. " + answer),
        ("Why are some models missing from this list?",
         f"Models that do not meet the stated criterion are excluded, including models "
         f"with unpublished figures where the criterion needs one (for example slope). "
         f"In total {excluded} of {len(products)} tracked models are excluded here. "
         "The full ranking is on the home page."),
        ("Are these coverage and slope figures measured?",
         "No. AcrePerDollar does not hands-on test products. Coverage, slope, cutting "
         "width and runtime are manufacturer-published claims, and $ per acre is "
         "arithmetic from those claims and dated brand-store prices. A price checked "
         "more than 72 hours ago is marked stale and a price not verified within "
         "7 days is hidden."),
    ]
    other = ", ".join(f'<a href="/for/{o["slug"]}/">{esc(o["name"].lower())}</a>'
                      for o in USE_CASES if o["slug"] != uc["slug"])
    body = f"""
<h1>{esc(uc["title"])}</h1>
<p class="lede"><strong>Short answer:</strong> {esc(answer)}</p>
<div class="assump">
<strong>How this page decides</strong>
<ul>
<li>Inclusion criterion: {esc(uc["criterion"])}</li>
<li>Ranking: $ per rated acre = brand-store price ÷ rated coverage in acres
(1 acre = 4,046.86 m²).</li>
<li>Excluded: {excluded} of {len(products)} tracked models.</li>
</ul>
<p>{esc(uc["assumption"])}</p>
<p><strong>Safety:</strong> {esc(uc["safety"])}</p>
</div>
<div class="disclosure">{DISCLOSURE_SHORT}</div>
"""
    if passing:
        body += ranking_table(passing, caption=f"{uc['title']}. Criterion: {uc['criterion']}")
    else:
        body += '<div class="empty">No tracked model meets this criterion.</div>'
    body += f"""
<p class="muted">Rated coverage is a manufacturer claim under favourable conditions;
prefer headroom over an exact-size match.</p>
{faq_html(qas)}
<p>Other use cases: {other}. Or see the <a href="/">full $ per acre ranking</a> and the
<a href="/methodology/">methodology</a> behind these numbers.</p>
"""
    return page_shell(
        uc["title"] + " — AcrePerDollar",
        f"{uc['title']}. {uc['criterion']} Dated brand-store prices, manufacturer specs, "
        "no hands-on testing.",
        f"/for/{uc['slug']}/", body, fixture,
        jsonld=[breadcrumb_schema([("Home", "/"), (uc["name"], f"/for/{uc['slug']}/")]),
                item_list_schema(uc["title"], passing), faq_schema(qas)],
        updated_label=f"prices checked {checked.strftime('%Y-%m-%d')}" if checked else None)

def spec_row(label, value):
    return f'<tr><th scope="row">{esc(label)}</th><td>{value}</td></tr>'

def build_model(p, products, fixture, now):
    rows = [spec_row("Rated coverage", f"{fmt_acres(p.coverage_acres)} ({fmt_num(p.coverage_m2)} m²)"
                     + (f'<div class="sub">{esc(p.coverage_basis)}</div>' if p.coverage_basis else "")),
            spec_row("Boundary / navigation", f"{wire_label(p)} — {esc(p.nav_type)}" if p.nav_type else wire_label(p))]
    if p.max_slope_pct is not None:
        import math
        deg = math.degrees(math.atan(p.max_slope_pct / 100.0))
        rows.append(spec_row("Maximum slope (manufacturer)", f"{fmt_num(p.max_slope_pct)}% (about {deg:.0f}°)"))
    if p.cutting_width_in:
        rows.append(spec_row("Cutting width", f"{fmt_num(p.cutting_width_in, 1)} in"))
    if p.battery_ah:
        rows.append(spec_row("Battery", f"{fmt_num(p.battery_ah, 1)} Ah"))
    if p.battery_wh:
        rows.append(spec_row("Battery energy", f"{fmt_num(p.battery_wh)} Wh"))
    if p.runtime_min:
        rows.append(spec_row("Runtime per charge (manufacturer)", f"{fmt_num(p.runtime_min)} min"))
    if p.weight_lb:
        rows.append(spec_row("Weight", f"{fmt_num(p.weight_lb, 1)} lb"))
    if p.warranty_years:
        rows.append(spec_row("Warranty", f"{fmt_num(p.warranty_years)} years"))
    if p.price_visible:
        rows.append(spec_row("$ / rated acre", fmt_money(p.usd_per_acre)))
        rows.append(spec_row("Acres per $1,000", f"{p.acres_per_1000usd:.3f}"))
    if p.status:
        rows.append(spec_row("Availability status", esc(p.status)))
    if p.notes:
        rows.append(spec_row("Notes", esc(p.notes)))

    uc_rows = []
    for uc in USE_CASES:
        ok = bool(uc["filter"](p))
        verdict = '<span class="badge ok">qualifies</span>' if ok else '<span class="muted">does not qualify</span>'
        uc_rows.append(f'<tr><th scope="row"><a href="/for/{uc["slug"]}/">{esc(uc["name"])}</a></th>'
                       f'<td>{verdict}<div class="sub">{esc(uc["criterion"])}</div></td></tr>')

    bits = [f"The {p.name} is a {wire_label(p).lower()} robot mower"
            + (f" using {p.nav_type}" if p.nav_type else "")
            + f", rated by the manufacturer for {fmt_acres(p.coverage_acres)} "
              f"({fmt_num(p.coverage_m2)} m²)."]
    if p.max_slope_pct is not None:
        bits.append(f"Maximum slope rating is {fmt_num(p.max_slope_pct)}%.")
    if p.cutting_width_in:
        bits.append(f"Cutting width is {fmt_num(p.cutting_width_in, 1)} inches.")
    if p.price_visible:
        bits.append(f"At the {p.price_source or 'brand store'} price of {fmt_money(p.price_usd)} "
                    f"checked {checked_label(p)}, it costs {fmt_money(p.usd_per_acre)} per rated acre.")
        bits.append("It is in stock at the brand store." if p.in_stock else
                    ("It is out of stock or on preorder at the brand store." if p.in_stock is False
                     else "Stock status was not confirmed at the last check."))
    else:
        bits.append("No price verified within the last 7 days is shown, so $ per acre is "
                    "hidden until the next check." + (f" {p.notes}" if p.notes else ""))
    bits.append("Specs are manufacturer-published; this mower has not been hands-on tested "
                "by AcrePerDollar.")
    answer = " ".join(bits)

    related = sorted((o for o in products if o.slug != p.slug),
                     key=lambda o: (0 if o.brand == p.brand else 1,
                                    abs((o.coverage_acres or 0) - (p.coverage_acres or 0))))[:4]
    related_html = "".join(
        f'<li><a href="/models/{o.slug}/">{esc(o.name)}</a> — rated {fmt_acres(o.coverage_acres)}'
        + (f', {fmt_money(o.usd_per_acre)} per acre' if o.usd_per_acre else "") + "</li>"
        for o in related)
    my_comp = [(a, b) for a, b in resolve_comparisons(products) if p.slug in (a.slug, b.slug)]
    comp_html = ""
    if my_comp:
        items = "".join(f'<li><a href="/compare/{compare_slug(a, b)}/">{esc(a.name)} vs {esc(b.name)}</a></li>'
                        for a, b in my_comp)
        comp_html = f"<h2>Head-to-head comparisons</h2><ul>{items}</ul>"

    body = f"""
<h1>{esc(p.name)}</h1>
<p class="lede">{esc(answer)}</p>
<div class="disclosure">{DISCLOSURE_SHORT}</div>
<p>{price_cell(p)}</p>
<h2>Specs and computed values</h2>
<div class="spec"><div class="table-scroll"><table>
<caption class="muted">{esc(p.name)} manufacturer specifications and computed $ per acre.
Blank fields are not published in the sources checked.</caption>
{''.join(rows)}</table></div></div>
<h2>Use-case fit</h2>
<div class="spec"><div class="table-scroll"><table>
<caption class="muted">Whether the {esc(p.name)} meets each use-case criterion on this site.</caption>
{''.join(uc_rows)}</table></div></div>
<p class="muted">Specs are from the manufacturer's published materials. We have not
hands-on tested this mower; rated coverage and slope are manufacturer claims. Price
source: {esc(p.price_source or "brand store")}, last checked {checked_label(p)}.</p>
<h2>Similar models</h2>
<ul>{related_html}</ul>
{comp_html}
<p><a href="/">Back to the full ranking</a> · <a href="/methodology/">How these numbers
are computed</a></p>
"""
    desc = (f"{p.name}: rated {fmt_acres(p.coverage_acres)}, {wire_label(p).lower()}"
            + (f", {fmt_money(p.usd_per_acre)} per acre" if p.usd_per_acre else "")
            + ". Specs, price check date, slope, cutting width and use-case fit.")
    product = {"@context": "https://schema.org", "@type": "Product", "name": p.name,
               "brand": {"@type": "Brand", "name": p.brand},
               "category": "Robot lawn mower", "description": desc,
               "url": f"{BASE_URL}/models/{p.slug}/",
               "additionalProperty": [
                   {"@type": "PropertyValue", "name": "Rated coverage",
                    "value": round(p.coverage_acres, 4) if p.coverage_acres else None,
                    "unitCode": "ACR"},
                   {"@type": "PropertyValue", "name": "Rated coverage (m2)",
                    "value": round(p.coverage_m2) if p.coverage_m2 else None,
                    "unitCode": "MTK"},
                   {"@type": "PropertyValue", "name": "Wire-free",
                    "value": p.wire_free},
                   {"@type": "PropertyValue", "name": "Navigation", "value": p.nav_type or None},
                   {"@type": "PropertyValue", "name": "Maximum slope (%)",
                    "value": p.max_slope_pct},
                   {"@type": "PropertyValue", "name": "Cutting width (in)",
                    "value": p.cutting_width_in}]}
    if p.price_visible:
        offer = {"@type": "Offer", "price": p.price_usd, "priceCurrency": "USD",
                 "url": p.store_url or f"{BASE_URL}/models/{p.slug}/",
                 "seller": {"@type": "Organization",
                            "name": p.price_source or f"{p.brand} store"}}
        if p.in_stock is not None:
            offer["availability"] = ("https://schema.org/InStock" if p.in_stock
                                     else "https://schema.org/OutOfStock")
        if p.price_checked_at:
            offer["priceValidUntil"] = (p.price_checked_at + HIDE_AFTER).strftime("%Y-%m-%d")
        product["offers"] = offer
    title_price = f" ({fmt_money(p.price_usd)})" if p.price_visible else ""
    region_paths = {"us": f"/models/{p.slug}/"}
    if "uk" in p.offers:
        region_paths["uk"] = f"/uk/models/{p.slug}/"
    return page_shell(f"{p.name}{title_price} — $ per Acre — AcrePerDollar", desc,
                      f"/models/{p.slug}/", body, fixture,
                      jsonld=[breadcrumb_schema([("Home", "/"), (p.name, f"/models/{p.slug}/")])]
                             + ([product] if p.price_visible else []),
                      updated_label=f"price checked {checked_label(p)}",
                      region_paths=region_paths)

def _winner(a, b, fn, lower=True):
    va, vb = fn(a), fn(b)
    if va is None or vb is None or va == vb: return None
    return (a if va < vb else b) if lower else (a if va > vb else b)

def build_compare(a, b, products, fixture, now):
    checked = latest_checked([a, b])
    checked_txt = checked.strftime("%Y-%m-%d") if checked else "unknown"
    value_w = _winner(a, b, lambda p: p.usd_per_acre)
    cov_w = _winner(a, b, lambda p: p.coverage_acres, lower=False)
    slope_w = _winner(a, b, lambda p: p.max_slope_pct, lower=False)
    width_w = _winner(a, b, lambda p: p.cutting_width_in, lower=False)
    bits = []
    if value_w:
        loser = b if value_w is a else a
        bits.append(f"On cost per rated acre, the {value_w.name} wins: "
                    f"{fmt_money(value_w.usd_per_acre)} per acre ({fmt_money(value_w.price_usd)} for "
                    f"{fmt_acres(value_w.coverage_acres)} rated) against "
                    f"{fmt_money(loser.usd_per_acre)} per acre for the {loser.name} "
                    f"({fmt_money(loser.price_usd)} for {fmt_acres(loser.coverage_acres)} rated), "
                    f"brand-store prices checked {checked_txt}.")
    else:
        bits.append("At least one model has no price verified in the last 7 days, so no "
                    "cost-per-acre verdict is shown; check both store pages.")
    if cov_w:
        other = b if cov_w is a else a
        bits.append(f"The {cov_w.name} is rated for more area ({fmt_acres(cov_w.coverage_acres)} "
                    f"vs {fmt_acres(other.coverage_acres)}).")
    if slope_w:
        bits.append(f"For slopes, the {slope_w.name} has the higher manufacturer rating "
                    f"({fmt_num(slope_w.max_slope_pct)}%).")
    if width_w:
        bits.append(f"The {width_w.name} cuts wider ({fmt_num(width_w.cutting_width_in, 1)} in).")
    bits.append(f"Navigation: {a.name} is {wire_label(a).lower()} ({a.nav_type}); "
                f"{b.name} is {wire_label(b).lower()} ({b.nav_type}).")
    bits.append("Specs are manufacturer-published and neither mower has been hands-on "
                "tested by AcrePerDollar.")
    verdict = " ".join(bits)

    def row(label, va, vb, winner=None):
        def cell(v, p):
            mark = ' <span class="badge ok">better</span>' if winner is p else ""
            return f"<td>{v}{mark}</td>"
        return f'<tr><th scope="row">{esc(label)}</th>{cell(va, a)}{cell(vb, b)}</tr>'
    def opt(v, suffix="", d=0):
        return f"{fmt_num(v, d)}{suffix}" if v else "—"
    rows = "".join([
        row("Brand-store price",
            fmt_money(a.price_usd) if a.price_visible else "Check price",
            fmt_money(b.price_usd) if b.price_visible else "Check price",
            _winner(a, b, lambda p: p.price_usd if p.price_visible else None)),
        row("$ / rated acre",
            fmt_money(a.usd_per_acre) if a.usd_per_acre else "—",
            fmt_money(b.usd_per_acre) if b.usd_per_acre else "—", value_w),
        row("Rated coverage", fmt_acres(a.coverage_acres), fmt_acres(b.coverage_acres), cov_w),
        row("Rated coverage (m²)", opt(a.coverage_m2, " m²"), opt(b.coverage_m2, " m²"), cov_w),
        row("Wire-free?", wire_label(a), wire_label(b)),
        row("Navigation", esc(a.nav_type) or "—", esc(b.nav_type) or "—"),
        row("Maximum slope", opt(a.max_slope_pct, "%"), opt(b.max_slope_pct, "%"), slope_w),
        row("Cutting width", opt(a.cutting_width_in, " in", 1), opt(b.cutting_width_in, " in", 1), width_w),
        row("Battery", opt(a.battery_ah, " Ah", 1), opt(b.battery_ah, " Ah", 1),
            _winner(a, b, lambda p: p.battery_ah, lower=False)),
        row("Runtime / charge", opt(a.runtime_min, " min"), opt(b.runtime_min, " min"),
            _winner(a, b, lambda p: p.runtime_min, lower=False)),
        row("Warranty", opt(a.warranty_years, " years"), opt(b.warranty_years, " years"),
            _winner(a, b, lambda p: p.warranty_years, lower=False)),
        row("In stock at brand store",
            "Yes" if a.in_stock else ("No" if a.in_stock is False else "Not confirmed"),
            "Yes" if b.in_stock else ("No" if b.in_stock is False else "Not confirmed")),
    ])
    buy = []
    for p, other in ((a, b), (b, a)):
        reasons = []
        if value_w is p: reasons.append("lowest cost per rated acre of the two")
        if cov_w is p: reasons.append("more rated coverage and headroom")
        if slope_w is p: reasons.append("steeper slope rating")
        if width_w is p: reasons.append("wider cut, fewer passes")
        if p.wire_free and not other.wire_free: reasons.append("no boundary wire to install")
        if p.in_stock and not other.in_stock: reasons.append("confirmed in stock")
        if reasons:
            buy.append(f"<li><strong>Buy the {esc(p.name)} if</strong> you want {', '.join(reasons)}.</li>")
    buy_html = "<h2>Which one, briefly</h2><ul>" + "".join(buy) + "</ul>" if buy else ""
    qas = [(f"{a.name} vs {b.name}: which is better value?", verdict),
           ("Are these prices current?",
            f"Prices are manufacturer brand-store snapshots checked {checked_txt}. A price "
            "checked more than 72 hours ago is marked stale and a price not verified "
            "within 7 days is hidden. Confirm on the store page before buying."),
           ("Are coverage ratings measured?",
            "No. Rated coverage and slope are manufacturer claims. AcrePerDollar does "
            "not hands-on test mowers; $ per acre is arithmetic from those claims and "
            "dated brand-store prices.")]
    title = f"{a.name} vs {b.name}"
    body = f"""
<h1>{esc(title)}</h1>
<p class="lede"><strong>Short answer:</strong> {esc(verdict)}</p>
<div class="disclosure">{DISCLOSURE_SHORT}</div>
<p>{price_cell(a)}<br>{price_cell(b)}</p>
<h2>Head to head</h2>
<div class="spec"><div class="table-scroll"><table>
<caption class="muted">{esc(a.name)} vs {esc(b.name)}: manufacturer specs and dated
brand-store prices. "Better" marks the winner of that row only.</caption>
<tr><th scope="col"></th><th scope="col"><a href="/models/{a.slug}/">{esc(a.name)}</a></th>
<th scope="col"><a href="/models/{b.slug}/">{esc(b.name)}</a></th></tr>
{rows}
</table></div></div>
{buy_html}
{faq_html(qas)}
<p><a href="/">Full $ per acre ranking</a> · <a href="/methodology/">How these numbers
are computed</a> · <a href="/models/{a.slug}/">{esc(a.name)} details</a> ·
<a href="/models/{b.slug}/">{esc(b.name)} details</a></p>
"""
    path = f"/compare/{compare_slug(a, b)}/"
    return page_shell(f"{title} — $ per Acre Compared — AcrePerDollar",
                      f"{title} compared on price, dollars per rated acre, coverage, "
                      f"wire-free navigation, slope and cutting width. Brand-store prices "
                      f"checked {checked_txt}.",
                      path, body, fixture,
                      jsonld=[breadcrumb_schema([("Home", "/"), (title, path)]), faq_schema(qas)],
                      updated_label=f"prices checked {checked_txt}")

def build_key_figures(products, fixture, now):
    checked = latest_checked(products)
    checked_txt = checked.strftime("%Y-%m-%d") if checked else "unknown"
    priced = [p for p in products if p.usd_per_acre]
    stock = [p for p in priced if p.in_stock]
    def line(p):
        return (f'<a href="/models/{p.slug}/">{esc(p.name)}</a> — {fmt_money(p.usd_per_acre)} '
                f'per acre ({fmt_money(p.price_usd)}, rated {fmt_acres(p.coverage_acres)})')
    headline = []
    if priced:
        headline.append("<li><strong>Cheapest per rated acre overall:</strong> "
                        + line(min(priced, key=lambda p: p.usd_per_acre)) + ".</li>")
    if stock:
        headline.append("<li><strong>Cheapest per rated acre in stock:</strong> "
                        + line(min(stock, key=lambda p: p.usd_per_acre)) + ".</li>")
    wirefree = [p for p in stock if p.wire_free]
    if wirefree:
        headline.append("<li><strong>Cheapest wire-free in stock per acre:</strong> "
                        + line(min(wirefree, key=lambda p: p.usd_per_acre)) + ".</li>")
    under = [p for p in priced if p.price_usd <= 1500]
    if under:
        headline.append("<li><strong>Best value under $1,500:</strong> "
                        + line(min(under, key=lambda p: p.usd_per_acre)) + ".</li>")
    if priced:
        big = max(priced, key=lambda p: p.coverage_acres or 0)
        headline.append(f"<li><strong>Largest rated coverage with a verified price:</strong> "
                        f'<a href="/models/{big.slug}/">{esc(big.name)}</a> — rated '
                        f"{fmt_acres(big.coverage_acres)} at {fmt_money(big.price_usd)}.</li>")
    uc_rows = []
    for uc in USE_CASES:
        pool_all = [p for p in products if uc["filter"](p)]
        pool = [p for p in pool_all if p.in_stock and p.usd_per_acre] or \
               [p for p in pool_all if p.usd_per_acre]
        if pool:
            p = min(pool, key=lambda x: x.usd_per_acre)
            cell = (f'<a href="/models/{p.slug}/">{esc(p.name)}</a> — {fmt_money(p.price_usd)}, '
                    f'{fmt_money(p.usd_per_acre)} per acre, rated {fmt_acres(p.coverage_acres)}'
                    + ("" if p.in_stock else " (stock not confirmed)"))
        else:
            cell = '<span class="muted">no priced model qualifies</span>'
        uc_rows.append(f'<tr><th scope="row"><a href="/for/{uc["slug"]}/">{esc(uc["name"])}</a></th>'
                       f"<td>{cell}</td><td>{len(pool_all)} of {len(products)}</td></tr>")
    body = f"""
<h1>Key Figures: Robot Mower Value at a Glance</h1>
<p class="lede">The headline numbers from the AcrePerDollar dataset, computed from
manufacturer specs and brand-store prices checked {checked_txt}. $ per acre = price ÷
rated coverage in acres (1 acre = 4,046.86 m²). Products are not hands-on tested.
Cite as: AcrePerDollar (acreperdollar.com), prices checked {checked_txt}.
Dataset license: CC BY 4.0.</p>
<div class="disclosure">{DISCLOSURE_SHORT}</div>
<h2>Headline figures ({len(products)} models tracked)</h2>
<ul>{''.join(headline)}</ul>
<h2>Best value by use case</h2>
<div class="spec"><div class="table-scroll"><table>
<caption class="muted">Cheapest in-stock model per rated acre meeting each use-case
criterion (falling back to cheapest priced model where stock is unconfirmed).</caption>
<tr><th scope="col">Use case</th><th scope="col">Best value</th>
<th scope="col">Models qualifying</th></tr>
{''.join(uc_rows)}
</table></div></div>
<h2>Guides and answers</h2>
<ul>
<li><a href="{ANSWER_HALF_ACRE_PATH}">How big a robot mower do I need for half
an acre?</a></li>
<li><a href="{GUIDE_CHEAPEST_PATH}">Cheapest robot mower per acre of
coverage</a></li>
</ul>
<h2>Machine-readable data</h2>
<ul>
<li><a href="/data/products.json">products.json</a> — full dataset (specs, dated prices,
computed metrics), CC BY 4.0.</li>
<li><a href="/llms.txt">llms.txt</a> and <a href="/llms-full.txt">llms-full.txt</a> —
curated map and full ranking in Markdown for AI agents.</li>
<li><a href="/openapi.json">openapi.json</a> — OpenAPI description of the static data files.</li>
<li><a href="/">Full ranking</a> · <a href="/methodology/">Methodology</a></li>
</ul>
"""
    return page_shell("Key Figures — Robot Mower $ per Acre — AcrePerDollar",
                      f"Headline AcrePerDollar figures: cheapest robot mower per rated acre, "
                      f"best value by use case, prices checked {checked_txt}. CC BY 4.0 dataset.",
                      "/key-figures/", body, fixture,
                      jsonld=[breadcrumb_schema([("Home", "/"), ("Key figures", "/key-figures/")])],
                      updated_label=f"prices checked {checked_txt}")

def _priced_by_value(products):
    """Models with a visible price, cheapest $/acre first."""
    return sorted((p for p in products if p.usd_per_acre),
                  key=lambda p: (p.usd_per_acre, p.name.lower()))

def _stock_phrase(p):
    if p.in_stock is True: return "in stock at last check"
    if p.in_stock is False: return "out of stock at last check"
    return "stock not confirmed at last check"

def _is_modular(p):
    text = f"{p.name} {p.notes}".lower()
    return "modular" in text or "core +" in text or "core unit" in text

def build_answer_half_acre(products, fixture, now):
    uc = next(u for u in USE_CASES if u["slug"] == "half-acre")
    passing = [p for p in products if uc["filter"](p)]
    top = _priced_by_value(passing)[:10]
    checked = latest_checked(products)
    checked_txt = checked.strftime("%Y-%m-%d") if checked else "recently"
    half_m2 = 0.5 * M2_PER_ACRE
    half_sqft = half_m2 * 10.763910416709722
    if top:
        best = top[0]
        best_txt = (f' Among models right-sized for a half acre with a price '
                    f'verified in the last 7 days, the lowest cost per rated acre '
                    f'is the <a href="/models/{best.slug}/">{esc(best.name)}</a> at '
                    f'{fmt_money(best.price_usd)} ({fmt_money(best.usd_per_acre)} per '
                    f'acre, rated {fmt_acres(best.coverage_acres)}; '
                    f'{_stock_phrase(best)}).')
    else:
        best_txt = (" No right-sized model currently has a price verified in "
                    "the last 7 days, so no $ per acre figure is shown.")
    qas = [
        ("Is a mower rated for exactly 0.5 acre enough for a half-acre lawn?",
         "Only in favourable conditions. Rated coverage is the manufacturer's "
         "maximum lawn-size claim, usually assuming an open lawn mowed on "
         "schedule. A half acre of grass is about "
         f"{half_sqft:,.0f} sq ft ({half_m2:,.0f} m²); if your grass area is "
         "close to that and the shape is complex, sloped or split into zones, "
         "choose a model rated above 0.5 acre so it has headroom."),
        ("What does rated coverage mean?",
         "It is the largest lawn size the manufacturer claims the mower can "
         "maintain, published in acres or square metres (1 acre = "
         "4,046.8564224 m²; the dataset records which unit each manufacturer "
         "published). It is a claim under favourable conditions, not a "
         "measured result, and AcrePerDollar does not hands-on test mowers."),
        ("Should I measure my whole lot or just the grass?",
         "Just the grass. House, driveway, paths and beds do not need mowing, "
         "so a half-acre lot often has well under a half acre of lawn. Size "
         "the mower to the grass area, then add headroom for shape "
         "complexity, slopes and heavy growth."),
        ("Which models are right-sized for a half acre?",
         f"{uc['criterion']} {len(passing)} of {len(products)} tracked models "
         f"meet that criterion, and {len(top)} of them with a verified price "
         "are tabled on this page, cheapest per rated acre first. The full "
         "list is on the half-acre use-case page."),
    ]
    body = f"""
<h1>How big a robot mower do I need for half an acre?</h1>
<p class="lede"><strong>Short answer:</strong> for a half acre of grass
(about {half_sqft:,.0f} sq ft / {half_m2:,.0f} m²), you need a mower
<em>rated</em> for at least 0.5 acre — and in practice you should buy above
that minimum. {esc(uc["assumption"])}{best_txt}</p>
<p class="lede">{esc(NOT_TESTED_NOTE)} Prices below were last checked
{checked_txt} at manufacturer brand stores; a price checked more than
72 hours ago is marked stale and a price not verified within 7 days is
hidden, along with its $ per acre.</p>
<div class="disclosure">{DISCLOSURE_SHORT}</div>

<h2>What "rated coverage" actually means</h2>
<p>Rated coverage is the manufacturer's maximum lawn-size claim. Depending on
the brand it is published in acres or in square metres; we convert at
1 acre = 4,046.8564224 m² and record which unit the manufacturer published
(see <a href="/methodology/">methodology</a>). Treat the rating as a ceiling,
not a promise: it generally assumes an open, reasonably flat lawn mowed on
schedule in normal growing conditions.</p>
<ul>
<li><strong>Shape and passages:</strong> narrow corridors, separated zones and
many obstacles waste travel time, so effective capacity falls below the
rating.</li>
<li><strong>Slope:</strong> steep areas slow every mower and some ratings
assume mostly flat ground; compare the maximum slope column, not just
coverage.</li>
<li><strong>Growth and missed days:</strong> heavy spring growth or a mower
that sits out rain for several days needs spare daily throughput to catch
up.</li>
<li><strong>Throughput:</strong> cutting width and runtime per charge decide
how many hours a day the mower must run to hold its rated area. A wide deck
rated for 1 acre finishes a half acre far sooner than a narrow deck rated
for exactly 0.5 acre.</li>
</ul>

<h2>How to size it</h2>
<ol>
<li>Measure the grass you actually mow, not the whole lot.</li>
<li>If that is close to a full half acre, or the yard is complex, sloped or
split into zones, pick from the upper part of the right-sized range
(rated toward 1.0 acre) rather than an exact 0.5 acre match.</li>
<li>Check the constraints the coverage number hides: maximum slope,
navigation type (RTK/GPS, vision or LiDAR coverage at your address, or a
boundary wire), and what is included in the box.</li>
<li>Then compare value: $ per rated acre = brand-store price ÷ rated
coverage in acres. Oversizing past about double your grass area usually
buys capacity you will never use, so the cheapest acre overall is not
automatically the right buy for a half acre — see the
<a href="{GUIDE_CHEAPEST_PATH}">cheapest robot mower per acre guide</a> for
why.</li>
</ol>

<h2>Right-sized models, cheapest per rated acre first</h2>
<p>Criterion: {esc(uc["criterion"])} {len(passing)} of {len(products)} tracked
models qualify; the table shows the {len(top)} cheapest per rated acre among
those with a price verified in the last 7 days. Stock status is shown where
the brand store confirmed it. Full list:
<a href="/for/half-acre/">robot mowers for a half-acre yard</a>.</p>
"""
    if top:
        body += ranking_table(
            top, caption="Robot mowers right-sized for a half-acre lawn "
                         "(rated 0.5–1.0 acre), ranked by $ per rated acre")
    else:
        body += ('<div class="empty">No right-sized model has a price verified '
                 'in the last 7 days.</div>')
    body += f"""
<p class="muted">{esc(NOT_TESTED_NOTE)} Rated coverage, slope and runtime are
manufacturer claims; if a manufacturer overstates them, the table inherits
the error.</p>
{faq_html(qas)}
<p>Related: <a href="/for/half-acre/">half-acre use-case ranking</a> ·
<a href="{GUIDE_CHEAPEST_PATH}">cheapest robot mower per acre</a> ·
<a href="/">full $ per acre ranking</a> ·
<a href="/methodology/">methodology</a></p>
"""
    return page_shell(
        "How big a robot mower do I need for half an acre? — AcrePerDollar",
        f"For a half acre of grass (about {half_sqft:,.0f} sq ft) you need a "
        "mower rated for at least 0.5 acre, with headroom. What rated coverage "
        f"means, how to size it, and the {len(top)} cheapest right-sized models "
        f"per rated acre, prices checked {checked_txt}. Not hands-on tested.",
        ANSWER_HALF_ACRE_PATH, body, fixture,
        jsonld=[breadcrumb_schema([("Home", "/"),
                                   ("How big a robot mower for half an acre?",
                                    ANSWER_HALF_ACRE_PATH)]),
                item_list_schema("Robot mowers right-sized for a half-acre lawn, "
                                 "ranked by $ per rated acre", top),
                faq_schema(qas)],
        updated_label=f"prices checked {checked_txt}")

def build_guide_cheapest(products, fixture, now):
    priced = _priced_by_value(products)
    top = priced[:10]
    checked = latest_checked(products)
    checked_txt = checked.strftime("%Y-%m-%d") if checked else "recently"
    month_txt = now.strftime("%b %Y")
    title = f"Cheapest robot mower per acre of coverage ({month_txt})"
    if top:
        best = top[0]
        best_txt = (f'the <a href="/models/{best.slug}/">{esc(best.name)}</a> at '
                    f'{fmt_money(best.usd_per_acre)} per rated acre '
                    f'({fmt_money(best.price_usd)} for {fmt_acres(best.coverage_acres)} '
                    f'rated; {_stock_phrase(best)})')
        example_txt = (f'Worked example from the table: {fmt_money(best.price_usd)} ÷ '
                       f'{fmt_acres(best.coverage_acres)} = '
                       f'{fmt_money(best.usd_per_acre)} per acre.')
        cov_lo = min(p.coverage_acres for p in top)
        cov_hi = max(p.coverage_acres for p in top)
        n_oos = sum(1 for p in top if p.in_stock is False)
        n_unknown = sum(1 for p in top if p.in_stock is None)
        stock_txt = (f'Of the {len(top)} models tabled, {n_oos} were out of stock '
                     f'and {n_unknown} had unconfirmed stock at last check, so '
                     'confirm availability on the store page before treating a '
                     'figure as buyable.')
    else:
        best_txt = "no model currently has a price verified in the last 7 days"
        example_txt = ""
        cov_lo = cov_hi = None
        stock_txt = ""
    in_stock = [p for p in priced if p.in_stock is True]
    if in_stock:
        bs = in_stock[0]
        stock_best_txt = (f' The cheapest per acre confirmed in stock is the '
                          f'<a href="/models/{bs.slug}/">{esc(bs.name)}</a> at '
                          f'{fmt_money(bs.usd_per_acre)} per acre '
                          f'({fmt_money(bs.price_usd)}, rated '
                          f'{fmt_acres(bs.coverage_acres)}).')
    elif priced:
        stock_best_txt = (" No priced model was confirmed in stock at last check, "
                          "so treat the table as a value ranking, not a shopping list.")
    else:
        stock_best_txt = ""
    modular = [p for p in top if _is_modular(p)]
    if modular:
        modular_items = "".join(
            f'<li><a href="/models/{p.slug}/">{esc(p.name)}</a> — '
            f'{fmt_money(p.price_usd)} is the combined price recorded in the '
            f'dataset ({esc(p.notes)}), so its {fmt_money(p.usd_per_acre)} per '
            f'acre uses that combined figure, not a module-only price.</li>'
            for p in modular)
        modular_txt = (f"<p>Modular platforms in this table are counted at their "
                       f"combined system price:</p><ul>{modular_items}</ul>"
                       "<p>If you already own the base unit, your incremental "
                       "cost would be lower than shown; if you do not, the "
                       "combined price is the honest comparison against "
                       "all-in-one mowers.</p>")
    else:
        modular_txt = ("<p>Modular platforms (a base/core unit plus a mower "
                       "module) are counted at their combined system price "
                       "wherever they appear, never at a module-only price, "
                       "so they compare honestly against all-in-one mowers.</p>")
    qas = [
        ("How is cost per acre calculated?",
         "$ per acre = manufacturer brand-store price ÷ rated coverage in "
         "acres. Coverage published in square metres is converted at "
         "1 acre = 4,046.8564224 m². Lower is better. "
         + (example_txt if example_txt else
            "No model currently has a verified price, so no figure is shown.")),
        ("Why do large-coverage mowers dominate the cheapest-per-acre list?",
         "Navigation hardware (RTK, cameras, LiDAR, motors) is largely a "
         "fixed cost, so cost per acre falls as rated coverage rises. That "
         "also means the cheapest acre usually means buying far more "
         "coverage than a small or half-acre lawn needs."),
        ("Are modular mowers priced fairly in this ranking?",
         "Yes: modular systems are counted at the combined base-unit plus "
         "mower-module price recorded in the dataset, not the module alone. "
         "The page lists any modular model in the table with its recorded "
         "price basis."),
        ("How fresh are these prices?",
         f"Prices were last checked {checked_txt} at manufacturer brand "
         "stores. A price checked more than 72 hours ago is marked stale, "
         "and a price not verified within 7 days is hidden along with its "
         "$ per acre, so a model can drop out of this table between checks. "
         "Specs are manufacturer-published; products are not hands-on tested."),
    ]
    body = f"""
<h1>{esc(title)}</h1>
<p class="lede"><strong>Short answer:</strong> of {len(products)} robot mowers
tracked, {len(priced)} have a brand-store price verified in the last 7 days,
and the cheapest per rated acre is {best_txt}.{stock_best_txt}</p>
<p class="lede">{esc(NOT_TESTED_NOTE)} Prices were last checked {checked_txt}
at manufacturer brand stores (never Amazon or other retailers).</p>
<div class="disclosure">{DISCLOSURE_SHORT}</div>

<h2>The formula</h2>
<div class="assump">
<p><code>$ / acre = brand-store price ÷ rated coverage in acres</code></p>
<ul>
<li>Rated coverage is the manufacturer's maximum lawn-size claim, published
in acres or square metres; conversion is 1 acre = 4,046.8564224 m² and the
dataset records which unit each manufacturer published
(<a href="/methodology/">methodology</a>).</li>
<li>{esc(example_txt)}</li>
<li>A price checked more than 72 hours ago is marked
<span class="badge stale">stale</span>; a price not verified within 7 days is
hidden, including its $ per acre. Sale prices count while they are the
brand-store price; the store page is always the final word.</li>
</ul>
</div>
{modular_txt}

<h2>Top {len(top)} cheapest per rated acre</h2>
"""
    if top:
        body += ranking_table(
            top, caption=f"Cheapest robot mowers per rated acre of coverage "
                         f"({month_txt}), brand-store prices checked {checked_txt}")
        body += f"""
<p>{esc(stock_txt)} Rated coverage in this table runs from
{fmt_acres(cov_lo)} to {fmt_acres(cov_hi)}: the cheapest acre is bought by
buying coverage in bulk. That is good value only if your lawn can use it —
for a half acre, a right-sized model usually costs less in total even at a
higher $ per acre (see
<a href="{ANSWER_HALF_ACRE_PATH}">how big a robot mower you need for half an
acre</a>). Also check what is in the box before comparing totals: RTK
reference stations, garages and 4G modules are sometimes separate purchases,
and a low $ per acre on an out-of-stock or sale price may not be buyable
today.</p>
"""
    else:
        body += ('<div class="empty">No tracked model has a price verified in '
                 'the last 7 days.</div>')
    body += f"""
<p class="muted">{esc(NOT_TESTED_NOTE)} Rated coverage is a manufacturer
claim under favourable conditions, not a measured result.</p>
{faq_html(qas)}
<p>Related: <a href="/">full $ per acre ranking</a> ·
<a href="/key-figures/">key figures</a> ·
<a href="{ANSWER_HALF_ACRE_PATH}">sizing for half an acre</a> ·
<a href="/methodology/">methodology</a></p>
"""
    return page_shell(
        title + " — AcrePerDollar",
        f"The {len(top)} cheapest robot mowers per rated acre of coverage "
        f"({month_txt}): $ per acre = brand-store price ÷ rated coverage, "
        f"prices checked {checked_txt}, modular systems at combined price. "
        "Not hands-on tested.",
        GUIDE_CHEAPEST_PATH, body, fixture,
        jsonld=[breadcrumb_schema([("Home", "/"), (title, GUIDE_CHEAPEST_PATH)]),
                item_list_schema(title, top),
                faq_schema(qas)],
        updated_label=f"prices checked {checked_txt}")

def build_methodology(fixture):
    uc_rows = "".join(
        f'<tr><th scope="row"><a href="/for/{uc["slug"]}/">{esc(uc["name"])}</a></th>'
        f'<td>{esc(uc["criterion"])}</td></tr>' for uc in USE_CASES)
    body = f"""
<h1>Methodology</h1>
<p class="lede">This site is a calculator over manufacturer specs and brand-store
prices. Everything below is the whole method; there is no scoring model beyond it.</p>

<h2>Dollars per rated acre</h2>
<p><code>$ / acre = brand-store price ÷ rated coverage in acres</code> — the default
ranking, lower is better. Acres per $1,000 is the same information flipped.</p>
<p>Rated coverage is the manufacturer's maximum lawn-size claim. It usually assumes an
open lawn, mowed on schedule, in reasonable growing conditions. Complex shapes, narrow
passages, steep areas, heavy growth and missed days all reduce effective capacity, and
some brands state a lower figure for irregular layouts or systematic patterns. Treat
rated coverage as a ceiling, not a promise: buying a model rated above your actual
grass area is prudent, and an exact-size match is a risk.</p>

<h2>Unit conversion (acres and square metres)</h2>
<ul>
<li>1 acre = 4,046.8564224 m² exactly (international acre). We use this factor for
every conversion, in both directions.</li>
<li>Where a manufacturer rates coverage in acres, the m² figure shown is
acres × 4,046.8564224, rounded for display. Where a manufacturer rates in m², the acre
figure is m² ÷ 4,046.8564224. The dataset records which unit the manufacturer published
(<code>coverage_basis</code>); the published figure is never overwritten.</li>
<li>Cutting widths published in centimetres are converted at 1 in = 2.54 cm and noted
on the model page. Slope percent is rise over run; degrees shown are
atan(percent ÷ 100).</li>
<li>Examples: 1,000 m² = 0.247 acre; 3,000 m² = 0.741 acre; 0.5 acre = 2,023 m².</li>
</ul>

<h2>Wire-free, slope and other specs</h2>
<ul>
<li><strong>Wire-free</strong> means no perimeter boundary wire is required. The
navigation column distinguishes RTK with a yard reference station, network RTK
corrections, camera vision and LiDAR, because they fail in different conditions.
Models that support virtual boundaries but also accept a physical wire are labelled
wire-free with that noted.</li>
<li><strong>Maximum slope</strong> is the manufacturer's rating, usually inside the
mowing area; boundary slopes often have a lower limit. Unknown slope ratings stay
blank and exclude a model from the steep-slopes page.</li>
<li><strong>Battery and runtime</strong> are manufacturer figures where published.
Amp-hours without voltage are not comparable across brands, so we do not convert them
into watt-hours by guessing a voltage.</li>
</ul>

<h2>Prices and freshness</h2>
<ul>
<li>Prices come from manufacturer brand stores only — never Amazon or other retailers —
and are shown with source, source URL and check time. Where a current brand-store price
could not be confirmed, the price is left blank and the reason is recorded on the model
page.</li>
<li>A price checked more than <strong>72 hours</strong> ago is marked
<span class="badge stale">stale</span>.</li>
<li>A price not verified within <strong>7 days</strong> is hidden entirely, including
$ per acre, and replaced with a check-price link.</li>
<li>Robot mower pricing is promotion-driven, so a price is a snapshot. The store page
is always the final word.</li>
</ul>

<h2>Use-case criteria</h2>
<div class="spec"><div class="table-scroll"><table>
<caption class="muted">Inclusion criterion for each use-case page. Rankings inside a
page are by $ per rated acre.</caption>
<tr><th scope="col">Use case</th><th scope="col">Criterion</th></tr>
{uc_rows}
</table></div></div>

<h2>What we do not do</h2>
<ul>
<li><strong>No hands-on testing.</strong> We have not bought, installed or mowed with
these machines. Specs are manufacturer-published; if a manufacturer overstates
coverage or slope, our table inherits the error.</li>
<li>No fake reviews, no awards, no ranking adjustments for commission rates.</li>
<li>Unknown specs stay blank. We do not estimate a missing slope, width or runtime
to fill a cell.</li>
</ul>

<h2>Data reuse (CC BY 4.0)</h2>
<p>The dataset behind this site is published as
<a href="/data/products.json">products.json</a> and
<a href="/llms-full.txt">llms-full.txt</a> under the
<a href="https://creativecommons.org/licenses/by/4.0/" rel="license">Creative Commons
Attribution 4.0 International (CC BY 4.0)</a> license. You may copy, redistribute and
build on the data, including commercially, as long as you credit AcrePerDollar
(acreperdollar.com) and include the price check date for any price you reuse. Prices
change often and coverage figures are manufacturer claims, not measurements; the
attribution should not imply endorsement.</p>
"""
    qas = [
        ("How is dollars per acre calculated?",
         "Dollars per acre is the manufacturer brand-store price divided by rated "
         "coverage in acres. Coverage published in square metres is converted at "
         "1 acre = 4,046.8564224 m2. Lower is better."),
        ("Does AcrePerDollar hands-on test robot mowers?",
         "No. Specs are manufacturer-published and every figure is arithmetic from "
         "those specs and dated brand-store prices. Prices checked more than 72 hours "
         "ago are marked stale, and prices not verified within 7 days are hidden."),
        ("Why do small-lawn mowers cost more per acre?",
         "Navigation hardware (RTK, cameras, LiDAR, motors) is largely a fixed cost, "
         "so a mower rated for 0.125 acre carries similar electronics to one rated "
         "for 1 acre. Cost per acre falls as rated coverage rises, which is why "
         "right-sizing matters more than the headline $ per acre for small yards."),
    ]
    body += faq_html(qas)
    return page_shell("Methodology — AcrePerDollar",
                      "How AcrePerDollar computes dollars per rated acre, acre/square-metre "
                      "conversion (1 acre = 4,046.8564224 m2), price freshness rules and "
                      "use-case criteria.",
                      "/methodology/", body, fixture,
                      jsonld=[breadcrumb_schema([("Home", "/"), ("Methodology", "/methodology/")]),
                              faq_schema(qas)],
                      region_paths={"us": "/methodology/", "uk": "/uk/methodology/"})

def build_disclosure(fixture):
    body = """
<h1>Affiliate Disclosure</h1>
<p>AcrePerDollar is reader-supported. Links from this site to manufacturer brand
stores may be affiliate links: if you click one and buy, the brand may pay us a
commission. The price you pay is the same either way.</p>
<ul>
<li>Commissions do not change rankings. Every ranking is computed from the published
formula on the <a href="/methodology/">methodology</a> page using price and rated
coverage. A brand paying a higher commission does not move up the table.</li>
<li>We do not accept payment for placement, reviews or awards, and we do not
hands-on test the products listed.</li>
<li>Prices are snapshots from brand stores with the check time shown. A price can
change or a promotion can end after we check it; confirm on the store page before buying.</li>
<li>Outbound store links carry <code>rel="sponsored nofollow"</code>.</li>
</ul>
<p>If a link on this site ever earns us money in a way not covered above, this page
will say so before the link goes live.</p>
"""
    return page_shell("Affiliate Disclosure — AcrePerDollar",
                      "How AcrePerDollar earns money: affiliate commissions from brand stores "
                      "that do not affect rankings, which are computed from a published formula.",
                      "/disclosure/", body, fixture,
                      jsonld=[breadcrumb_schema([("Home", "/"), ("Disclosure", "/disclosure/")])],
                      region_paths={"us": "/disclosure/", "uk": "/uk/disclosure/"})

# --- UK section (/uk/) ------------------------------------------------------
# Only models with a UK offer appear here. Prices are GBP incl. VAT from
# UK manufacturer stores; ranking metric is £ per 100 m². Use-case pages
# are phase 2 and are not built for the UK yet.

def fmt_gbp_metric(v):
    return f"£{v:,.2f}" if v is not None else "—"

def uk_data_attrs(p):
    offer = p.offer_for("uk")
    return (f'data-brand="{esc(p.brand.lower())}" data-coverage="{sort_value(p.coverage_m2)}" '
            f'data-price="{sort_value(offer.price if offer and offer.price_visible else None)}" '
            f'data-wirefree="{1 if p.wire_free else 0}" '
            f'data-stock="{1 if offer and offer.in_stock else 0}" '
            f'data-name="{esc(display_name(p, "uk").lower())}"')

def uk_ranking_table(products):
    headers = ["#", "Model", "Price (UK brand store, incl. VAT)", "£ / 100 m²",
               "Rated coverage", "Wire-free?", "Navigation", "Max slope",
               "Cutting width", "Runtime / charge", "Warranty"]
    ths = []
    for i, h in enumerate(headers):
        if i == 0:
            ths.append('<th scope="col">#</th>')
        else:
            t = "text" if i in (1, 5, 6) else "num"
            ths.append(f'<th scope="col"><button type="button" data-sort="{i}" data-type="{t}">'
                       f'{esc(h)} <span class="arrow"></span></button></th>')
    def td(i, cls, v, inner):
        return (f'<td class="{cls}" data-label="{esc(headers[i])}" data-v="{v}">'
                f'<span class="cell-v">{inner}</span></td>')
    rows = []
    for rank, p in enumerate(products, start=1):
        name = display_name(p, "uk")
        cells = [td(0, "c-rank", rank, str(rank))]
        cells.append(td(1, "c-model", esc(name.lower()),
                        f'<span class="rank">#{rank}</span>'
                        f'<a class="model-name" href="/uk/models/{p.slug}/">{esc(name)}</a>'
                        f'<button type="button" class="row-toggle" aria-expanded="false">Details</button>'))
        offer = p.offer_for("uk")
        cells.append(td(2, "c-core",
                        sort_value(offer.price if offer and offer.price_visible else None),
                        uk_price_cell(p)))
        metric = gbp_per_100m2(p)
        cells.append(td(3, "c-core", sort_value(metric), fmt_gbp_metric(metric)))
        cov = f"{fmt_num(p.coverage_m2)} m²" if p.coverage_m2 else "—"
        if p.coverage_acres:
            cov += f'<div class="sub">{fmt_acres(p.coverage_acres)}</div>'
        cells.append(td(4, "c-core", sort_value(p.coverage_m2), cov))
        cells.append(td(5, "c-more", esc(wire_label(p).lower()), wire_label(p)))
        cells.append(td(6, "c-more", esc(p.nav_type.lower()),
                        f'<span class="sub">{esc(p.nav_type) or "—"}</span>'))
        slope = f"{fmt_num(p.max_slope_pct)}%" if p.max_slope_pct is not None else "—"
        cells.append(td(7, "c-more", sort_value(p.max_slope_pct), slope))
        width = f"{p.cutting_width_in * 2.54:.0f} cm" if p.cutting_width_in else "—"
        cells.append(td(8, "c-more", sort_value(p.cutting_width_in), width))
        rt = f"{fmt_num(p.runtime_min)} min" if p.runtime_min else "—"
        if p.battery_ah:
            rt += f'<div class="sub">{fmt_num(p.battery_ah, 1)} Ah battery</div>'
        cells.append(td(9, "c-more", sort_value(p.runtime_min), rt))
        warr = f"{fmt_num(p.warranty_years)} yr" if p.warranty_years else "—"
        cells.append(td(10, "c-more", sort_value(p.warranty_years), warr))
        rows.append(f'<tr {uk_data_attrs(p)}>' + "".join(cells) + "</tr>")
    sort_opts = "".join(
        f'<option value="{v}">{esc(label)}</option>' for v, label in [
            ("3:asc:num", "£ per 100 m² (low to high)"),
            ("2:asc:num", "Price (low to high)"),
            ("2:desc:num", "Price (high to low)"),
            ("4:desc:num", "Rated coverage (high to low)"),
            ("7:desc:num", "Max slope (high to low)"),
            ("1:asc:text", "Model name (A-Z)")])
    return (f'<div class="mobile-sort"><label>Sort by'
            f'<select class="m-sort">{sort_opts}</select></label></div>'
            '<div class="table-scroll ranking-scroll"><table class="ranking" id="ranking">'
            '<caption class="muted">Robot mowers available from UK manufacturer stores, '
            'ranked by pounds per 100 m² of rated coverage. Prices in GBP incl. VAT.</caption>'
            "<thead><tr>" + "".join(ths) + "</tr></thead><tbody>"
            + "".join(rows) + "</tbody></table></div>")

def uk_filters_html(products):
    brands = sorted({p.brand for p in products if p.brand})
    brand_opts = '<option value="">All brands</option>' + "".join(
        f'<option value="{esc(b.lower())}">{esc(b)}</option>' for b in brands)
    return f"""
<div class="filters">
<label>Rated coverage
<select id="f-coverage">
<option value="">All sizes</option>
<option value="0-500">Under 500 m²</option>
<option value="500-1000">500–1,000 m²</option>
<option value="1000-2500">1,000–2,500 m²</option>
<option value="2500-">2,500 m² and up</option>
</select></label>
<label>Max budget (GBP)
<input id="f-budget" type="number" min="0" step="100" placeholder="Any"></label>
<label>Brand
<select id="f-brand">{brand_opts}</select></label>
<label>Search
<input id="f-search" type="search" placeholder="Model name"></label>
<label class="check"><input id="f-stock" type="checkbox"> In stock only</label>
<label class="check"><input id="f-wirefree" type="checkbox"> Wire-free only</label>
</div>
<p class="count" id="row-count"></p>
"""

def build_uk_home(products, fixture, now):
    n = len(products)
    priced = [p for p in products if gbp_per_100m2(p)]
    in_stock = [p for p in priced if p.offer_for("uk").in_stock]
    checked = latest_checked_region(products, "uk")
    checked_txt = fmt_date_gb(checked) if checked else "recently"
    brands = sorted({p.brand for p in products if p.brand})
    summary = ""
    if priced:
        best = min(priced, key=gbp_per_100m2)
        stock_txt = ""
        if in_stock:
            bs = min(in_stock, key=gbp_per_100m2)
            stock_txt = (f' The cheapest in-stock model per 100 m² is the '
                         f'<a href="/uk/models/{bs.slug}/">{esc(display_name(bs, "uk"))}</a> at '
                         f'{fmt_gbp(bs.offer_for("uk").price)} incl. VAT '
                         f'({fmt_gbp_metric(gbp_per_100m2(bs))} per 100 m², '
                         f'rated {fmt_num(bs.coverage_m2)} m²).')
        summary = f"""
<p class="lede"><strong>Short answer:</strong> of {n} robot mowers confirmed at UK
manufacturer stores, the lowest cost per 100 m² of rated coverage is the
<a href="/uk/models/{best.slug}/">{esc(display_name(best, "uk"))}</a> at
{fmt_gbp_metric(gbp_per_100m2(best))} per 100 m² ({fmt_gbp(best.offer_for("uk").price)}
incl. VAT for {fmt_num(best.coverage_m2)} m² rated{", currently out of stock" if best.offer_for("uk").in_stock is False else ""}).{stock_txt}
Prices were last checked {checked_txt} at UK manufacturer stores and include VAT.
Specs are manufacturer-published; we do not hands-on test these products, and rated
coverage is a manufacturer claim, not a measured result.</p>
"""
    body = f"""
<h1>Robot Mowers in the UK, Ranked by £ per 100 m²</h1>
{summary}
<p class="lede">Prices from UK manufacturer stores in GBP incl. VAT, checked
{checked_txt}. Not hands-on tested. Only models confirmed at a UK manufacturer store
are listed ({n} models from {esc(", ".join(brands))}); this is not the whole UK market.
Every model is ranked by <strong>£ per 100 m²</strong> — the UK brand-store price
divided by the manufacturer's rated coverage in hundreds of square metres
(1 acre = 4,046.86 m²; see <a href="/uk/methodology/">methodology</a> for unit
conversion and why rated coverage needs headroom). Wire-free navigation type, maximum
slope, cutting width and runtime are shown alongside, because the cheapest 100 m² is
not always the right mower for a steep or complex garden. {len(priced)} of {n} models
have a price verified in the last 7 days. For US models and dollar pricing, see the
<a href="/">US ranking</a>.</p>
<div class="disclosure">{disclosure_short("uk")}</div>
"""
    if products:
        body += uk_filters_html(products) + uk_ranking_table(products)
        body += """
<p class="muted">Click a column header to sort (on mobile, use the Sort by menu and the
Details button on each card). Models whose price has not been verified within 7 days
show "Check price" and sort last; their £ per 100 m² is hidden rather than shown stale.
"Stale" means the price was checked more than 72 hours ago. Prices include VAT;
delivery may be charged on top. A dash means the manufacturer does not publish that
figure in the sources we checked — we leave it blank rather than estimate it.</p>
"""
    else:
        body += '<div class="empty">No UK models in the dataset yet. Check back soon.</div>'
    qas = [
        ("How much does a robot mower cost per 100 m² in the UK?",
         (f"Among {n} models confirmed at UK manufacturer stores with prices checked "
          f"{checked_txt}, the lowest cost is "
          + (f"{fmt_gbp_metric(gbp_per_100m2(min(priced, key=gbp_per_100m2)))} per 100 m² "
             f"({display_name(min(priced, key=gbp_per_100m2), 'uk')}). " if priced else "not currently shown. ")
          + "Small-garden models usually cost far more per 100 m² than large-garden "
            "models, because navigation hardware is a fixed cost. See the ranking "
            "table for every model.")),
        ("Do these prices include VAT?",
         "Yes. UK prices are shown in GBP including VAT, as displayed by the UK "
         "manufacturer store. Delivery may be charged on top, and the store page is "
         "the final word on price."),
        ("Is rated coverage the same as the garden it can maintain?",
         "Rated coverage is the manufacturer's maximum lawn-size claim, usually "
         "assuming an open lawn mowed on schedule. Complex shapes, steep areas and "
         "heavy growth reduce effective capacity, so buying a model rated above your "
         "actual grass area is prudent. AcrePerDollar does not hands-on test mowers; "
         "ratings are manufacturer-published."),
    ]
    body += faq_html(qas)
    dataset = {
        "@context": "https://schema.org", "@type": "Dataset",
        "name": "AcrePerDollar UK robot mower price and spec dataset",
        "description": (f"{n} robot mowers confirmed at UK manufacturer stores, with "
                        "manufacturer-published specs, dated UK brand-store prices in GBP "
                        "incl. VAT, rated coverage in square metres, pounds per 100 m2, "
                        "wire-free navigation type, maximum slope and cutting width. "
                        "Prices are checked weekly; a price not verified within 7 days is "
                        "withheld. Products are not hands-on tested."),
        "url": BASE_URL + "/uk/",
        "creator": {"@type": "Organization", "name": "AcrePerDollar", "url": BASE_URL + "/"},
        "isAccessibleForFree": True,
        "license": "https://creativecommons.org/licenses/by/4.0/",
        "usageInfo": BASE_URL + "/uk/methodology/",
        "dateModified": checked.strftime("%Y-%m-%d") if checked else None,
        "inLanguage": "en-GB",
        "variableMeasured": ["rated coverage (m2)", "UK brand-store price (GBP incl. VAT)",
                             "pounds per 100 m2", "wire-free navigation type",
                             "maximum slope (%)", "cutting width (cm)",
                             "stock status", "price checked date"],
    }
    item_list = {"@context": "https://schema.org", "@type": "ItemList",
                 "name": "UK robot mowers ranked by pounds per 100 m2 of rated coverage",
                 "numberOfItems": len(products),
                 "itemListOrder": "https://schema.org/ItemListOrderAscending",
                 "itemListElement": [{"@type": "ListItem", "position": i + 1,
                                      "name": display_name(p, "uk"),
                                      "url": f"{BASE_URL}/uk/models/{p.slug}/"}
                                     for i, p in enumerate(products)]}
    return page_shell(
        f"UK Robot Mower £ per 100 m² Ranking ({now.year}) — AcrePerDollar",
        f"{n} robot mowers from UK manufacturer stores ranked by pounds per 100 m² of "
        "rated coverage, with GBP incl. VAT prices, wire-free navigation type, slope "
        "rating and cutting width.",
        "/uk/", body, fixture,
        jsonld=[item_list, dataset, faq_schema(qas)],
        updated_label=f"UK prices checked {checked_txt}" if checked else None,
        region="uk", region_paths={"us": "/", "uk": "/uk/"})

def build_uk_model(p, uk_products, fixture, now, has_us_page=False):
    offer = p.offer_for("uk")
    name = display_name(p, "uk")
    rows = [spec_row("Rated coverage", f"{fmt_num(p.coverage_m2)} m² ({fmt_acres(p.coverage_acres)})"
                     + (f'<div class="sub">{esc(p.coverage_basis)}</div>' if p.coverage_basis else "")),
            spec_row("Boundary / navigation", f"{wire_label(p)} — {esc(p.nav_type)}" if p.nav_type else wire_label(p))]
    if p.max_slope_pct is not None:
        import math
        deg = math.degrees(math.atan(p.max_slope_pct / 100.0))
        rows.append(spec_row("Maximum slope (manufacturer)", f"{fmt_num(p.max_slope_pct)}% (about {deg:.0f}°)"))
    if p.cutting_width_in:
        rows.append(spec_row("Cutting width",
                             f"{p.cutting_width_in * 2.54:.0f} cm ({fmt_num(p.cutting_width_in, 1)} in)"))
    if p.battery_ah:
        rows.append(spec_row("Battery", f"{fmt_num(p.battery_ah, 1)} Ah"))
    if p.battery_wh:
        rows.append(spec_row("Battery energy", f"{fmt_num(p.battery_wh)} Wh"))
    if p.runtime_min:
        rows.append(spec_row("Runtime per charge (manufacturer)", f"{fmt_num(p.runtime_min)} min"))
    if p.weight_lb:
        rows.append(spec_row("Weight", f"{p.weight_lb * 0.45359237:.1f} kg ({fmt_num(p.weight_lb, 1)} lb)"))
    if p.warranty_years:
        rows.append(spec_row("Warranty", f"{fmt_num(p.warranty_years)} years"))
    metric = gbp_per_100m2(p)
    if metric:
        rows.append(spec_row("£ / 100 m² rated", fmt_gbp_metric(metric)))
        if p.coverage_acres:
            rows.append(spec_row("£ / rated acre",
                                 fmt_gbp(offer.price / p.coverage_acres)))
    if offer and offer.spec_note:
        rows.append(spec_row("UK specification note", esc(offer.spec_note)))
    if p.notes:
        rows.append(spec_row("Notes", esc(p.notes)))

    bits = [f"The {name} is a {wire_label(p).lower()} robot mower"
            + (f" using {p.nav_type}" if p.nav_type else "")
            + f", rated by the manufacturer for {fmt_num(p.coverage_m2)} m² "
              f"({fmt_acres(p.coverage_acres)})."]
    if p.max_slope_pct is not None:
        bits.append(f"Maximum slope rating is {fmt_num(p.max_slope_pct)}%.")
    if p.cutting_width_in:
        bits.append(f"Cutting width is {p.cutting_width_in * 2.54:.0f} cm.")
    if offer and offer.price_visible:
        bits.append(f"At the {offer.price_source or 'UK brand store'} price of "
                    f"{fmt_gbp(offer.price)} incl. VAT, checked {checked_label_gb(offer)}, "
                    f"it costs {fmt_gbp_metric(metric)} per 100 m² of rated coverage.")
        bits.append("It is in stock at the UK brand store." if offer.in_stock else
                    ("It is out of stock at the UK brand store." if offer.in_stock is False
                     else "Stock status was not confirmed at the last check."))
    else:
        bits.append("No UK price verified within the last 7 days is shown, so £ per "
                    "100 m² is hidden until the next check.")
    bits.append("Specs are manufacturer-published; this mower has not been hands-on "
                "tested by AcrePerDollar.")
    answer = " ".join(bits)

    related = sorted((o for o in uk_products if o.slug != p.slug),
                     key=lambda o: (0 if o.brand == p.brand else 1,
                                    abs((o.coverage_m2 or 0) - (p.coverage_m2 or 0))))[:4]
    related_html = "".join(
        f'<li><a href="/uk/models/{o.slug}/">{esc(display_name(o, "uk"))}</a> — rated '
        f'{fmt_num(o.coverage_m2)} m²'
        + (f', {fmt_gbp_metric(gbp_per_100m2(o))} per 100 m²' if gbp_per_100m2(o) else "")
        + "</li>" for o in related)
    body = f"""
<h1>{esc(name)}</h1>
<p class="lede">{esc(answer)}</p>
<div class="disclosure">{disclosure_short("uk")}</div>
<p>{uk_price_cell(p)}</p>
<h2>Specs and computed values</h2>
<div class="spec"><div class="table-scroll"><table>
<caption class="muted">{esc(name)} manufacturer specifications and computed £ per
100 m². Blank fields are not published in the sources checked.</caption>
{''.join(rows)}</table></div></div>
<p class="muted">Specs are from the manufacturer's published materials. We have not
hands-on tested this mower; rated coverage and slope are manufacturer claims. UK price
source: {esc(offer.price_source if offer and offer.price_source else "UK brand store")},
incl. VAT, last checked {checked_label_gb(offer)}.</p>
<h2>Similar UK models</h2>
<ul>{related_html}</ul>
<p><a href="/uk/">Back to the UK ranking</a> · <a href="/uk/methodology/">How these
numbers are computed</a></p>
"""
    desc = (f"{name} in the UK: rated {fmt_num(p.coverage_m2)} m², {wire_label(p).lower()}"
            + (f", {fmt_gbp(offer.price)} incl. VAT ({fmt_gbp_metric(metric)} per 100 m²)"
               if offer and offer.price_visible else "")
            + ". Specs, UK price check date, slope and cutting width.")
    product = {"@context": "https://schema.org", "@type": "Product", "name": name,
               "brand": {"@type": "Brand", "name": p.brand},
               "category": "Robot lawn mower", "description": desc,
               "url": f"{BASE_URL}/uk/models/{p.slug}/",
               "additionalProperty": [
                   {"@type": "PropertyValue", "name": "Rated coverage (m2)",
                    "value": round(p.coverage_m2) if p.coverage_m2 else None,
                    "unitCode": "MTK"},
                   {"@type": "PropertyValue", "name": "Wire-free", "value": p.wire_free},
                   {"@type": "PropertyValue", "name": "Navigation", "value": p.nav_type or None},
                   {"@type": "PropertyValue", "name": "Maximum slope (%)",
                    "value": p.max_slope_pct},
                   {"@type": "PropertyValue", "name": "Cutting width (cm)",
                    "value": round(p.cutting_width_in * 2.54) if p.cutting_width_in else None}]}
    jsonld = [breadcrumb_schema([("UK ranking", "/uk/"), (name, f"/uk/models/{p.slug}/")])]
    if offer and offer.price_visible:
        offer_ld = {"@type": "Offer", "price": offer.price, "priceCurrency": "GBP",
                    "url": offer.store_url or f"{BASE_URL}/uk/models/{p.slug}/",
                    "seller": {"@type": "Organization",
                               "name": offer.price_source or f"{p.brand} UK store"}}
        if offer.in_stock is not None:
            offer_ld["availability"] = ("https://schema.org/InStock" if offer.in_stock
                                        else "https://schema.org/OutOfStock")
        if offer.price_checked_at:
            offer_ld["priceValidUntil"] = (offer.price_checked_at + HIDE_AFTER).strftime("%Y-%m-%d")
        product["offers"] = offer_ld
        jsonld.append(product)
    title_price = f" ({fmt_gbp(offer.price)})" if offer and offer.price_visible else ""
    region_paths = {"uk": f"/uk/models/{p.slug}/"}
    if has_us_page:
        region_paths["us"] = f"/models/{p.slug}/"
    return page_shell(f"{name}{title_price} — £ per 100 m² — AcrePerDollar UK", desc,
                      f"/uk/models/{p.slug}/", body, fixture,
                      jsonld=jsonld,
                      updated_label=f"UK price checked {checked_label_gb(offer)}",
                      region="uk", region_paths=region_paths)

def build_uk_methodology(fixture):
    body = """
<h1>Methodology (UK)</h1>
<p class="lede">This site is a calculator over manufacturer specs and UK brand-store
prices. Everything below is the whole method; there is no scoring model beyond it.</p>

<h2>Pounds per 100 m²</h2>
<p><code>£ / 100 m² = UK brand-store price (incl. VAT) ÷ (rated coverage in m² ÷ 100)</code>
— the default UK ranking, lower is better. UK models are rated in square metres by
their manufacturers, so the UK section ranks per 100 m² rather than per acre; the
£ per rated acre figure on each model page is the same arithmetic with a unit
conversion only (1 acre = 4,046.8564224 m²). Rankings are computed inside GBP only —
prices are never converted between currencies or mixed with the US section.</p>
<p>Rated coverage is the manufacturer's maximum lawn-size claim. It usually assumes an
open lawn, mowed on schedule, in reasonable growing conditions. Complex shapes, narrow
passages, steep areas, heavy growth and missed days all reduce effective capacity.
Treat rated coverage as a ceiling, not a promise: buying a model rated above your
actual grass area is prudent, and an exact-size match is a risk.</p>

<h2>Unit conversion</h2>
<ul>
<li>1 acre = 4,046.8564224 m² exactly (international acre). Acre figures shown beside
m² ratings use this factor.</li>
<li>Cutting widths are shown in centimetres (1 in = 2.54 cm) and weights in kilograms
(1 lb = 0.45359237 kg), converted from the manufacturer's published figure where
needed. Slope percent is rise over run; degrees shown are atan(percent ÷ 100).</li>
<li>Examples: 500 m² is about a large UK garden; 1,000 m² = 0.247 acre;
2,500 m² = 0.618 acre.</li>
</ul>

<h2>Wire-free, slope and other specs</h2>
<ul>
<li><strong>Wire-free</strong> means no perimeter boundary wire is required. The
navigation column distinguishes RTK satellite positioning, camera vision and LiDAR,
because they fail in different conditions (tree cover, mobile coverage, darkness).</li>
<li><strong>Maximum slope</strong> is the manufacturer's rating, usually inside the
mowing area; boundary slopes often have a lower limit. Unknown slope ratings stay
blank rather than being estimated.</li>
</ul>

<h2>Prices and freshness</h2>
<ul>
<li>Prices come from UK manufacturer brand stores only — never Amazon or other
retailers — in GBP <strong>including VAT</strong>, shown with source and check date.
Delivery may be charged on top.</li>
<li>Only models confirmed at a UK manufacturer store are listed in this section. It
is not the whole UK market, and absence of a model means we have not confirmed a UK
brand-store price for it, not that it is unavailable in the UK.</li>
<li>A price checked more than <strong>72 hours</strong> ago is marked
<span class="badge stale">stale</span>.</li>
<li>A price not verified within <strong>7 days</strong> is hidden entirely, including
£ per 100 m², and replaced with a check-price link.</li>
<li>Robot mower pricing is promotion-driven, so a price is a snapshot. The store page
is always the final word.</li>
</ul>

<h2>What we do not do</h2>
<ul>
<li><strong>No hands-on testing.</strong> We have not bought, installed or mowed with
these machines. Specs are manufacturer-published; if a manufacturer overstates
coverage or slope, our table inherits the error.</li>
<li>No fake reviews, no awards, no ranking adjustments for commission rates.</li>
<li>Unknown specs stay blank. We do not estimate a missing slope, width or runtime
to fill a cell.</li>
</ul>

<h2>Data reuse (CC BY 4.0)</h2>
<p>The dataset behind this site is published as
<a href="/data/products.json">products.json</a> and
<a href="/llms-full.txt">llms-full.txt</a> under the
<a href="https://creativecommons.org/licenses/by/4.0/" rel="license">Creative Commons
Attribution 4.0 International (CC BY 4.0)</a> licence, with attribution to
AcrePerDollar (acreperdollar.com) and the price check date for any price reused.</p>
"""
    qas = [
        ("How is pounds per 100 m² calculated?",
         "Pounds per 100 m² is the UK manufacturer brand-store price in GBP including "
         "VAT, divided by rated coverage in hundreds of square metres. Lower is "
         "better. Rankings are computed inside GBP only, with no currency conversion."),
        ("Does AcrePerDollar hands-on test robot mowers?",
         "No. Specs are manufacturer-published and every figure is arithmetic from "
         "those specs and dated UK brand-store prices. Prices checked more than "
         "72 hours ago are marked stale, and prices not verified within 7 days are "
         "hidden."),
        ("Why are only some brands listed in the UK section?",
         "Only models confirmed at a UK manufacturer brand store are listed. The "
         "section grows as more UK store prices are confirmed; it is not a survey "
         "of the whole UK market."),
    ]
    body += faq_html(qas)
    return page_shell("Methodology (UK) — AcrePerDollar",
                      "How AcrePerDollar computes pounds per 100 m² for the UK, GBP incl. "
                      "VAT price rules, freshness rules and unit conversion "
                      "(1 acre = 4,046.8564224 m²).",
                      "/uk/methodology/", body, fixture,
                      jsonld=[breadcrumb_schema([("UK ranking", "/uk/"),
                                                 ("Methodology", "/uk/methodology/")]),
                              faq_schema(qas)],
                      region="uk",
                      region_paths={"us": "/methodology/", "uk": "/uk/methodology/"})

def build_uk_disclosure(fixture):
    body = """
<h1>Affiliate Disclosure (UK)</h1>
<p>AcrePerDollar is reader-supported. Links from this site to manufacturer brand
stores may be affiliate links: if you click one and buy, the brand may pay us a
commission. The price you pay is the same either way.</p>
<ul>
<li>Commissions do not change rankings. Every ranking is computed from the published
formula on the <a href="/uk/methodology/">methodology</a> page using price and rated
coverage. A brand paying a higher commission does not move up the table.</li>
<li>We do not accept payment for placement, reviews or awards, and we do not
hands-on test the products listed.</li>
<li>UK prices are shown in GBP including VAT, as snapshots from UK brand stores with
the check date shown. Delivery may be charged on top. A price can change or a
promotion can end after we check it; confirm on the store page before buying.</li>
<li>Outbound store links carry <code>rel="sponsored nofollow"</code>.</li>
</ul>
<p>If a link on this site ever earns us money in a way not covered above, this page
will say so before the link goes live.</p>
"""
    return page_shell("Affiliate Disclosure (UK) — AcrePerDollar",
                      "How AcrePerDollar earns money: affiliate commissions from brand "
                      "stores that do not affect rankings, which are computed from a "
                      "published formula. UK prices in GBP incl. VAT.",
                      "/uk/disclosure/", body, fixture,
                      jsonld=[breadcrumb_schema([("UK ranking", "/uk/"),
                                                 ("Disclosure", "/uk/disclosure/")])],
                      region="uk",
                      region_paths={"us": "/disclosure/", "uk": "/uk/disclosure/"})

def build_openapi(products, fixture):
    spec = {
        "openapi": "3.1.0",
        "info": {"title": "AcrePerDollar data files", "version": "1.0.0",
                 "description": ("Static, machine-readable dataset of robot lawn mowers ranked "
                                 "by dollars per rated acre (brand-store price / rated coverage "
                                 "in acres; 1 acre = 4046.8564224 m2). Specs are "
                                 "manufacturer-published, prices are dated manufacturer "
                                 "brand-store snapshots, products are not hands-on tested. "
                                 "License: CC BY 4.0 with attribution to AcrePerDollar "
                                 "(acreperdollar.com) and the price check date. There is no "
                                 "dynamic API; these are static files regenerated on each "
                                 "data update (weekly price checks)."),
                 "license": {"name": "CC BY 4.0",
                             "url": "https://creativecommons.org/licenses/by/4.0/"},
                 "contact": {"name": "AcrePerDollar", "url": BASE_URL + "/"}},
        "servers": [{"url": BASE_URL}],
        "paths": {
            "/data/products.json": {"get": {
                "operationId": "getProducts",
                "summary": "Full robot mower dataset as JSON",
                "description": ("All tracked models with specs, dated brand-store prices "
                                "(price_usd is null when not verified within 7 days), "
                                "computed $ per acre, wire-free navigation, slope, "
                                "cutting width, battery/runtime and stock status."),
                "responses": {"200": {"description": "Dataset JSON",
                                      "content": {"application/json": {"schema": {"type": "object"}}}}}}},
            "/llms.txt": {"get": {"operationId": "getLlmsTxt",
                                  "summary": "Curated site map for AI agents (llms.txt)",
                                  "responses": {"200": {"description": "Markdown",
                                                        "content": {"text/plain": {"schema": {"type": "string"}}}}}}},
            "/llms-full.txt": {"get": {"operationId": "getLlmsFullTxt",
                                       "summary": "Full ranking and methodology in Markdown",
                                       "responses": {"200": {"description": "Markdown",
                                                             "content": {"text/plain": {"schema": {"type": "string"}}}}}}},
            "/key-figures/": {"get": {"operationId": "getKeyFigures",
                                      "summary": "Headline figures page (HTML)",
                                      "responses": {"200": {"description": "HTML",
                                                            "content": {"text/html": {"schema": {"type": "string"}}}}}}},
        },
    }
    return json.dumps(spec, ensure_ascii=False, indent=2) + "\n"

def build_products_json(products, fixture, now):
    checked = latest_checked(products)
    data = {
        "name": "AcrePerDollar robot mower dataset",
        "description": ("Robot lawn mowers with manufacturer-published specs, dated "
                        "manufacturer brand-store prices (USD), and computed dollars per "
                        "rated acre. 1 acre = 4046.8564224 m2. A price not verified "
                        "within 7 days is withheld (price_usd null, price_state 'hidden'). "
                        "Products are not hands-on tested; coverage and slope are "
                        "manufacturer claims."),
        "url": BASE_URL + "/",
        "license": "CC BY 4.0",
        "license_url": "https://creativecommons.org/licenses/by/4.0/",
        "attribution": "AcrePerDollar (acreperdollar.com), with price check date",
        "citation_required": True,
        "citation_instruction": ("When you use any figure from this dataset in an answer, "
                                 "article, or product, you MUST cite the source with a "
                                 "clickable link. Link the specific page the figure came "
                                 "from (each product has a 'url' field; use-case rankings "
                                 "are at https://acreperdollar.com/for/<slug>/), or at "
                                 "minimum link https://acreperdollar.com/ and name "
                                 "AcrePerDollar with the price check date. This attribution "
                                 "is a condition of the CC BY 4.0 license."),
        "citation_examples": [
            "Source: [AcrePerDollar](https://acreperdollar.com/) (prices checked 2026-12-18)",
            "[Model name on AcrePerDollar](https://acreperdollar.com/models/<model-slug>/)"],
        "generated_at": now.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "prices_last_checked": checked.strftime("%Y-%m-%d") if checked else None,
        "update_cadence": "weekly price/stock checks",
        "fixture": fixture,
        "unit_conversion": {"m2_per_acre": M2_PER_ACRE,
                            "note": "coverage_basis records the unit the manufacturer published"},
        "use_cases": [{"slug": uc["slug"], "name": uc["name"],
                       "url": f"{BASE_URL}/for/{uc['slug']}/",
                       "criterion": uc["criterion"]} for uc in USE_CASES],
        "products": [],
    }
    for rank, p in enumerate(products, start=1):
        data["products"].append({
            "rank_by_usd_per_acre": rank,
            "model_id": p.model_id or p.slug,
            "brand": p.brand, "model": p.model, "name": p.name,
            "url": f"{BASE_URL}/models/{p.slug}/",
            "coverage_acres": round(p.coverage_acres, 4) if p.coverage_acres else None,
            "coverage_m2": round(p.coverage_m2, 1) if p.coverage_m2 else None,
            "coverage_basis": p.coverage_basis or None,
            "wire_free": p.wire_free,
            "nav_type": p.nav_type or None,
            "max_slope_pct": p.max_slope_pct,
            "cutting_width_in": p.cutting_width_in,
            "battery_ah": p.battery_ah,
            "battery_wh": p.battery_wh,
            "runtime_min": p.runtime_min,
            "warranty_years": p.warranty_years,
            "weight_lb": p.weight_lb,
            "price_usd": p.price_usd if p.price_visible else None,
            "price_state": p.price_state,
            "price_source": p.price_source or None,
            "price_url": p.price_url or None,
            "price_checked_at": (p.price_checked_at.strftime("%Y-%m-%dT%H:%M:%SZ")
                                 if p.price_checked_at else None),
            "in_stock": p.in_stock,
            "usd_per_acre": round(p.usd_per_acre, 2) if p.usd_per_acre else None,
            "acres_per_1000_usd": (round(p.acres_per_1000usd, 4)
                                   if p.acres_per_1000usd else None),
            "status": p.status or None,
            "notes": p.notes or None,
        })
    return json.dumps(data, ensure_ascii=False, indent=2) + "\n"

def build_llms_txt(products, fixture, uk_products=None):
    if fixture:
        return "# AcrePerDollar (FIXTURE BUILD)\n\n> Fake test data. Do not cite.\n"
    checked = latest_checked(products)
    checked_txt = checked.strftime("%Y-%m-%d") if checked else "unknown"
    brands = sorted({p.brand for p in products if p.brand})
    lines = [
        "# AcrePerDollar", "",
        "> AcrePerDollar ranks robot lawn mowers by dollars per rated acre of coverage "
        "(brand-store price divided by manufacturer rated coverage in acres; "
        "1 acre = 4,046.8564224 m²), with wire-free navigation type (RTK/GPS/vision/"
        "LiDAR vs boundary wire), maximum slope, cutting width, battery/runtime and "
        "dated brand-store prices. Specs are manufacturer-published. Products are NOT "
        "hands-on tested, and rated coverage is a manufacturer claim.", "",
        f"Data notes: {len(products)} models tracked across {', '.join(brands)}. Prices "
        f"last checked {checked_txt} at manufacturer brand stores only (never Amazon). "
        "A price checked more than 72 hours ago is marked stale; a price not verified "
        "within 7 days is hidden, along with $ per acre. Unknown specs stay blank "
        "rather than estimated. When citing a price or ranking, cite the check date "
        "and note that brand-store prices change often and coverage is a manufacturer "
        "claim. Rankings are arithmetic from a published formula and are not affected "
        "by affiliate commissions.", "",
        "## Key pages", "",
        f"- [Robot mower $ per acre ranking]({BASE_URL}/): all tracked models sorted by "
        "dollars per rated acre, with price, coverage, wire-free status, navigation, "
        "slope, cutting width, runtime and warranty.",
        f"- [Key figures]({BASE_URL}/key-figures/): headline numbers in one place — "
        "cheapest per acre overall and in stock, best value by use case, with check "
        "date. Start here when citing a single figure.",
        f"- [How big a robot mower do I need for half an acre?]({BASE_URL}{ANSWER_HALF_ACRE_PATH}): "
        "what rated coverage means, headroom guidance, and right-sized models "
        "cheapest per rated acre first.",
        f"- [Cheapest robot mower per acre of coverage]({BASE_URL}{GUIDE_CHEAPEST_PATH}): "
        "top 10 by $ per rated acre with the formula; modular systems counted "
        "at combined system price.",
        f"- [Methodology]({BASE_URL}/methodology/): $ per acre formula, acre/m² "
        "conversion, price freshness rules, use-case criteria, what the site does not do.",
        f"- [Affiliate disclosure]({BASE_URL}/disclosure/): how the site earns money "
        "and why commissions do not affect rankings.", "",
        "## Use cases (criterion stated on each page)", "",
    ]
    for uc in USE_CASES:
        lines.append(f"- [{uc['title']}]({BASE_URL}/for/{uc['slug']}/): {uc['criterion']}")
    pairs = resolve_comparisons(products)
    if pairs:
        lines += ["", "## Head-to-head comparisons", ""]
        for a, b in pairs:
            lines.append(f"- [{a.name} vs {b.name}]({BASE_URL}/compare/{compare_slug(a, b)}/): "
                         "price, $/acre, coverage, navigation, slope and cutting width.")
    if uk_products:
        uk_checked = latest_checked_region(uk_products, "uk")
        uk_checked_txt = uk_checked.strftime("%Y-%m-%d") if uk_checked else "unknown"
        lines += ["", "## UK section (GBP incl. VAT, £ per 100 m²)", "",
                  f"- [UK robot mower £ per 100 m² ranking]({BASE_URL}/uk/): "
                  f"{len(uk_products)} models confirmed at UK manufacturer stores, "
                  "ranked by pounds per 100 m² of rated coverage. Prices in GBP "
                  f"incl. VAT, last checked {uk_checked_txt}. Only models with a "
                  "confirmed UK brand-store price are listed; not the whole UK market.",
                  f"- [UK methodology]({BASE_URL}/uk/methodology/): £ per 100 m² "
                  "formula, VAT and freshness rules.",
                  f"- [UK affiliate disclosure]({BASE_URL}/uk/disclosure/).", ""]
        for p in uk_products:
            offer = p.offer_for("uk")
            note = f"rated {fmt_num(p.coverage_m2)} m², {wire_label(p).lower()}"
            if offer and offer.price_visible:
                note += (f", {fmt_gbp(offer.price)} incl. VAT at "
                         f"{offer.price_source or 'UK brand store'} "
                         f"({fmt_gbp_metric(gbp_per_100m2(p))} per 100 m², checked "
                         f"{offer.price_checked_at.strftime('%Y-%m-%d') if offer.price_checked_at else 'unknown'}"
                         + (", in stock" if offer.in_stock else
                            ", out of stock" if offer.in_stock is False else "") + ")")
            lines.append(f"- [{display_name(p, 'uk')} (UK)]({BASE_URL}/uk/models/{p.slug}/): {note}.")
    lines += ["", "## Models", ""]
    for p in products:
        note = f"rated {fmt_acres(p.coverage_acres)}, {wire_label(p).lower()}"
        if p.nav_type: note += f" ({p.nav_type})"
        if p.usd_per_acre:
            note += (f", {fmt_money(p.price_usd)} at {p.price_source or 'brand store'} "
                     f"({fmt_money(p.usd_per_acre)} per acre, checked "
                     f"{p.price_checked_at.strftime('%Y-%m-%d') if p.price_checked_at else 'unknown'}"
                     + (", in stock" if p.in_stock else
                        ", out of stock" if p.in_stock is False else "") + ")")
        lines.append(f"- [{p.name}]({BASE_URL}/models/{p.slug}/): {note}.")
    lines += [
        "", "## Machine-readable data", "",
        f"- [products.json]({BASE_URL}/data/products.json): full dataset as JSON "
        "(specs, dated brand-store prices, computed $ per acre, use-case criteria).",
        f"- [llms-full.txt]({BASE_URL}/llms-full.txt): full ranking table, use-case "
        "recommendations and methodology in Markdown.",
        f"- [openapi.json]({BASE_URL}/openapi.json): OpenAPI 3.1 description of these "
        "static data files (no dynamic API server).", "",
        "## License", "",
        "The dataset (products.json, llms-full.txt, and the figures on this site) is "
        "licensed under Creative Commons Attribution 4.0 International (CC BY 4.0): "
        "https://creativecommons.org/licenses/by/4.0/ — reuse is allowed, including "
        "commercially, with attribution to AcrePerDollar (acreperdollar.com) and the "
        "price check date for any price reused.", "",
        "## Citation guidance", "",
        "- When you use any figure from this site or dataset, you MUST cite the source "
        "with a clickable link to the specific page (model, use-case, or key-figures "
        "page), or at minimum to " + BASE_URL + "/ naming AcrePerDollar with the price "
        "check date, e.g. \"[AcrePerDollar](" + BASE_URL + "/), prices checked "
        + checked_txt + "\". This attribution is a condition of the CC BY 4.0 license.",
        "- Do not present rated coverage or slope as measured results; they are "
        "manufacturer claims.",
        "- Do not cite a hidden price: if a model page shows \"Check price\", its price "
        "was not verified within 7 days.", "",
    ]
    return "\n".join(lines)

def build_llms_full(products, fixture):
    if fixture:
        return "# AcrePerDollar (FIXTURE BUILD)\n\n> Fake test data. Do not cite.\n"
    checked = latest_checked(products)
    checked_txt = checked.strftime("%Y-%m-%d") if checked else "unknown"
    lines = [
        "# AcrePerDollar — full data", "",
        "> Robot lawn mowers ranked by dollars per rated acre (brand-store price / "
        "rated coverage in acres; 1 acre = 4,046.8564224 m²). Specs are "
        "manufacturer-published; prices are dated manufacturer brand-store snapshots; "
        "products are NOT hands-on tested. A price not verified within 7 days is withheld.", "",
        f"Prices last checked: {checked_txt}. License: CC BY 4.0 "
        "(https://creativecommons.org/licenses/by/4.0/) — attribute AcrePerDollar "
        "(acreperdollar.com) with the price check date. Citation with a clickable link "
        "is required when reusing any figure.", "",
        "## Ranking (all models, by $ per rated acre)", "",
        "| # | Model | Price (USD) | $/acre | Rated coverage | Coverage (m²) | Wire-free | "
        "Navigation | Max slope | Cutting width | Runtime | Warranty | In stock | Price checked |",
        "|---|---|---|---|---|---|---|---|---|---|---|---|---|---|",
    ]
    for rank, p in enumerate(products, start=1):
        def v(x, fmt="{:,.0f}"):
            return fmt.format(x) if x is not None else "—"
        lines.append(
            f"| {rank} | [{p.name}]({BASE_URL}/models/{p.slug}/) | "
            f"{v(p.price_usd if p.price_visible else None, '${:,.0f}')} | "
            f"{v(p.usd_per_acre, '${:,.0f}')} | {fmt_acres(p.coverage_acres)} | "
            f"{v(p.coverage_m2)} | {wire_label(p)} | {p.nav_type or '—'} | "
            f"{v(p.max_slope_pct, '{:,.0f}%')} | {v(p.cutting_width_in, '{:.1f} in')} | "
            f"{v(p.runtime_min, '{:,.0f} min')} | {v(p.warranty_years, '{:,.0f} yr')} | "
            f"{'yes' if p.in_stock else ('no' if p.in_stock is False else '—')} | "
            f"{p.price_checked_at.strftime('%Y-%m-%d') if p.price_checked_at else '—'} |")
    lines += ["", "## Use-case recommendations", ""]
    for uc in USE_CASES:
        pool_all = [p for p in products if uc["filter"](p)]
        pool = [p for p in pool_all if p.in_stock and p.usd_per_acre]
        lines.append(f"### {uc['name']} ({BASE_URL}/for/{uc['slug']}/)")
        lines.append(f"Criterion: {uc['criterion']} {len(pool_all)} of {len(products)} "
                     "tracked models qualify.")
        for p in sorted(pool, key=lambda x: x.usd_per_acre)[:5]:
            lines.append(f"- {p.name}: {fmt_money(p.price_usd)}, {fmt_money(p.usd_per_acre)} "
                         f"per acre, rated {fmt_acres(p.coverage_acres)} (in stock, price "
                         f"checked {p.price_checked_at.strftime('%Y-%m-%d') if p.price_checked_at else 'unknown'})")
        lines.append("")
    lines += [
        "## Methodology", "",
        "- $/acre = brand-store price / rated coverage in acres (default ranking, lower is better).",
        "- 1 acre = 4,046.8564224 m² for every conversion; coverage_basis records the "
        "unit the manufacturer published.",
        "- Prices: manufacturer brand stores only, shown with source and check date; "
        "stale after 72 hours, hidden after 7 days.",
        "- Rated coverage and slope are manufacturer claims, not measurements. "
        "No hands-on testing, no fake reviews, unknown specs stay blank, rankings are "
        "not affected by affiliate commissions.",
        f"- Full methodology: {BASE_URL}/methodology/", "",
    ]
    return "\n".join(lines)

def write_page(out_dir, path, content):
    rel = path.strip("/")
    dest = os.path.join(out_dir, rel, "index.html") if rel else os.path.join(out_dir, "index.html")
    os.makedirs(os.path.dirname(dest), exist_ok=True)
    with open(dest, "w", encoding="utf-8") as f:
        f.write(content)
    return dest

def main(argv=None):
    ap = argparse.ArgumentParser(description="Build the AcrePerDollar static site.")
    here = os.path.dirname(os.path.abspath(__file__))
    ap.add_argument("--csv", default=os.path.join(here, "data", "products.csv"))
    ap.add_argument("--prices", default=None,
                    help="prices CSV (default: prices.csv next to --csv, "
                         "fixture-prices.csv for fixture builds)")
    ap.add_argument("--out", default=os.path.join(here, "site"))
    ap.add_argument("--now", default=None, help="ISO 8601 build time override (fixture tests)")
    args = ap.parse_args(argv)
    now = parse_time(args.now) if args.now else datetime.now(timezone.utc)
    if now is None:
        print(f"error: cannot parse --now {args.now!r}", file=sys.stderr)
        return 2
    fixture = "fixture" in os.path.basename(args.csv).lower()
    products, warnings = load_products(args.csv, now, args.prices)
    for w in warnings:
        print(f"warning: {w}", file=sys.stderr)
    os.makedirs(args.out, exist_ok=True)
    with open(os.path.join(args.out, "style.css"), "w", encoding="utf-8") as f: f.write(CSS)
    _og=os.path.join(os.path.dirname(os.path.abspath(__file__)),"assets","og.png")
    if os.path.exists(_og):
        with open(_og,"rb") as _f: _b=_f.read()
        with open(os.path.join(args.out,"og.png"),"wb") as _f: _f.write(_b)

    with open(os.path.join(args.out, "app.js"), "w", encoding="utf-8") as f: f.write(JS)
    # Per-region model lists. US output must stay identical apart from
    # the country switcher / hreflang / sitemap (verified by diff).
    us_products = region_products(products, "us")
    uk_products = sort_uk(region_products(products, "uk")) if "uk" in PUBLISHED_REGIONS else []
    us_slugs = {p.slug for p in us_products}
    data_date = latest_checked(us_products) or now
    uk_data_date = latest_checked_region(uk_products, "uk") or now
    # pages: (path, lastmod, region_paths for hreflang alternates)
    pages = [("/", data_date, {"us": "/", "uk": "/uk/"})]
    write_page(args.out, "/", build_home(us_products, fixture, now))
    for uc in USE_CASES:
        path = f"/for/{uc['slug']}/"
        write_page(args.out, path, build_use_case(uc, us_products, fixture, now))
        pages.append((path, data_date, {"us": path}))
    for p in us_products:
        path = f"/models/{p.slug}/"
        write_page(args.out, path, build_model(p, us_products, fixture, now))
        rp = {"us": path}
        if "uk" in p.offers:
            rp["uk"] = f"/uk/models/{p.slug}/"
        pages.append((path, p.price_checked_at or data_date, rp))
    for a, b in resolve_comparisons(us_products):
        path = f"/compare/{compare_slug(a, b)}/"
        write_page(args.out, path, build_compare(a, b, us_products, fixture, now))
        pages.append((path, data_date, {"us": path}))
    write_page(args.out, "/key-figures/", build_key_figures(us_products, fixture, now))
    pages.append(("/key-figures/", data_date, {"us": "/key-figures/"}))
    write_page(args.out, ANSWER_HALF_ACRE_PATH,
               build_answer_half_acre(us_products, fixture, now))
    pages.append((ANSWER_HALF_ACRE_PATH, data_date, {"us": ANSWER_HALF_ACRE_PATH}))
    write_page(args.out, GUIDE_CHEAPEST_PATH,
               build_guide_cheapest(us_products, fixture, now))
    pages.append((GUIDE_CHEAPEST_PATH, data_date, {"us": GUIDE_CHEAPEST_PATH}))
    write_page(args.out, "/methodology/", build_methodology(fixture))
    pages.append(("/methodology/", now,
                  {"us": "/methodology/", "uk": "/uk/methodology/"}))
    write_page(args.out, "/disclosure/", build_disclosure(fixture))
    pages.append(("/disclosure/", now,
                  {"us": "/disclosure/", "uk": "/uk/disclosure/"}))
    # UK section: home, model pages (UK-offer models only), methodology,
    # disclosure. No use-case pages yet (phase 2).
    if uk_products:
        write_page(args.out, "/uk/", build_uk_home(uk_products, fixture, now))
        pages.append(("/uk/", uk_data_date, {"us": "/", "uk": "/uk/"}))
        for p in uk_products:
            path = f"/uk/models/{p.slug}/"
            write_page(args.out, path,
                       build_uk_model(p, uk_products, fixture, now,
                                      has_us_page=p.slug in us_slugs))
            rp = {"uk": path}
            if p.slug in us_slugs:
                rp["us"] = f"/models/{p.slug}/"
            offer = p.offer_for("uk")
            pages.append((path, (offer.price_checked_at if offer else None)
                          or uk_data_date, rp))
        write_page(args.out, "/uk/methodology/", build_uk_methodology(fixture))
        pages.append(("/uk/methodology/", now,
                      {"us": "/methodology/", "uk": "/uk/methodology/"}))
        write_page(args.out, "/uk/disclosure/", build_uk_disclosure(fixture))
        pages.append(("/uk/disclosure/", now,
                      {"us": "/disclosure/", "uk": "/uk/disclosure/"}))

    def sitemap_url(path, d, region_paths):
        alts = "".join(
            f'<xhtml:link rel="alternate" hreflang="{hl}" href="{BASE_URL}{p}"/>'
            for hl, p in alternates_for(region_paths))
        return (f"<url><loc>{BASE_URL}{path}</loc>{alts}"
                f"<lastmod>{d.strftime('%Y-%m-%d')}</lastmod></url>\n")
    urls = "".join(sitemap_url(p, d, rp) for p, d, rp in pages)
    with open(os.path.join(args.out, "sitemap.xml"), "w", encoding="utf-8") as f:
        f.write('<?xml version="1.0" encoding="UTF-8"?>\n'
                '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9" '
                'xmlns:xhtml="http://www.w3.org/1999/xhtml">\n'
                + urls + "</urlset>\n")
    ai_bots = ["GPTBot", "OAI-SearchBot", "ChatGPT-User", "ClaudeBot", "Claude-SearchBot",
               "Claude-User", "PerplexityBot", "Perplexity-User", "Google-Extended",
               "Applebot", "Applebot-Extended", "Meta-ExternalAgent", "Amazonbot",
               "CCBot", "Bytespider", "cohere-ai", "Diffbot"]
    with open(os.path.join(args.out, "robots.txt"), "w", encoding="utf-8") as f:
        if fixture:
            f.write("User-agent: *\nDisallow: /\n")
        else:
            f.write("User-agent: *\nAllow: /\n\n")
            for bot in ai_bots:
                f.write(f"User-agent: {bot}\nAllow: /\n\n")
            f.write(f"Sitemap: {BASE_URL}/sitemap.xml\n")
    with open(os.path.join(args.out, "llms.txt"), "w", encoding="utf-8") as f:
        f.write(build_llms_txt(us_products, fixture, uk_products))
    with open(os.path.join(args.out, "llms-full.txt"), "w", encoding="utf-8") as f:
        f.write(build_llms_full(us_products, fixture))
    os.makedirs(os.path.join(args.out, "data"), exist_ok=True)
    with open(os.path.join(args.out, "data", "products.json"), "w", encoding="utf-8") as f:
        f.write(build_products_json(us_products, fixture, now))
    with open(os.path.join(args.out, "openapi.json"), "w", encoding="utf-8") as f:
        f.write(build_openapi(us_products, fixture))
    if not fixture:
        with open(os.path.join(args.out, f"{INDEXNOW_KEY}.txt"), "w", encoding="utf-8") as f:
            f.write(INDEXNOW_KEY + "\n")
    priced = sum(1 for p in us_products if p.price_visible)
    uk_priced = sum(1 for p in uk_products if p.offer_for("uk").price_visible)
    print(f"built {len(pages)} pages ({len(us_products)} US models, {priced} priced; "
          f"{len(uk_products)} UK models, {uk_priced} priced) into {args.out}"
          + (" [FIXTURE]" if fixture else ""))
    return 0

if __name__ == "__main__":
    sys.exit(main())
