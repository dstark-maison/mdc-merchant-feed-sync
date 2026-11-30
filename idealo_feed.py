#!/usr/bin/env python3
"""
Maison de Cocon -> idealo Business Center CSV feed builder.

Standalone from build_feed.py (the Google Merchant Center pipeline) by
deliberate design: GMC previously triggered a Misrepresentation suspension
that took real work to resolve, so this file must carry zero regression risk
to that pipeline. It imports and reuses build_feed's loaders/validators --
load_products_from_csv, load_products_from_shopify_api, validate_row,
is_known_sample_value, gtin_checksum_valid, shipping_label_for, ProductRow,
MARKETS -- so idealo and GMC can never silently diverge on which offers are
eligible or which vendor gets which shipping treatment, but it never
modifies build_feed.py and never shares an output file, exclusions log, or
report with it.

Two input modes, same as build_feed.py:
  --source csv <path>      Reads a Shopify "Export products" CSV, for
                            offline runs and testing.
  --source shopify-api      Reads live product data via the Shopify Admin
                            GraphQL API (needs SHOPIFY_STORE_DOMAIN /
                            SHOPIFY_CLIENT_ID / SHOPIFY_CLIENT_SECRET).

--market <key>             (--source shopify-api only) Selects locale/link
                            prefix -- see build_feed.MARKETS. Default: de.

Own pipeline (own function in this file, not build_feed.run_pipeline):
mirrors run_pipeline's validate -> reject-samples -> write shape -- each row
is run through is_known_sample_value then validate_row exactly as
build_feed.run_pipeline does, and only accepted rows are written, to
idealo's own CSV format (see IDEALO_COLUMNS).

categoryPath: derived from the Shopify product's "Type" field when it's
present -- a single, unambiguous string per product. Collections were
considered and rejected as a source: a product can belong to several
collections with no defined path/order, so mapping one would mean guessing.
Fetching this needs its own, separate GraphQL query string (IDEALO_LOOKUP_
QUERY below) since build_feed.PRODUCTS_QUERY doesn't request productType and
must not be touched to add it. The Shopify Type is English (e.g. "Duvet
Covers"); idealo requires German category paths, so it is translated via the
explicit CATEGORY_PATHS_DE table. A product with no Type, or a Type not in
that table, gets categoryPath="" -- never guessed, never sent in English --
and is listed in the report so the table can be extended.

url: idealo needs a direct link to the exact variant (so price/availability
on landing match the offer). build_feed's links carry "?variant_sku=<sku>",
which the storefront theme never reads, so Shopify opens the default variant.
This file rewrites each link to Shopify's native "?variant=<numeric variant
id>", using the variant ids from the same idealo-only IDEALO_LOOKUP_QUERY.
A row whose variant id can't be found (always the case for --source csv:
Shopify's product export carries no variant ids) keeps build_feed's link and
is counted in the report.

delivery: German text (idealo requires German delivery-time information).

Output: data/idealo_feed.csv, plus its own exclusions log
(data/idealo_feed_exclusions.csv) and markdown report
(reports/YYYY-MM-DD_idealo.md).
"""
import argparse
import csv
import os
import re
import sys
from datetime import date
from decimal import Decimal
from pathlib import Path
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

import requests
import yaml

import black_week
import build_feed
from build_feed import (
    FREE_SHIPPING_THRESHOLD,
    MARKETS,
    apply_brand_mapping,
    ProductRow,  # noqa: F401  -- re-exported for parity with build_feed's shape; not constructed directly here
    gtin_checksum_valid,  # noqa: F401  -- reused indirectly via validate_row/loaders; kept importable for tests
    is_known_sample_value,
    manual_exclusion_reason,
    shipping_label_for,
    validate_row,
    load_products_from_csv,
    load_products_from_shopify_api,
)

ROOT = Path(__file__).parent
DATA_DIR = ROOT / "data"
REPORTS_DIR = ROOT / "reports"
DATA_DIR.mkdir(exist_ok=True)
REPORTS_DIR.mkdir(exist_ok=True)

# Kill switch for the idealo output. False (since 2026-11-30, owner request) =
# publish an EMPTY feed: header row only, zero offers, so idealo delists
# everything on its next import. main() then skips the Shopify calls entirely.
# Flip to True to resume normal output. Affects ONLY this script -- the GMC
# feeds (build_feed.py) are untouched.
IDEALO_FEED_ENABLED = False

