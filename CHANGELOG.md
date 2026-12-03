# Changelog

## 2026-12-03 -- warmth class in duvet titles

- Variants with a warmth option (Warmth rating / Wärmeklasse) get it in the title, with the size if missing:
  DE "…, Wärmeklasse Warm – RIBECO", NL "…, Warmteklasse Warm", EN and FR the value alone.

## 2026-12-03 -- firmness (and missing size) in feed titles

- All four markets: variants with a firmness option (Comfort / Komfort) get the firmness in the title, plus the size
  if the title has none. The value comes from the published translation, or the base text when it is already in the
  market's language; otherwise the title is left alone and the build report lists the SKU.

## 2026-11-09 -- campaign rebuild backstop + GTIN-14 normalisation

- `build-feed.yml`: two dated backstop crons (20-30 Nov, 1-27 Dec 2026, every 2 h at :47) behind a cron-job.org
  2-hourly dispatch; remove after 27 Dec (see BACKLOG.md). Concurrency group unchanged.
- `usable_gtin()`: a valid 14-digit GTIN with a leading zero is written as its EAN-13 (MoST Ivory Mist
  `08720849141598` -> `8720849141598`) in both the GMC and idealo feeds; invalid 14-digit barcodes are still rejected.

## 2026-10-06 -- SalesFever decision made permanent

- SalesFever stays `brand` = "SalesFever" with the title unprefixed, permanently:
  GS1 lookup confirms its 18 GTINs (prefix 4251744) are registered to SalesFever GmbH,
  so the brand matches the GTIN owner; on the storefront it is white-label, so no title
  prefix. `brands.yaml` comment and README updated; no code or feed output change.

## 2026-10-06 -- brand in feed titles + `brand` attribute (GMC and idealo)

- New `brands.yaml` mapping Shopify vendors to feed brands (see README, "Brand
  mapping"). Consumer brands (Coco & Cici, Boomba Bamboo, MoST Blankets,
  VIVARAISE) get `brand` = the brand and the title `"{Brand} {title}"`; suppliers
  are white-label ("Maison de Cocon", title unchanged); unknown vendors default
  to "Maison de Cocon" and are flagged in the build report; empty vendor is
  skipped as before.
- Brand/title overlap merge: a title starting with the brand's trailing word(s)
  drops them ("Boomba Bamboo" + "Bamboo Fitted Sheet" -> "Boomba Bamboo Fitted
  Sheet"). Titles capped at 150 chars (trailing attributes shortened first).
- SalesFever is `passthrough`: brand "SalesFever", title not prefixed.
- Same mapping applied to `idealo_feed.py` through the shared
  `build_feed.apply_brand_mapping()`. idealo shipping/delivery tables stay keyed
  on the raw Shopify vendor.
- Shopify product titles are unchanged; feed only. Item counts unchanged.
- `brand_title_dryrun.py`: before/after diff of the last built feeds.
- Adds `pyyaml` to `requirements.txt`.
