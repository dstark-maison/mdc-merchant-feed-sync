"""
Black Week 2026 pricing for the feeds (Google Merchant Center + idealo).

Window: 2026-11-20 16:30 to 2026-11-30 23:59, Europe/Berlin. Date-driven -- no manual switch: every build decides
from the current time.

  * Google Merchant Center feeds (all four markets): `price` stays the regular price; from PUBLISH_FROM (20 Nov 00:00
    Berlin) until the window ends, matching rows also carry `sale_price` + `sale_price_effective_date` (Google applies
    the sale price only inside the window, so the feed must be published BEFORE the window opens -- but not earlier:
    Merchant Center shows a scheduled sale as a sale). Before PUBLISH_FROM and after the window the two columns are
    empty.
  * idealo feed: `price` is the discounted price ONLY while the build time is inside the window (idealo has no
    effective-date attribute), so the feed has to be rebuilt right after 23 Nov 00:00 and 30 Nov 23:59 Berlin time.

Same rules as the Shopify setup (collections "Black Week 10" / "Black Week 5", automatic discounts, theme snippet
custom-black-week-pct.liquid). Keep the three in sync:
  -10 %: vendor VIVARAISE, MoST Blankets, SalesFever
  -5 %:  vendor Coco & Cici, unless the product is "Ocean Blue" or a Kids product (no 30-day price history, owner ruling 2026-11-25)
Boomba Bamboo (and everything else) is never discounted.

Christmas 2026 is a second window in the same module: 2026-12-01 00:00 to 2026-12-25 23:59 Europe/Berlin, 5 % for every
product that is in Black Week 10 OR Black Week 5 (same product selection, one flat percentage; Ocean Blue and Boomba
Bamboo still excluded). A GMC row carries the sale of the first window that is not over yet, so between the two windows
it already announces the Christmas sale. Keep in sync with the "Weihnachten -5%" automatic discount and the theme
(custom-black-week-pct.liquid, active_campaign "christmas").

Ocean Blue is detected on the title (EN) OR the base handle: in the translated market feeds the title is
localized (DE "Ozeanblau"), the base handle is not. Kids products are detected the same way (word "kids" in the
title, or a base handle starting with "kids-"); the theme snippet checks the product tag "Kids" instead.

Rounding matches Shopify (verified 2026-10-26 with draftOrderCalculate on tie prices): the discount amount is
truncated to the cent, discounted = price - floor(price * pct / 100).
"""
import csv
import re
from datetime import datetime
from decimal import Decimal, ROUND_DOWN
from pathlib import Path
from zoneinfo import ZoneInfo

BERLIN = ZoneInfo("Europe/Berlin")
WINDOW_START = datetime(2026, 11, 20, 16, 30, tzinfo=BERLIN)
WINDOW_END = datetime(2026, 11, 30, 23, 59, tzinfo=BERLIN)
CHRISTMAS_START = datetime(2026, 12, 1, 0, 0, tzinfo=BERLIN)
CHRISTMAS_END = datetime(2026, 12, 25, 23, 59, tzinfo=BERLIN)
# GMC sale fields stay empty before this moment. Google applies sale_price only inside its effective date, but Merchant
# Center already shows a scheduled sale as a sale (2026-10-27), so the feed carries it only from the morning of the Black Week start day (start moved 23 Nov -> 20 Nov 16:30 on 2026-11-20).
PUBLISH_FROM = datetime(2026, 11, 20, 0, 0, tzinfo=BERLIN)

PCT_BY_VENDOR = {
    "VIVARAISE": 10,
    "MoST Blankets": 10,
    "SalesFever": 10,
    "Coco & Cici": 5,
}
CHRISTMAS_PCT = 5
# Master switch for the Christmas sale in the feeds. False while the "Weihnachten -5%" automatic discount in Shopify is
# deactivated (2026-11-16): with it on, GMC sale_price / idealo price would advertise a 5 % Christmas price that checkout
# does not charge. Set True only together with re-activating that discount (start 2026-11-30T23:00Z, end 2026-12-25T22:59:59Z).
CHRISTMAS_ENABLED = False


# RIBECO: per-variant prices matched to ribeco.de (not a vendor percentage). data/ribeco_bw_prices.csv lists ONLY the
# variants that are cheaper on ribeco.de: sku;regular;sale. While the window is not over, those rows carry the table's
# REGULAR price as `price` (so the feed stays correct before AND after the Shopify price write: Shopify then holds the sale
# price with compare_at = regular) and `sale_price` = the table's sale price with the Black Week effective date.
RIBECO_PRICES_PATH = Path(__file__).parent / "data" / "ribeco_bw_prices.csv"
_ribeco_cache = {}


def ribeco_prices():
    """{sku: (regular, sale)} as strings, '' rows ignored."""
    key = str(RIBECO_PRICES_PATH)
    if key not in _ribeco_cache:
        table = {}
        if RIBECO_PRICES_PATH.exists():
            with open(RIBECO_PRICES_PATH, encoding="utf-8", newline="") as f:
                for r in csv.DictReader(f, delimiter=";"):
                    sku = (r.get("sku") or "").strip()
                    if sku and r.get("regular") and r.get("sale"):
                        table[sku] = (r["regular"].strip(), r["sale"].strip())
        _ribeco_cache[key] = table
    return _ribeco_cache[key]