# ---------------------------------------------------------------------------
# idealo CSV Feed Import spec -- General formatting rules: comma-delimited,
# UTF-8, ";" for in-column lists (imageUrls here).
# ---------------------------------------------------------------------------
IDEALO_COLUMNS = [
    "sku", "brand", "title", "url", "eans", "description", "price",
    "categoryPath", "size", "colour", "deliveryCosts_dpd",
    "paymentCosts_paypal", "paymentCosts_credit_card", "delivery", "imageUrls",
]

# Delivery-time text: ONE place, delivery_times.yaml (default + exact vendor
# name -> text, same convention as IDEALO_SHIPPING_RATES_DE below). The default
# matches this shop's GMC shipping policy (1-2 day handling + 3-5 day transit,
# "4-7 Werktage"). Must be German -- idealo shows it verbatim on idealo.de and
# flagged the English "4-7 working days" in Technical Account Management review.
# VIVARAISE is 5-10 working days (3-6 handling + 2-4 transit, as in the
# custom.delivery_time metafield of its products); SalesFever ships from the
# supplier (9-16).
DELIVERY_CONFIG_FILE = ROOT / "delivery_times.yaml"
_GERMAN_DELIVERY_RE = re.compile(r"^\d+-\d+ Werktage$")


def load_delivery_config(path=DELIVERY_CONFIG_FILE):
    """Parses and validates delivery_times.yaml -> (default text, {vendor: text}).
    Every text must look like "5-10 Werktage" (German, idealo shows it verbatim);
    a missing default, a non-German text or an empty vendor name is a hard error
    so a typo can never reach the feed."""
    raw = yaml.safe_load(Path(path).read_text(encoding="utf-8")) or {}
    default = raw.get("default")
    vendors = raw.get("vendors") or {}
    if not isinstance(default, str) or not _GERMAN_DELIVERY_RE.match(default):
        raise ValueError(f"{path}: `default` must be a German delivery text like '4-7 Werktage', got {default!r}")
    if not isinstance(vendors, dict):
        raise ValueError(f"{path}: `vendors` must be a mapping vendor -> text")
    for vendor, text in vendors.items():
        if not isinstance(vendor, str) or not vendor.strip():
            raise ValueError(f"{path}: empty vendor name in `vendors`")
        if not isinstance(text, str) or not _GERMAN_DELIVERY_RE.match(text):
            raise ValueError(f"{path}: vendor {vendor!r} must have a German delivery text like '5-10 Werktage', got {text!r}")
    return default, dict(vendors)


DELIVERY_TEXT, VENDOR_DELIVERY_TEXT = load_delivery_config()

# Shopify product Type (English, as set in Shopify) -> German idealo
# categoryPath, levels separated by " > ". Explicit table, no machine
# translation: a Type missing here yields a blank categoryPath and shows up
# in the report's "Unmapped product types" section, so a new Type (e.g. from
# a new supplier) is added here deliberately rather than guessed.
CATEGORY_PATHS_DE = {
    # Bettwäsche
    "Bedding": "Heimtextilien > Bettwäsche",
    "Bedding Sets": "Heimtextilien > Bettwäsche > Bettwäsche-Sets",
    "Duvet Covers": "Heimtextilien > Bettwäsche > Bettbezüge",
    "Pillowcases": "Heimtextilien > Bettwäsche > Kissenbezüge",
    "Fitted Sheets": "Heimtextilien > Bettwäsche > Spannbettlaken",
    "Flat Sheets": "Heimtextilien > Bettwäsche > Betttücher",
    # Decken & Überwürfe
    "Duvets": "Heimtextilien > Bettdecken",
    # VIVARAISE quilts (Type "Quilts"; French "edredon" = a decorative bed cover, not a sleeping duvet): same idealo category as Bedspreads.
    "Quilts": "Heimtextilien > Tagesdecken",
    "Throws": "Heimtextilien > Wohndecken",
    "Bedspreads": "Heimtextilien > Tagesdecken",
    "Decorative Cushions": "Heimtextilien > Dekokissen",
    "Bed Runners": "Heimtextilien > Bettläufer",
    # Kissen, Topper, Matratzen, Betten
    "Pillows": "Heimtextilien > Kopfkissen",
    "Mattress Toppers": "Schlafzimmer > Matratzen > Topper",
    "Mattress Protectors": "Schlafzimmer > Matratzen > Matratzenschoner",
    "Mattresses": "Schlafzimmer > Matratzen",
    "Beds": "Schlafzimmer > Betten",
    "Luxury Beds": "Schlafzimmer > Betten",
    "Boxspring Beds": "Schlafzimmer > Betten > Boxspringbetten",
    "Upholstered Beds": "Schlafzimmer > Betten > Polsterbetten",
    "Headboards": "Schlafzimmer > Betten > Kopfteile",
    "Bed Benches": "Schlafzimmer > Bettbänke",
    # Nachtwäsche & Schlafzubehör
    "Nightgowns": "Bekleidung > Damenbekleidung > Nachtwäsche > Nachthemden",
    "Pyjamas": "Bekleidung > Damenbekleidung > Nachtwäsche > Schlafanzüge",
    "Sleep Masks": "Drogerie & Gesundheit > Schlafen > Schlafmasken",
}

# deliveryCosts_dpd per offer, keyed by Merchant Center shipping_label.
# build_feed.shipping_label_for(vendor, product_type) is the single source of
# truth for which label a vendor/product gets (THE place to onboard a vendor
# -- see its docstring and VENDOR_SHIPPING_LABELS in build_feed.py); this
# table only translates a label into what idealo.de itself charges for it,
# confirmed 2026-09-27 against live DE checkout for one order per label.
# idealo runs a separate portal (and feed) per country and this feed is only
# ever uploaded to idealo.de, so -- unlike GMC's per-country services --
# there is exactly one rate per label, not one per (label, country).
# A label with no entry here (including DEFAULT_SHIPPING_LABEL, i.e. a
# vendor build_feed.VENDOR_SHIPPING_LABELS doesn't know about) is a config
# gap and must fail the build loudly rather than silently default -- see
# shipping_cost_for_row.
IDEALO_SHIPPING_RATES_DE = {
    "std_9": "9.00",
    "std_990": "9.90",
    "std_10": "10.00",
    # SalesFever ships free since 2026-11-21 (Shopify profiles EUR 0); sf_rose = Rose Velvet 90x200, DE free (idealo.de is DE only)
    "sf_bulky": "0.00",
    "sf_small": "0.00",
    "sf_rose": "0.00",
    "std_15": "15.00",
    "ribeco": "0.00",  # RIBECO ships free within Germany on every tier (idealo.de only)
}

PAYMENT_COST = "0.00"


def _vendor_of(row):
    """The Shopify vendor of a row. Rows that went through
    build_feed.apply_brand_mapping carry it in "vendor" (their "brand" is now
    the mapped brand); raw adapter rows only have brand=vendor."""
    vendor = row.get("vendor") if row.get("vendor") is not None else row.get("brand")
    return (vendor or "").strip()


def shipping_cost_for_row(row, product_type="", now=None):
    """deliveryCosts_dpd for one offer: looks up build_feed.shipping_label_for's
    Merchant Center shipping_label in IDEALO_SHIPPING_RATES_DE. Reusing
    shipping_label_for (rather than a second vendor table here) means idealo
    and GMC can never silently diverge on which vendor gets which shipping
    treatment. A label with no idealo DE rate -- a genuinely new vendor
    (DEFAULT_SHIPPING_LABEL) or a label onboarded to GMC but not here (e.g.
    "std_15") -- is a config gap and fails the build loudly rather than ever
    guessing a rate."""
    vendor = _vendor_of(row)
    label = shipping_label_for(vendor, product_type, row.get("id", ""))
    try:
        rate = IDEALO_SHIPPING_RATES_DE[label]
    except KeyError:
        raise ValueError(
            f"No idealo DE shipping rate configured for shipping_label '{label}' "
            f"(vendor '{vendor}'); add it to IDEALO_SHIPPING_RATES_DE"
        )
    # Free shipping from the cart threshold: an idealo order is one offer, so the offer's EFFECTIVE price (the `price` written to the
    # feed, i.e. after the Black Week discount) decides. RIBECO is untouched (own DE-free rate, own table).
    if vendor != "RIBECO" and rate != "0.00":
        try:
            if Decimal(str(black_week.idealo_price(row, now)).strip()) >= FREE_SHIPPING_THRESHOLD:
                return "0.00"
        except Exception:
            pass  # unusable price: keep the label rate
    return rate