def ribeco_entry(row):
    """(regular, sale) for a RIBECO row in the table, else None."""
    if (row.get("vendor") or row.get("brand") or "").strip() != "RIBECO":
        return None
    return ribeco_prices().get(str(row.get("id", "")).strip())


def apply_ribeco_regular_price(row, now=None):
    """Pin the row's regular price to the table value while the Black Week window is not over."""
    entry = ribeco_entry(row)
    if entry and window_not_over(now):
        row["price_amount"] = entry[0]
        row["price"] = f"{entry[0]} EUR"


def _now(now):
    return now if now is not None else datetime.now(BERLIN)


def in_window(now=None):
    """True from 23 Nov 00:00 up to and including 30 Nov 23:59 Berlin time."""
    n = _now(now)
    return WINDOW_START <= n <= WINDOW_END.replace(second=59)


def window_not_over(now=None):
    """True until the window has ended (sale fields are published ahead of the window start)."""
    return _now(now) <= WINDOW_END.replace(second=59)


def _is_kids(title, handle):
    """Kids products (title "Kids ...", handle "kids-...") are not in Black Week 5: no 30-day price history."""
    return bool(re.search(r"kids", (title or "").lower())) or (handle or "").lower().startswith("kids-")


def discount_pct(vendor, title="", handle=""):
    """10, 5 or 0 for a product, by the Black Week rules."""
    pct = PCT_BY_VENDOR.get((vendor or "").strip(), 0)
    if pct == 5:
        if "ocean blue" in (title or "").lower() or "ocean-blue" in (handle or "").lower():
            return 0
        if _is_kids(title, handle):
            return 0
    return pct


def christmas_pct(vendor, title="", handle=""):
    """5 or 0: every product that has a Black Week discount (10 or 5) gets the flat Christmas 5 %."""
    return CHRISTMAS_PCT if discount_pct(vendor, title, handle) else 0


def christmas_in_window(now=None):
    """True from 1 Dec 00:00 up to and including 25 Dec 23:59 Berlin time (always False while CHRISTMAS_ENABLED is off)."""
    if not CHRISTMAS_ENABLED:
        return False
    n = _now(now)
    return CHRISTMAS_START <= n <= CHRISTMAS_END.replace(second=59)


def christmas_window_not_over(now=None):
    if not CHRISTMAS_ENABLED:
        return False
    return _now(now) <= CHRISTMAS_END.replace(second=59)


def discounted_amount(price_amount, pct):
    """'29.95', 10 -> '26.96' (discount truncated to the cent, like Shopify). '' for an unusable price."""
    try:
        price = Decimal(str(price_amount).strip())
    except Exception:
        return ""
    if price <= 0 or not pct:
        return ""
    discount = (price * pct / 100).quantize(Decimal("0.01"), rounding=ROUND_DOWN)
    return str(price - discount)


def row_pct(row):
    return discount_pct(row.get("vendor") or row.get("brand"), row.get("title", ""), row.get("handle", ""))


def row_christmas_pct(row):
    return christmas_pct(row.get("vendor") or row.get("brand"), row.get("title", ""), row.get("handle", ""))


def _iso_berlin(moment):
    """Europe/Berlin wall time with a colon offset, e.g. 2026-11-30T23:59+01:00 (never UTC / "Z")."""
    local = moment.astimezone(BERLIN)
    offset = local.strftime("%z")
    return f"{local.strftime('%Y-%m-%dT%H:%M')}{offset[:3]}:{offset[3:]}"


def _range(start, end):
    return f"{_iso_berlin(start)}/{_iso_berlin(end)}"


def effective_date_range():
    """Google's ISO 8601 interval of the Black Week window, e.g. 2026-11-20T16:30+01:00/2026-11-30T23:59+01:00."""
    return _range(WINDOW_START, WINDOW_END)


def christmas_effective_date_range():
    """Same for the Christmas window: 2026-12-01T00:00+01:00/2026-12-25T23:59+01:00."""
    return _range(CHRISTMAS_START, CHRISTMAS_END)


def gmc_sale_fields(row, now=None):
    """-> (sale_price, sale_price_effective_date); both '' before PUBLISH_FROM, when the row is not discounted, or
    when both windows are over.

    Google takes one sale per row: the first window that is not over yet (Black Week, then Christmas)."""
    if _now(now) < PUBLISH_FROM:
        return "", ""
    entry = ribeco_entry(row)
    if entry and window_not_over(now):
        return f"{entry[1]} EUR", effective_date_range()
    if window_not_over(now):
        pct, effective = row_pct(row), effective_date_range()
    elif christmas_window_not_over(now):
        pct, effective = row_christmas_pct(row), christmas_effective_date_range()
    else:
        return "", ""
    if not pct:
        return "", ""
    amount = discounted_amount(row.get("price_amount", ""), pct)
    if not amount:
        return "", ""
    return f"{amount} EUR", effective


def idealo_price(row, now=None):
    """The idealo `price`: discounted inside either window for matching rows, else the regular price_amount."""
    regular = row.get("price_amount", "")
    entry = ribeco_entry(row)
    if entry and window_not_over(now):
        return entry[1] if in_window(now) else entry[0]
    if in_window(now):
        pct = row_pct(row)
    elif christmas_in_window(now):
        pct = row_christmas_pct(row)
    else:
        pct = 0
    if pct:
        return discounted_amount(regular, pct) or regular
    return regular