def delivery_text_for_row(row):
    """`delivery` for one offer: the vendor's own text if it is listed in
    VENDOR_DELIVERY_TEXT (exact vendor name), else DELIVERY_TEXT (both loaded
    from delivery_times.yaml)."""
    vendor = _vendor_of(row)
    return VENDOR_DELIVERY_TEXT.get(vendor, DELIVERY_TEXT)


def merge_image_urls(row):
    """idealo's imageUrls column: image_link + additional_image_link,
    semicolon-joined per idealo's in-column-list convention. GMC's own
    additional_image_link column stays comma-joined -- untouched, this only
    reads and re-joins it for idealo's own column."""
    images = []
    image_link = (row.get("image_link") or "").strip()
    if image_link:
        images.append(image_link)
    additional = (row.get("additional_image_link") or "").strip()
    if additional:
        images.extend(u.strip() for u in additional.split(",") if u.strip())
    return ";".join(images)


# ---------------------------------------------------------------------------
# categoryPath source: Shopify's product "Type" field, keyed by handle.
# Deliberately its own, separate lookup -- NOT part of the ProductRow shape
# build_feed's loaders return, so it can never risk changing what those
# loaders hand back to build_feed.py's own callers.
# ---------------------------------------------------------------------------
IDEALO_LOOKUP_QUERY = """
query($cursor: String) {
  products(first: 100, after: $cursor, query: "status:active") {
    pageInfo { hasNextPage endCursor }
    edges {
      node {
        handle
        productType
        variants(first: 100) { edges { node { sku legacyResourceId } } }
      }
    }
  }
}
"""


def load_idealo_lookups_from_shopify_api(shop_domain, client_id, client_secret):
    """Own, idealo-only GraphQL query (separate from build_feed.PRODUCTS_
    QUERY) that pulls handle + productType + each variant's sku and numeric
    id, paginated the same way as build_feed's loader (same page sizes as
    PRODUCTS_QUERY, which is proven against this store).

    Returns (product_types, variant_ids):
      product_types -- {handle: productType}, skipping blank types
      variant_ids   -- {(handle, sku): numeric variant id as str}

    Reuses build_feed._get_access_token so a token already fetched by
    load_products_from_shopify_api() in the same run is not re-fetched."""
    token = build_feed._get_access_token(shop_domain, client_id, client_secret)
    url = f"https://{shop_domain}/admin/api/{build_feed.API_VERSION}/graphql.json"
    product_types = {}
    variant_ids = {}
    cursor = None
    while True:
        resp = requests.post(
            url,
            headers={"Content-Type": "application/json", "X-Shopify-Access-Token": token},
            json={"query": IDEALO_LOOKUP_QUERY, "variables": {"cursor": cursor}},
            timeout=30,
        )
        resp.raise_for_status()
        payload = resp.json()
        if "errors" in payload:
            raise RuntimeError(payload["errors"])
        block = payload["data"]["products"]
        for edge in block["edges"]:
            node = edge["node"]
            handle = node["handle"]
            product_type = (node.get("productType") or "").strip()
            if product_type:
                product_types[handle] = product_type
            for vedge in ((node.get("variants") or {}).get("edges") or []):
                v = vedge.get("node") or {}
                sku = (v.get("sku") or "").strip()
                vid = str(v.get("legacyResourceId") or "").strip()
                if sku and vid:
                    variant_ids[(handle, sku)] = vid
        if not block["pageInfo"]["hasNextPage"]:
            break
        cursor = block["pageInfo"]["endCursor"]
    return product_types, variant_ids


def german_category_path(product_type):
    """English Shopify Type -> German idealo categoryPath, or "" if the Type
    is blank or not in CATEGORY_PATHS_DE (never passed through in English)."""
    return CATEGORY_PATHS_DE.get((product_type or "").strip(), "")


def variant_url(link, variant_id):
    """Rewrites build_feed's product link to Shopify's native variant deep
    link: drops the theme-ignored "variant_sku" param and sets
    "variant=<numeric id>", keeping path (incl. locale prefix/localized
    handle) and any other params. Without a variant id the link is returned
    unchanged."""
    if not link or not variant_id:
        return link
    parts = urlsplit(link)
    params = [(k, v) for k, v in parse_qsl(parts.query, keep_blank_values=True)
              if k not in ("variant_sku", "variant")]
    params.append(("variant", str(variant_id)))
    return urlunsplit((parts.scheme, parts.netloc, parts.path, urlencode(params), parts.fragment))


def load_category_paths_from_csv(path):
    """Shopify's product export CSV carries a product's Type in a "Type"
    column, populated only on that handle's first row and blank on every
    row after -- carried forward per handle the same way
    build_feed.load_products_from_csv carries Title/Vendor, without needing
    to touch that function."""
    mapping = {}
    carry = {}
    with open(path, newline="", encoding="utf-8") as f:
        for raw in csv.DictReader(f):
            handle = (raw.get("Handle") or "").strip()
            if not handle:
                continue
            product_type = (raw.get("Type") or "").strip()
            if product_type:
                carry[handle] = product_type
            if handle in carry:
                mapping[handle] = carry[handle]
    return mapping


# ---------------------------------------------------------------------------
# Pipeline: validate -> reject samples -> write idealo CSV + exclusions +
# report. Mirrors build_feed.run_pipeline's shape but is its own function --
# no shared output path, no shared report.
# ---------------------------------------------------------------------------
def run_idealo_pipeline(rows, product_types, out_basename, run_label, variant_ids=None, now=None):
    """product_types: {handle: English Shopify Type}; translated to German
    via CATEGORY_PATHS_DE at write time. variant_ids: {(handle, sku):
    numeric variant id}; None/{} means no variant deep links are available
    (e.g. --source csv) and build_feed's links are kept as-is."""
    variant_ids = variant_ids or {}
    accepted, excluded, sample_rejected, out_of_stock = [], [], [], []
    unmapped_types = {}      # English Type -> number of accepted offers affected
    no_type_handles = set()  # handles with no Shopify Type at all
    missing_variant_ids = []  # accepted rows whose url couldn't be deep-linked

    unknown_vendors = {}  # vendor -> offer count, flagged in the report
    for raw_row in rows:
        # Sample guard on the RAW row (before brand mapping can rewrite brand).
        sample_reason = is_known_sample_value(raw_row)
        if sample_reason:
            sample_rejected.append((raw_row, sample_reason))
            continue

        # Same brands.yaml mapping as the GMC feed (shared function): brand
        # attribute + "{Brand} {title}" for consumer brands; empty vendor ->
        # no brand -> excluded by validate_row below.
        row, is_unknown = apply_brand_mapping(raw_row)
        if is_unknown:
            label = row["vendor"] or "(empty vendor)"
            unknown_vendors[label] = unknown_vendors.get(label, 0) + 1

        # Stray supplier-sync duplicates (feed_exclusions.yaml), same rules as the GMC feed.
        manual = manual_exclusion_reason(row)
        if manual:
            excluded.append((row, [f"manual exclusion rule (feed_exclusions.yaml): {manual}"]))
            continue

        # idealo's feed has no availability field, so a sold-out offer would
        # be listed as buyable -- skip it (every vendor) until it is back in stock.
        if (row.get("availability") or "").strip() == "out_of_stock":
            out_of_stock.append(row)
            continue

        is_valid, reasons = validate_row(row)
        if not is_valid:
            excluded.append((row, reasons))
            continue

        accepted.append(row)

    feed_path = DATA_DIR / f"{out_basename}.csv"
    with open(feed_path, "w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=IDEALO_COLUMNS)
        writer.writeheader()
        for row in accepted:
            handle = row.get("handle", "")
            product_type = product_types.get(handle, "")
            category_path = german_category_path(product_type)
            if not product_type:
                no_type_handles.add(handle)
            elif not category_path:
                unmapped_types[product_type] = unmapped_types.get(product_type, 0) + 1

            vid = variant_ids.get((handle, row.get("id", "")))
            if not vid:
                missing_variant_ids.append(row)

            writer.writerow({
                "sku": row.get("id", ""),
                "brand": row.get("brand", ""),
                "title": row.get("title", ""),
                "url": variant_url(row.get("link", ""), vid),
                "eans": row.get("gtin", ""),
                "description": row.get("description", ""),
                "price": black_week.idealo_price(row, now),
                "categoryPath": category_path,
                "size": row.get("size", ""),
                "colour": row.get("color", ""),
                "deliveryCosts_dpd": shipping_cost_for_row(row, product_type=product_type, now=now),
                "paymentCosts_paypal": PAYMENT_COST,
                "paymentCosts_credit_card": PAYMENT_COST,
                "delivery": delivery_text_for_row(row),
                "imageUrls": merge_image_urls(row),
            })

    exclusions_path = DATA_DIR / f"{out_basename}_exclusions.csv"
    with open(exclusions_path, "w", newline="", encoding="utf-8") as f:
        writer = csv.writer(f)
        writer.writerow(["id", "title", "reason", "category"])
        for row, reasons in excluded:
            writer.writerow([row.get("id", ""), row.get("title", ""), "; ".join(reasons), "validation"])
        for row, reason in sample_rejected:
            writer.writerow([row.get("id", ""), row.get("title", ""), reason, "sample_data"])
        for row in out_of_stock:
            writer.writerow([row.get("id", ""), row.get("title", ""), "availability out_of_stock", "out_of_stock"])

    report_lines = [
        f"# idealo feed build report -- {run_label}",
        "",
        f"- Rows read: {len(rows)}",
        f"- Accepted into feed: {len(accepted)}",
        f"- Excluded (validation failures): {len(excluded)}",
        f"- Rejected (known Google sample/placeholder data): {len(sample_rejected)}",
        f"- Skipped (out of stock, not offered on idealo): {len(out_of_stock)}",
        f"- Accepted offers without a variant deep link (url falls back to product page): {len(missing_variant_ids)}",
        f"- Accepted offers with blank categoryPath (no Type / unmapped Type): "
        f"{sum(1 for r in accepted if not german_category_path(product_types.get(r.get('handle', ''), '')))}",
        "",
    ]
    if unknown_vendors:
        report_lines.append(f"## Unknown vendors ({len(unknown_vendors)}) -- add to brands.yaml")
        report_lines.append(
            "Not listed in brands.yaml (non-empty ones got the default brand, title unchanged; "
            "an empty vendor gets no brand and the offer is skipped):"
        )
        for vendor, count in sorted(unknown_vendors.items()):
            report_lines.append(f"- `{vendor}`: {count} offer(s)")
        report_lines.append("")
    if unmapped_types:
        report_lines.append(f"## Unmapped product types ({len(unmapped_types)}) -- add to CATEGORY_PATHS_DE")
        report_lines.append("These Shopify Types have no German categoryPath yet, so their offers were sent with a blank categoryPath:")
        for ptype, count in sorted(unmapped_types.items()):
            report_lines.append(f"- `{ptype}`: {count} offer(s)")
        report_lines.append("")
    if no_type_handles:
        report_lines.append(f"## Products with no Shopify Type ({len(no_type_handles)})")
        for handle in sorted(no_type_handles):
            report_lines.append(f"- `{handle}`")
        report_lines.append("")
    if missing_variant_ids and variant_ids:
        # Only itemised when variant ids were loaded at all -- in csv mode
        # every row is missing one by design and the count above says so.
        report_lines.append(f"## Offers without a variant id ({len(missing_variant_ids)})")
        for row in missing_variant_ids:
            report_lines.append(f"- `{row.get('id')}` ({row.get('handle')})")
        report_lines.append("")
    if sample_rejected:
        report_lines.append(f"## Sample-data rejects ({len(sample_rejected)}) -- root-cause guard fired")
        report_lines.append(
            "These rows matched known Google documentation sample/placeholder values "
            "and were hard-rejected regardless of whether they otherwise looked valid:"
        )
        for row, reason in sample_rejected:
            report_lines.append(f"- `{row.get('id')}` {row.get('title')}: {reason}")
        report_lines.append("")
    if out_of_stock:
        report_lines.append(f"## Skipped: out of stock ({len(out_of_stock)})")
        report_lines.append("idealo's feed has no availability field, so these offers are left out until they are back in stock:")
        for row in out_of_stock:
            report_lines.append(f"- `{row.get('id')}` ({row.get('brand') or 'no brand'}) {row.get('title')}")
        report_lines.append("")
    if excluded:
        report_lines.append(f"## Validation exclusions ({len(excluded)})")
        for row, reasons in excluded:
            report_lines.append(f"- `{row.get('id') or '(no id)'}` {row.get('title') or '(no title)'}: {'; '.join(reasons)}")
        report_lines.append("")

    report_path = REPORTS_DIR / f"{date.today().isoformat()}_idealo.md"
    report_path.write_text("\n".join(report_lines), encoding="utf-8")

    return {
        "rows_read": len(rows),
        "accepted": len(accepted),
        "excluded": len(excluded),
        "sample_rejected": len(sample_rejected),
        "out_of_stock": len(out_of_stock),
        "unknown_vendors": unknown_vendors,
        "missing_variant_ids": len(missing_variant_ids),
        "unmapped_types": dict(unmapped_types),
        "feed_path": feed_path,
        "exclusions_path": exclusions_path,
        "report_path": report_path,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--source", choices=["csv", "shopify-api"], required=True)
    parser.add_argument("--csv-path", help="Path to a Shopify product export CSV (required for --source csv)")
    parser.add_argument("--market", choices=sorted(MARKETS), default="de",
                         help="Target market/locale to build for (--source shopify-api only; see build_feed.MARKETS). Default: de")
    parser.add_argument("--out", default="idealo_feed", help="Output basename under data/ (default: idealo_feed)")
    args = parser.parse_args()

    if not IDEALO_FEED_ENABLED:
        # Empty feed: no Shopify/CSV reads, no offers. Same writers as the normal run, so the
        # header-only CSV, the (empty) exclusions log and a report are all produced.
        rows, product_types, variant_ids = [], {}, {}
        run_label = f"DISABLED (IDEALO_FEED_ENABLED=False) -- empty feed on {date.today().isoformat()}"
    elif args.source == "csv":
        if not args.csv_path:
            parser.error("--csv-path is required when --source csv")
        if args.market != "de":
            parser.error("--market is not supported with --source csv (the export CSV carries no locale selection)")
        rows = load_products_from_csv(args.csv_path)
        product_types = load_category_paths_from_csv(args.csv_path)
        variant_ids = {}  # Shopify's product export CSV carries no variant ids
        run_label = f"csv:{args.csv_path} on {date.today().isoformat()}"
    else:
        shop_domain = os.environ.get("SHOPIFY_STORE_DOMAIN")
        client_id = os.environ.get("SHOPIFY_CLIENT_ID")
        client_secret = os.environ.get("SHOPIFY_CLIENT_SECRET")
        if not all([shop_domain, client_id, client_secret]):
            print("ERROR: SHOPIFY_STORE_DOMAIN, SHOPIFY_CLIENT_ID, SHOPIFY_CLIENT_SECRET must all be set for --source shopify-api", file=sys.stderr)
            sys.exit(1)
        rows = load_products_from_shopify_api(shop_domain, client_id, client_secret, market=args.market)
        product_types, variant_ids = load_idealo_lookups_from_shopify_api(shop_domain, client_id, client_secret)
        run_label = f"shopify-api:{shop_domain} market={args.market} on {date.today().isoformat()}"

    stats = run_idealo_pipeline(rows, product_types, args.out, run_label, variant_ids=variant_ids)
    print(
        f"rows_read={stats['rows_read']} accepted={stats['accepted']} "
        f"excluded={stats['excluded']} sample_rejected={stats['sample_rejected']} "
        f"missing_variant_ids={stats['missing_variant_ids']} unmapped_types={stats['unmapped_types']}"
    )
    if stats["unknown_vendors"]:
        print(f"WARNING: unknown vendors (add to brands.yaml): {stats['unknown_vendors']}")
    print(f"Feed written to {stats['feed_path']}")
    print(f"Exclusions logged to {stats['exclusions_path']}")
    print(f"Report written to {stats['report_path']}")


if __name__ == "__main__":
    main()
