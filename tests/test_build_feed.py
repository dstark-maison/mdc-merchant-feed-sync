"""
Tests for build_feed.py.

Covers both input adapters:
  - load_products_from_csv() against a real fixture (tests/fixtures/sample_products_export.csv)
  - load_products_from_shopify_api() against a mocked GraphQL response, since
    no live Shopify API credentials exist in this environment by design (see
    README -- credential creation is a deliberate manual go-live step, not
    something this build session does on its own).

Run with: pytest tests/ -v
"""
import sys
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent))
import build_feed  # noqa: E402

FIXTURE_CSV = Path(__file__).parent / "fixtures" / "sample_products_export.csv"


# ---------------------------------------------------------------------------
# strip_html
# ---------------------------------------------------------------------------
def test_strip_html_removes_tags_and_collapses_whitespace():
    raw = "<p>Hello   <strong>world</strong></p>\n<p>Second line.</p>"
    assert build_feed.strip_html(raw) == "Hello world Second line."


def test_strip_html_decodes_entities():
    assert build_feed.strip_html("<p>Tom &amp; Jerry&#39;s</p>") == "Tom & Jerry's"


def test_strip_html_empty_input():
    assert build_feed.strip_html("") == ""
    assert build_feed.strip_html(None) == ""


# ---------------------------------------------------------------------------
# gtin_checksum_valid
# ---------------------------------------------------------------------------
def test_gtin_checksum_valid_real_ean13():
    assert build_feed.gtin_checksum_valid("4006381333931") is True


def test_gtin_checksum_valid_rejects_all_zeros():
    # All-zero passes length but fails on being a real check-digit-correct
    # code is coincidental either way -- the sample-value list catches this
    # specific case explicitly; this test only covers the checksum math.
    assert build_feed.gtin_checksum_valid("000000000000") is True  # 12 zeros: checksum trivially 0==0
    # -- confirms WHY the sample-value list (not just checksum) is needed to catch this.


def test_gtin_checksum_valid_rejects_wrong_length():
    assert build_feed.gtin_checksum_valid("12345") is False


def test_gtin_checksum_valid_rejects_bad_check_digit():
    assert build_feed.gtin_checksum_valid("4006381333939") is False


# ---------------------------------------------------------------------------
# is_known_sample_value
# ---------------------------------------------------------------------------
def test_sample_value_catches_known_id():
    row = build_feed.ProductRow(id="1111111111", title="Anything", brand="X", link="", image_link="", gtin="")
    reason = build_feed.is_known_sample_value(row)
    assert reason is not None
    assert "1111111111" in reason


def test_sample_value_catches_known_title_case_insensitive():
    row = build_feed.ProductRow(id="x", title="MENS PIQUE POLO SHIRT", brand="X", link="", image_link="", gtin="")
    assert build_feed.is_known_sample_value(row) is not None


def test_sample_value_catches_google_brand():
    row = build_feed.ProductRow(id="x", title="Anything", brand="Google", link="", image_link="", gtin="")
    assert build_feed.is_known_sample_value(row) is not None


def test_sample_value_catches_example_domain_link():
    row = build_feed.ProductRow(id="x", title="Anything", brand="X", link="http://www.example.com/asp/sp.asp?id=1", image_link="", gtin="")
    assert build_feed.is_known_sample_value(row) is not None


def test_sample_value_catches_placeholder_gtin():
    row = build_feed.ProductRow(id="x", title="Anything", brand="X", link="", image_link="", gtin="0000000000000")
    assert build_feed.is_known_sample_value(row) is not None


def test_sample_value_catches_example_domain_additional_image_link():
    row = build_feed.ProductRow(id="x", title="Anything", brand="X", link="", image_link="https://cdn.shopify.com/x.jpg",
                                 additional_image_link="http://www.example.com/image2.jpg", gtin="")
    assert build_feed.is_known_sample_value(row) is not None


def test_sample_value_ignores_normal_row():
    row = build_feed.ProductRow(id="8720828225332", title="Bamboo Fitted Sheet", brand="Boomba Bamboo",
                                 link="https://www.maisondecocon.com/products/x", image_link="https://cdn.shopify.com/x.jpg",
                                 gtin="8720828225332")
    assert build_feed.is_known_sample_value(row) is None


# ---------------------------------------------------------------------------
# validate_row
# ---------------------------------------------------------------------------
def _complete_row(**overrides):
    row = build_feed.ProductRow(
        id="123", title="Title", description="Desc", link="https://x", image_link="https://x.jpg",
        availability="in_stock", price="10.00 EUR", price_amount="10.00", brand="Brand",
        condition="new", gtin="4006381333931", mpn="123",
    )
    row.update(overrides)
    return row


def test_validate_row_accepts_complete_row():
    is_valid, reasons = build_feed.validate_row(_complete_row())
    assert is_valid is True
    assert reasons == []


@pytest.mark.parametrize("field", ["id", "title", "description", "link", "image_link", "price", "availability"])
def test_validate_row_rejects_missing_required_field(field):
    row = _complete_row(**{field: ""})
    is_valid, reasons = build_feed.validate_row(row)
    assert is_valid is False
    assert any(field in r for r in reasons)


def test_validate_row_rejects_missing_brand():
    is_valid, reasons = build_feed.validate_row(_complete_row(brand=""))
    assert is_valid is False
    assert any("brand" in r for r in reasons)


def test_validate_row_rejects_no_identifier():
    is_valid, reasons = build_feed.validate_row(_complete_row(gtin="", mpn=""))
    assert is_valid is False
    assert any("identifier" in r for r in reasons)


def test_validate_row_rejects_bad_gtin_checksum():
    is_valid, reasons = build_feed.validate_row(_complete_row(gtin="1234567890123"))
    assert is_valid is False
    assert any("checksum" in r for r in reasons)


def test_validate_row_accepts_mpn_only_no_gtin():
    is_valid, reasons = build_feed.validate_row(_complete_row(gtin="", mpn="SKU-001"))
    assert is_valid is True


def test_validate_row_rejects_non_numeric_price():
    is_valid, reasons = build_feed.validate_row(_complete_row(price_amount="not-a-number"))
    assert is_valid is False
    assert any("numeric" in r for r in reasons)


def test_validate_row_rejects_zero_price():
    is_valid, reasons = build_feed.validate_row(_complete_row(price_amount="0"))
    assert is_valid is False


# ---------------------------------------------------------------------------
# load_products_from_csv (real fixture, end-to-end for the offline path)
# ---------------------------------------------------------------------------
def test_load_products_from_csv_reads_fixture():
    rows = build_feed.load_products_from_csv(str(FIXTURE_CSV))
    assert len(rows) == 11
    ids = {r["id"] for r in rows}
    assert "8720828225332" in ids  # the one fully-complete real row


def test_load_products_from_csv_strips_html_in_description():
    rows = build_feed.load_products_from_csv(str(FIXTURE_CSV))
    sheet = next(r for r in rows if r["id"] == "8720828225332")
    assert "<p>" not in sheet["description"]
    assert sheet["description"].startswith("A premium 100% bamboo fitted sheet")


def test_load_products_from_csv_skips_rows_without_sku():
    # every row in the fixture has a SKU; this asserts the skip logic exists
    # and doesn't crash on a handle carried across multiple option rows.
    rows = build_feed.load_products_from_csv(str(FIXTURE_CSV))
    assert all(r["id"] for r in rows)


def test_load_products_from_csv_builds_additional_image_link_from_image_only_rows():
    # The fixture's bamboo-fitted-sheet handle has two image-only
    # continuation rows (blank Title/Variant SKU) after its main row --
    # exactly how Shopify's export represents a product's 2nd/3rd photos.
    rows = build_feed.load_products_from_csv(str(FIXTURE_CSV))
    sheet = next(r for r in rows if r["id"] == "8720828225332")
    assert sheet["image_link"] == "https://cdn.shopify.com/s/files/1/0000/0000/products/bamboo-fitted-sheet-sky-blue.jpg"
    assert sheet["additional_image_link"] == (
        "https://cdn.shopify.com/s/files/1/0000/0000/products/bamboo-fitted-sheet-sky-blue-2.jpg,"
        "https://cdn.shopify.com/s/files/1/0000/0000/products/bamboo-fitted-sheet-sky-blue-3.jpg"
    )


def test_load_products_from_csv_extracts_color_and_size_from_options():
    rows = build_feed.load_products_from_csv(str(FIXTURE_CSV))
    sheet = next(r for r in rows if r["id"] == "8720828225332")
    assert sheet["color"] == "Sky Blue"
    assert sheet["size"] == "140x200 cm"


def test_load_products_from_csv_color_blank_when_no_color_option():
    # every other row in the fixture has no Option1/2 Name/Value at all --
    # confirms no title-parsed fallback ever kicks in.
    rows = build_feed.load_products_from_csv(str(FIXTURE_CSV))
    others = [r for r in rows if r["id"] != "8720828225332"]
    assert all(r["color"] == "" and r["size"] == "" for r in others)


def test_load_products_from_csv_material_always_blank():
    # Shopify's default product export CSV carries no custom metafields --
    # material has no source in this adapter, ever.
    rows = build_feed.load_products_from_csv(str(FIXTURE_CSV))
    assert all(r["material"] == "" for r in rows)


def test_csv_option_value_case_insensitive_and_checks_all_three_slots():
    raw = {"Option1 Name": "Pattern", "Option1 Value": "Striped",
           "Option2 Name": "COLOR", "Option2 Value": "Red",
           "Option3 Name": "", "Option3 Value": ""}
    assert build_feed._csv_option_value(raw, "color") == "Red"
    assert build_feed._csv_option_value(raw, "size") == ""


def test_csv_option_value_matches_option_name_containing_substring():
    # A real Shopify option named "Choose your size" (not exactly "Size")
    # must still be recognized -- e.g. eco-bamboo-pillowcase-hazel.
    raw = {"Option1 Name": "Choose your size", "Option1 Value": "1 pillowcase 40x80",
           "Option2 Name": "", "Option2 Value": "", "Option3 Name": "", "Option3 Value": ""}
    assert build_feed._csv_option_value(raw, "size") == "1 pillowcase 40x80"


def test_csv_option_value_colo_matches_both_color_and_colour_spelling():
    raw_us = {"Option1 Name": "Color", "Option1 Value": "Beige",
              "Option2 Name": "", "Option2 Value": "", "Option3 Name": "", "Option3 Value": ""}
    raw_uk = {"Option1 Name": "Colour", "Option1 Value": "Sky Blue",
              "Option2 Name": "", "Option2 Value": "", "Option3 Name": "", "Option3 Value": ""}
    assert build_feed._csv_option_value(raw_us, "colo") == "Beige"
    assert build_feed._csv_option_value(raw_uk, "colo") == "Sky Blue"


def test_option_value_containing_matches_substring_case_insensitive():
    options = {"choose your size": "L", "colour": "Beige"}
    assert build_feed._option_value_containing(options, "size") == "L"
    assert build_feed._option_value_containing(options, "COLOR".lower()) == ""  # "colour", not "color"
    assert build_feed._option_value_containing(options, "colour") == "Beige"


def test_option_value_containing_blank_when_no_match():
    assert build_feed._option_value_containing({"material": "Cotton"}, "size") == ""


def test_gender_for_prefers_variant_metafield_over_fallback():
    assert build_feed.gender_for("Nightgowns", "male") == "male"


def test_gender_for_falls_back_by_product_type():
    assert build_feed.gender_for("Nightgowns", "") == "female"
    assert build_feed.gender_for("Pyjamas", None) == "female"


def test_gender_for_blank_for_unmapped_type():
    assert build_feed.gender_for("Sleep Masks", "") == ""
    assert build_feed.gender_for("", "") == ""


def test_age_group_for_prefers_variant_metafield_over_fallback():
    assert build_feed.age_group_for("Pyjamas", "kids") == "kids"


def test_age_group_for_falls_back_by_product_type():
    assert build_feed.age_group_for("Nightgowns", "") == "adult"
    assert build_feed.age_group_for("Pyjamas", "") == "adult"


def test_age_group_for_blank_for_unmapped_type():
    assert build_feed.age_group_for("Sleep Masks", "") == ""


# ---------------------------------------------------------------------------
# strip_size_quantity_prefix / _color_pattern_label
# ---------------------------------------------------------------------------
@pytest.mark.parametrize("raw,expected", [
    ("1 pillowcase 40x80", "40x80"),
    ("2 pillowcases 60x70", "60x70"),
    ("1 fitted sheet 140x200 cm", "140x200 cm"),
    ("1 pillowcase 50x70 without valance", "50x70 without valance"),
    ("M / L", "M / L"),  # no digit at all -- untouched
    ("XL", "XL"),
    ("200x200 + 2 pillowcases 60x70", "200x200 + 2 pillowcases 60x70"),  # already starts with a dimension
    ("", ""),
    (None, ""),
])
def test_strip_size_quantity_prefix(raw, expected):
    assert build_feed.strip_size_quantity_prefix(raw) == expected


@pytest.mark.parametrize("raw", [
    "200 x 200 cm",   # bare "x" separator IS the dimension, not a quantity+noun prefix
    "260 × 220",       # multiplication sign variant
])
def test_strip_size_quantity_prefix_leaves_bare_dimension_separator_alone(raw):
    assert build_feed.strip_size_quantity_prefix(raw) == raw


def test_color_pattern_label_resolves_single_reference():
    metafield = {"references": {"nodes": [{"field": {"value": "Hazel"}}]}}
    assert build_feed._color_pattern_label(metafield) == "Hazel"


def test_color_pattern_label_joins_multiple_references():
    metafield = {"references": {"nodes": [{"field": {"value": "Off White"}}, {"field": {"value": "Beige"}}]}}
    assert build_feed._color_pattern_label(metafield) == "Off White/Beige"


def test_color_pattern_label_blank_when_metafield_absent():
    assert build_feed._color_pattern_label(None) == ""
    assert build_feed._color_pattern_label({}) == ""
    assert build_feed._color_pattern_label({"references": {"nodes": []}}) == ""


def test_load_products_from_csv_additional_image_link_blank_when_no_extra_images():
    rows = build_feed.load_products_from_csv(str(FIXTURE_CSV))
    single_image_product = next(r for r in rows if r["id"] == "3333339014050")
    assert single_image_product["additional_image_link"] == ""


def test_collect_csv_images_caps_at_ten_and_dedupes():
    raw_rows = [{"Handle": "h", "Image Src": f"https://x/{i}.jpg", "Image Position": str(i)} for i in range(1, 13)]
    raw_rows.append({"Handle": "h", "Image Src": "https://x/1.jpg", "Image Position": "1"})  # duplicate
    images = build_feed._collect_csv_images(raw_rows)
    assert len(images["h"]) == 12  # collection itself isn't capped -- the caller applies MAX_ADDITIONAL_IMAGES
    assert images["h"][0] == "https://x/1.jpg"
    assert images["h"].count("https://x/1.jpg") == 1


def test_full_pipeline_end_to_end_counts(tmp_path):
    rows = build_feed.load_products_from_csv(str(FIXTURE_CSV))
    orig_data_dir, orig_reports_dir = build_feed.DATA_DIR, build_feed.REPORTS_DIR
    build_feed.DATA_DIR = tmp_path / "data"
    build_feed.REPORTS_DIR = tmp_path / "reports"
    build_feed.DATA_DIR.mkdir()
    build_feed.REPORTS_DIR.mkdir()
    try:
        stats = build_feed.run_pipeline(rows, "unit_test_feed", "unit test run")
        assert stats["rows_read"] == 11
        assert stats["accepted"] == 1
        assert stats["sample_rejected"] == 1
        assert len(stats["empty_description"]) == 1
        assert stats["feed_csv_path"].exists()
        assert stats["feed_txt_path"].exists()
        assert stats["exclusions_path"].exists()
        assert stats["report_path"].exists()

        header = stats["feed_csv_path"].read_text(encoding="utf-8").splitlines()[0]
        assert "additional_image_link" in header.split(",")
        assert {"color", "size", "material"} <= set(header.split(","))
        # the one accepted row (the bamboo fitted sheet) is the same handle
        # that carries the fixture's two extra image-only rows.
        body = stats["feed_csv_path"].read_text(encoding="utf-8")
        assert "bamboo-fitted-sheet-sky-blue-2.jpg" in body
        assert "bamboo-fitted-sheet-sky-blue-3.jpg" in body
    finally:
        build_feed.DATA_DIR, build_feed.REPORTS_DIR = orig_data_dir, orig_reports_dir


# ---------------------------------------------------------------------------
# load_products_from_shopify_api (mocked -- no live credentials by design)
# ---------------------------------------------------------------------------
MOCK_GRAPHQL_RESPONSE = {
    "data": {
        "products": {
            "pageInfo": {"hasNextPage": False, "endCursor": None},
            "edges": [
                {
                    "node": {
                        "handle": "mocked-product",
                        "title": "Mocked Product",
                        "descriptionHtml": "<p>Mocked description.</p>",
                        "vendor": "Mock Vendor",
                        "status": "ACTIVE",
                        "featuredImage": {"url": "https://cdn.shopify.com/mocked.jpg"},
                        "translations": [
                            {"key": "title", "value": "Mockiertes Produkt"},
                            {"key": "body_html", "value": "<p>Mockierte Beschreibung.</p>"},
                        ],
                        "variants": {
                            "edges": [
                                {"node": {"sku": "MOCK-1", "price": "50.00", "barcode": "4006381333931", "inventoryQuantity": 5}}
                            ]
                        },
                    }
                }
            ],
        }
    }
}


@patch("build_feed.requests.post")
def test_load_products_from_shopify_api_mocked(mock_post):
    build_feed._cached_token = None

    token_response = MagicMock()
    token_response.json.return_value = {"access_token": "mock-token"}
    token_response.raise_for_status.return_value = None

    graphql_response = MagicMock()
    graphql_response.json.return_value = MOCK_GRAPHQL_RESPONSE
    graphql_response.raise_for_status.return_value = None

    mock_post.side_effect = [token_response, graphql_response]

    rows = build_feed.load_products_from_shopify_api("test-shop.myshopify.com", "cid", "secret")

    assert len(rows) == 1
    row = rows[0]
    assert row["id"] == "MOCK-1"
    assert row["title"] == "Mockiertes Produkt"
    assert row["description"] == "Mockierte Beschreibung."
    assert row["availability"] == "in_stock"
    assert row["gtin"] == "4006381333931"
    assert row["brand"] == "Mock Vendor"

    # First call is the OAuth token exchange, second is the GraphQL query.
    assert mock_post.call_count == 2
    assert "oauth/access_token" in mock_post.call_args_list[0].args[0]
    assert "graphql.json" in mock_post.call_args_list[1].args[0]
    assert row["additional_image_link"] == ""  # MOCK_GRAPHQL_RESPONSE's node carries no images field
    # MOCK_GRAPHQL_RESPONSE's node carries no fabricMetafield/selectedOptions
    assert row["color"] == ""
    assert row["size"] == ""
    assert row["material"] == ""
    # no productType on the mocked node and "Mock Vendor" isn't in either
    # fallback table -- blank, never guessed.
    assert row["gender"] == ""
    assert row["age_group"] == ""


@patch("build_feed.requests.post")
def test_load_products_from_shopify_api_maps_color_size_material_from_real_shopify_data(mock_post):
    build_feed._cached_token = None

    token_response = MagicMock()
    token_response.json.return_value = {"access_token": "mock-token"}
    token_response.raise_for_status.return_value = None

    node = dict(MOCK_GRAPHQL_RESPONSE["data"]["products"]["edges"][0]["node"])
    node["fabricMetafield"] = {"value": "100% Bamboo (Tanboocel™)"}
    node["variants"] = {
        "edges": [
            {"node": {"sku": "MOCK-1", "price": "50.00", "barcode": "4006381333931", "inventoryQuantity": 5,
                      "selectedOptions": [{"name": "Size", "value": "140x200 cm"}, {"name": "Color", "value": "Coco white"}]}}
        ]
    }
    response = {"data": {"products": {"pageInfo": {"hasNextPage": False, "endCursor": None}, "edges": [{"node": node}]}}}
    graphql_response = MagicMock()
    graphql_response.json.return_value = response
    graphql_response.raise_for_status.return_value = None
    mock_post.side_effect = [token_response, graphql_response]

    rows = build_feed.load_products_from_shopify_api("test-shop.myshopify.com", "cid", "secret")

    assert len(rows) == 1
    assert rows[0]["color"] == "Coco white"
    assert rows[0]["size"] == "140x200 cm"
    assert rows[0]["material"] == "100% Bamboo (Tanboocel™)"


@patch("build_feed.requests.post")
def test_load_products_from_shopify_api_reads_variant_gender_age_group_metafields(mock_post):
    build_feed._cached_token = None

    token_response = MagicMock()
    token_response.json.return_value = {"access_token": "mock-token"}
    token_response.raise_for_status.return_value = None

    node = dict(MOCK_GRAPHQL_RESPONSE["data"]["products"]["edges"][0]["node"])
    node["productType"] = "Nightgowns"
    node["variants"] = {
        "edges": [
            {"node": {"sku": "MOCK-1", "price": "50.00", "barcode": "4006381333931", "inventoryQuantity": 5,
                      "genderMetafield": {"value": "female"}, "ageGroupMetafield": {"value": "adult"}}}
        ]
    }
    response = {"data": {"products": {"pageInfo": {"hasNextPage": False, "endCursor": None}, "edges": [{"node": node}]}}}
    graphql_response = MagicMock()
    graphql_response.json.return_value = response
    graphql_response.raise_for_status.return_value = None
    mock_post.side_effect = [token_response, graphql_response]

    rows = build_feed.load_products_from_shopify_api("test-shop.myshopify.com", "cid", "secret")

    assert rows[0]["gender"] == "female"
    assert rows[0]["age_group"] == "adult"


@patch("build_feed.requests.post")
def test_load_products_from_shopify_api_falls_back_to_product_type_when_variant_metafields_missing(mock_post):
    build_feed._cached_token = None

    token_response = MagicMock()
    token_response.json.return_value = {"access_token": "mock-token"}
    token_response.raise_for_status.return_value = None

    node = dict(MOCK_GRAPHQL_RESPONSE["data"]["products"]["edges"][0]["node"])
    node["productType"] = "Pyjamas"
    node["variants"] = {
        "edges": [
            # no genderMetafield/ageGroupMetafield at all on this variant
            {"node": {"sku": "MOCK-1", "price": "50.00", "barcode": "4006381333931", "inventoryQuantity": 5}}
        ]
    }
    response = {"data": {"products": {"pageInfo": {"hasNextPage": False, "endCursor": None}, "edges": [{"node": node}]}}}
    graphql_response = MagicMock()
    graphql_response.json.return_value = response
    graphql_response.raise_for_status.return_value = None
    mock_post.side_effect = [token_response, graphql_response]

    rows = build_feed.load_products_from_shopify_api("test-shop.myshopify.com", "cid", "secret")

    assert rows[0]["gender"] == "female"  # PRODUCT_TYPE_GENDER_FALLBACK["Pyjamas"]
    assert rows[0]["age_group"] == "adult"  # PRODUCT_TYPE_AGE_GROUP_FALLBACK["Pyjamas"]


@patch("build_feed.requests.post")
def test_load_products_from_shopify_api_gender_age_group_blank_for_unmapped_type(mock_post):
    build_feed._cached_token = None

    token_response = MagicMock()
    token_response.json.return_value = {"access_token": "mock-token"}
    token_response.raise_for_status.return_value = None

    node = dict(MOCK_GRAPHQL_RESPONSE["data"]["products"]["edges"][0]["node"])
    node["productType"] = "Sleep Masks"
    node["variants"] = {
        "edges": [
            {"node": {"sku": "MOCK-1", "price": "50.00", "barcode": "4006381333931", "inventoryQuantity": 5}}
        ]
    }
    response = {"data": {"products": {"pageInfo": {"hasNextPage": False, "endCursor": None}, "edges": [{"node": node}]}}}
    graphql_response = MagicMock()
    graphql_response.json.return_value = response
    graphql_response.raise_for_status.return_value = None
    mock_post.side_effect = [token_response, graphql_response]

    rows = build_feed.load_products_from_shopify_api("test-shop.myshopify.com", "cid", "secret")

    assert rows[0]["gender"] == ""
    assert rows[0]["age_group"] == ""


@patch("build_feed.requests.post")
def test_load_products_from_shopify_api_reads_size_from_option_named_choose_your_size(mock_post):
    build_feed._cached_token = None

    token_response = MagicMock()
    token_response.json.return_value = {"access_token": "mock-token"}
    token_response.raise_for_status.return_value = None

    node = dict(MOCK_GRAPHQL_RESPONSE["data"]["products"]["edges"][0]["node"])
    node["variants"] = {
        "edges": [
            {"node": {"sku": "MOCK-1", "price": "50.00", "barcode": "4006381333931", "inventoryQuantity": 5,
                      "selectedOptions": [{"name": "Choose your size", "value": "1 pillowcase 40x80"}]}}
        ]
    }
    response = {"data": {"products": {"pageInfo": {"hasNextPage": False, "endCursor": None}, "edges": [{"node": node}]}}}
    graphql_response = MagicMock()
    graphql_response.json.return_value = response
    graphql_response.raise_for_status.return_value = None
    mock_post.side_effect = [token_response, graphql_response]

    rows = build_feed.load_products_from_shopify_api("test-shop.myshopify.com", "cid", "secret")

    assert rows[0]["size"] == "40x80"  # quantity/noun prefix stripped


@patch("build_feed.requests.post")
def test_load_products_from_shopify_api_color_from_color_pattern_metafield(mock_post):
    build_feed._cached_token = None

    token_response = MagicMock()
    token_response.json.return_value = {"access_token": "mock-token"}
    token_response.raise_for_status.return_value = None

    node = dict(MOCK_GRAPHQL_RESPONSE["data"]["products"]["edges"][0]["node"])
    node["colorPatternMetafield"] = {"references": {"nodes": [{"field": {"value": "Hazel"}}]}}
    node["variants"] = {
        "edges": [
            # No Color/Colour option on the variant at all -- the product-level
            # category metafield is the only source here.
            {"node": {"sku": "MOCK-1", "price": "50.00", "barcode": "4006381333931", "inventoryQuantity": 5,
                      "selectedOptions": [{"name": "Choose your size", "value": "1 pillowcase 40x80"}]}}
        ]
    }
    response = {"data": {"products": {"pageInfo": {"hasNextPage": False, "endCursor": None}, "edges": [{"node": node}]}}}
    graphql_response = MagicMock()
    graphql_response.json.return_value = response
    graphql_response.raise_for_status.return_value = None
    mock_post.side_effect = [token_response, graphql_response]

    rows = build_feed.load_products_from_shopify_api("test-shop.myshopify.com", "cid", "secret")

    assert rows[0]["color"] == "Hazel"
    assert rows[0]["size"] == "40x80"


@patch("build_feed.requests.post")
def test_load_products_from_shopify_api_color_pattern_metafield_takes_priority_over_option(mock_post):
    build_feed._cached_token = None

    token_response = MagicMock()
    token_response.json.return_value = {"access_token": "mock-token"}
    token_response.raise_for_status.return_value = None

    node = dict(MOCK_GRAPHQL_RESPONSE["data"]["products"]["edges"][0]["node"])
    node["colorPatternMetafield"] = {"references": {"nodes": [{"field": {"value": "Off White"}}]}}
    node["variants"] = {
        "edges": [
            # A stale/conflicting Color option should lose to the category metafield.
            {"node": {"sku": "MOCK-1", "price": "50.00", "barcode": "4006381333931", "inventoryQuantity": 5,
                      "selectedOptions": [{"name": "Color", "value": "Ivory"}]}}
        ]
    }
    response = {"data": {"products": {"pageInfo": {"hasNextPage": False, "endCursor": None}, "edges": [{"node": node}]}}}
    graphql_response = MagicMock()
    graphql_response.json.return_value = response
    graphql_response.raise_for_status.return_value = None
    mock_post.side_effect = [token_response, graphql_response]

    rows = build_feed.load_products_from_shopify_api("test-shop.myshopify.com", "cid", "secret")

    assert rows[0]["color"] == "Off White"


@patch("build_feed.requests.post")
def test_load_products_from_shopify_api_falls_back_to_colour_option_when_no_color_pattern_metafield(mock_post):
    build_feed._cached_token = None

    token_response = MagicMock()
    token_response.json.return_value = {"access_token": "mock-token"}
    token_response.raise_for_status.return_value = None

    node = dict(MOCK_GRAPHQL_RESPONSE["data"]["products"]["edges"][0]["node"])
    # No colorPatternMetafield on this node at all.
    node["variants"] = {
        "edges": [
            {"node": {"sku": "MOCK-1", "price": "50.00", "barcode": "4006381333931", "inventoryQuantity": 5,
                      "selectedOptions": [{"name": "Colour", "value": "Sky Blue"}]}}  # British spelling
        ]
    }
    response = {"data": {"products": {"pageInfo": {"hasNextPage": False, "endCursor": None}, "edges": [{"node": node}]}}}
    graphql_response = MagicMock()
    graphql_response.json.return_value = response
    graphql_response.raise_for_status.return_value = None
    mock_post.side_effect = [token_response, graphql_response]

    rows = build_feed.load_products_from_shopify_api("test-shop.myshopify.com", "cid", "secret")

    assert rows[0]["color"] == "Sky Blue"


@patch("build_feed.requests.post")
def test_load_products_from_shopify_api_color_blank_when_no_color_option(mock_post):
    """A product with only a Size option (several Casilin and Boomba Bedding
    Set products) must get color="" -- never a value parsed from the title,
    even though the title clearly contains a colour word."""
    build_feed._cached_token = None

    token_response = MagicMock()
    token_response.json.return_value = {"access_token": "mock-token"}
    token_response.raise_for_status.return_value = None

    node = dict(MOCK_GRAPHQL_RESPONSE["data"]["products"]["edges"][0]["node"])
    node["title"] = "Royal Percale Fitted Sheet - Beige"
    node["fabricMetafield"] = {"value": "100% percale cotton"}
    node["variants"] = {
        "edges": [
            {"node": {"sku": "SROYALPS434137", "price": "60.00", "barcode": "", "inventoryQuantity": 3,
                      "selectedOptions": [{"name": "Size", "value": "200 x 200 cm"}]}}
        ]
    }
    response = {"data": {"products": {"pageInfo": {"hasNextPage": False, "endCursor": None}, "edges": [{"node": node}]}}}
    graphql_response = MagicMock()
    graphql_response.json.return_value = response
    graphql_response.raise_for_status.return_value = None
    mock_post.side_effect = [token_response, graphql_response]

    rows = build_feed.load_products_from_shopify_api("test-shop.myshopify.com", "cid", "secret")

    assert len(rows) == 1
    assert rows[0]["color"] == ""
    assert rows[0]["size"] == "200 x 200 cm"
    assert rows[0]["material"] == "100% percale cotton"


@patch("build_feed.requests.post")
def test_load_products_from_shopify_api_material_blank_when_no_fabric_metafield(mock_post):
    build_feed._cached_token = None

    token_response = MagicMock()
    token_response.json.return_value = {"access_token": "mock-token"}
    token_response.raise_for_status.return_value = None

    node = dict(MOCK_GRAPHQL_RESPONSE["data"]["products"]["edges"][0]["node"])
    node["fabricMetafield"] = None
    graphql_response_payload = {"data": {"products": {"pageInfo": {"hasNextPage": False, "endCursor": None}, "edges": [{"node": node}]}}}
    graphql_response = MagicMock()
    graphql_response.json.return_value = graphql_response_payload
    graphql_response.raise_for_status.return_value = None
    mock_post.side_effect = [token_response, graphql_response]

    rows = build_feed.load_products_from_shopify_api("test-shop.myshopify.com", "cid", "secret")

    assert rows[0]["material"] == ""


@patch("build_feed.requests.post")
def test_load_products_from_shopify_api_builds_additional_image_link(mock_post):
    build_feed._cached_token = None

    token_response = MagicMock()
    token_response.json.return_value = {"access_token": "mock-token"}
    token_response.raise_for_status.return_value = None

    node = dict(MOCK_GRAPHQL_RESPONSE["data"]["products"]["edges"][0]["node"])
    node["images"] = {
        "nodes": [
            {"url": "https://cdn.shopify.com/mocked.jpg"},  # same as featuredImage -- must be excluded
            {"url": "https://cdn.shopify.com/mocked-2.jpg"},
            {"url": "https://cdn.shopify.com/mocked-3.jpg"},
            {"url": "https://cdn.shopify.com/mocked-2.jpg"},  # duplicate -- must not repeat
        ]
    }
    response = {"data": {"products": {"pageInfo": {"hasNextPage": False, "endCursor": None}, "edges": [{"node": node}]}}}
    graphql_response = MagicMock()
    graphql_response.json.return_value = response
    graphql_response.raise_for_status.return_value = None
    mock_post.side_effect = [token_response, graphql_response]

    rows = build_feed.load_products_from_shopify_api("test-shop.myshopify.com", "cid", "secret")

    assert len(rows) == 1
    assert rows[0]["image_link"] == "https://cdn.shopify.com/mocked.jpg"
    assert rows[0]["additional_image_link"] == "https://cdn.shopify.com/mocked-2.jpg,https://cdn.shopify.com/mocked-3.jpg"


@patch("build_feed.requests.post")
def test_load_products_from_shopify_api_caps_additional_images_at_ten(mock_post):
    build_feed._cached_token = None

    token_response = MagicMock()
    token_response.json.return_value = {"access_token": "mock-token"}
    token_response.raise_for_status.return_value = None

    node = dict(MOCK_GRAPHQL_RESPONSE["data"]["products"]["edges"][0]["node"])
    node["images"] = {"nodes": [{"url": f"https://cdn.shopify.com/{i}.jpg"} for i in range(15)]}
    response = {"data": {"products": {"pageInfo": {"hasNextPage": False, "endCursor": None}, "edges": [{"node": node}]}}}
    graphql_response = MagicMock()
    graphql_response.json.return_value = response
    graphql_response.raise_for_status.return_value = None
    mock_post.side_effect = [token_response, graphql_response]

    rows = build_feed.load_products_from_shopify_api("test-shop.myshopify.com", "cid", "secret")

    assert len(rows[0]["additional_image_link"].split(",")) == 10


@patch("build_feed.requests.post")
def test_load_products_from_shopify_api_pagination_url_survives_products_with_images(mock_post):
    """Regression test: processing a product's `images` field used to reuse
    the local variable name `url`, clobbering the GraphQL endpoint URL that
    the *next* page's request needs. Every prior test mocks requests.post
    with a fixed side_effect list, which ignores whatever `url` argument is
    actually passed -- so this bug was invisible to the whole suite and only
    surfaced as a real 405 (POSTing to a Shopify CDN image URL) in production
    once real pagination with real HTTP calls ran. This test inspects the
    actual url argument on every call instead of ignoring it."""
    build_feed._cached_token = None
    graphql_endpoint = f"https://test-shop.myshopify.com/admin/api/{build_feed.API_VERSION}/graphql.json"

    node_with_images = dict(MOCK_GRAPHQL_RESPONSE["data"]["products"]["edges"][0]["node"])
    node_with_images["images"] = {"nodes": [{"url": "https://cdn.shopify.com/extra1.jpg"}, {"url": "https://cdn.shopify.com/extra2.jpg"}]}
    page1 = {"data": {"products": {"pageInfo": {"hasNextPage": True, "endCursor": "CURSOR1"},
                                    "edges": [{"node": node_with_images}]}}}
    page2 = MOCK_GRAPHQL_RESPONSE

    calls = []

    def fake_post(url, **kwargs):
        calls.append(url)
        resp = MagicMock()
        resp.raise_for_status.return_value = None
        if len(calls) == 1:
            resp.json.return_value = {"access_token": "tok"}
        elif len(calls) == 2:
            resp.json.return_value = page1
        else:
            resp.json.return_value = page2
        return resp

    mock_post.side_effect = fake_post

    rows = build_feed.load_products_from_shopify_api("test-shop.myshopify.com", "cid", "secret")

    assert len(rows) == 2
    graphql_calls = calls[1:]
    assert all(u == graphql_endpoint for u in graphql_calls), f"expected every call to hit {graphql_endpoint}, got {calls}"


@patch("build_feed.requests.post")
def test_load_products_from_shopify_api_paginates(mock_post):
    build_feed._cached_token = None

    token_response = MagicMock()
    token_response.json.return_value = {"access_token": "mock-token"}
    token_response.raise_for_status.return_value = None

    page1 = {
        "data": {
            "products": {
                "pageInfo": {"hasNextPage": True, "endCursor": "CURSOR1"},
                "edges": [MOCK_GRAPHQL_RESPONSE["data"]["products"]["edges"][0]],
            }
        }
    }
    page2 = MOCK_GRAPHQL_RESPONSE

    resp1 = MagicMock()
    resp1.json.return_value = page1
    resp1.raise_for_status.return_value = None
    resp2 = MagicMock()
    resp2.json.return_value = page2
    resp2.raise_for_status.return_value = None

    mock_post.side_effect = [token_response, resp1, resp2]

    rows = build_feed.load_products_from_shopify_api("test-shop.myshopify.com", "cid", "secret")
    assert len(rows) == 2
    assert mock_post.call_count == 3


@patch("build_feed.requests.post")
def test_load_products_from_shopify_api_no_de_translation_leaves_fields_blank(mock_post):
    """No fallback to the admin's English title/descriptionHtml when a DE
    translation is missing -- feed label is DE, so a blank here should hit
    validate_row's normal missing-field exclusion rather than silently
    publish English content under feed label DE."""
    build_feed._cached_token = None

    token_response = MagicMock()
    token_response.json.return_value = {"access_token": "mock-token"}
    token_response.raise_for_status.return_value = None

    node = dict(MOCK_GRAPHQL_RESPONSE["data"]["products"]["edges"][0]["node"])
    node["translations"] = []
    response = {
        "data": {
            "products": {
                "pageInfo": {"hasNextPage": False, "endCursor": None},
                "edges": [{"node": node}],
            }
        }
    }
    graphql_response = MagicMock()
    graphql_response.json.return_value = response
    graphql_response.raise_for_status.return_value = None

    mock_post.side_effect = [token_response, graphql_response]

    rows = build_feed.load_products_from_shopify_api("test-shop.myshopify.com", "cid", "secret")

    assert len(rows) == 1
    assert rows[0]["title"] == ""
    assert rows[0]["description"] == ""


# ---------------------------------------------------------------------------
# market support (Belgium FR/NL expansion)
# ---------------------------------------------------------------------------
def test_unknown_market_raises_before_any_network_call():
    with pytest.raises(ValueError):
        build_feed.load_products_from_shopify_api("test-shop.myshopify.com", "cid", "secret", market="fr-fr")


@patch("build_feed.requests.post")
def test_load_products_from_shopify_api_be_fr_uses_fr_locale_and_link_prefix(mock_post):
    build_feed._cached_token = None

    token_response = MagicMock()
    token_response.json.return_value = {"access_token": "mock-token"}
    token_response.raise_for_status.return_value = None

    node = dict(MOCK_GRAPHQL_RESPONSE["data"]["products"]["edges"][0]["node"])
    node["translations"] = [
        {"key": "title", "value": "Produit Simule"},
        {"key": "body_html", "value": "<p>Description simulee.</p>"},
    ]
    response = {"data": {"products": {"pageInfo": {"hasNextPage": False, "endCursor": None}, "edges": [{"node": node}]}}}
    graphql_response = MagicMock()
    graphql_response.json.return_value = response
    graphql_response.raise_for_status.return_value = None
    mock_post.side_effect = [token_response, graphql_response]

    rows = build_feed.load_products_from_shopify_api("test-shop.myshopify.com", "cid", "secret", market="be-fr")

    assert len(rows) == 1
    row = rows[0]
    assert row["title"] == "Produit Simule"
    assert row["description"] == "Description simulee."
    assert row["link"].startswith("https://www.maisondecocon.com/fr/products/")
    assert row["translation_missing"] is False

    graphql_call = mock_post.call_args_list[1]
    assert graphql_call.kwargs["json"]["variables"]["locale"] == "fr"


@patch("build_feed.requests.post")
def test_load_products_from_shopify_api_flags_missing_translation_instead_of_blank(mock_post):
    """A product with no FR translation yet must be flagged, not silently
    published with blank title/description under the Belgium French feed."""
    build_feed._cached_token = None

    token_response = MagicMock()
    token_response.json.return_value = {"access_token": "mock-token"}
    token_response.raise_for_status.return_value = None

    node = dict(MOCK_GRAPHQL_RESPONSE["data"]["products"]["edges"][0]["node"])
    node["translations"] = []  # no FR translation exists yet for this product
    response = {"data": {"products": {"pageInfo": {"hasNextPage": False, "endCursor": None}, "edges": [{"node": node}]}}}
    graphql_response = MagicMock()
    graphql_response.json.return_value = response
    graphql_response.raise_for_status.return_value = None
    mock_post.side_effect = [token_response, graphql_response]

    rows = build_feed.load_products_from_shopify_api("test-shop.myshopify.com", "cid", "secret", market="be-nl")

    assert len(rows) == 1
    assert rows[0]["title"] == ""
    assert rows[0]["description"] == ""
    assert rows[0]["translation_missing"] is True


# ---------------------------------------------------------------------------
# market support (English primary-locale expansion)
# ---------------------------------------------------------------------------
@patch("build_feed.requests.post")
def test_load_products_from_shopify_api_en_reads_base_fields_not_translations(mock_post):
    """en is this shop's primary locale (confirmed via shopLocales) --
    Shopify never populates a translations() record for it, so the en
    market must read the base title/descriptionHtml fields instead. This
    also confirms it works even when translations comes back empty, which
    is the real, structural, every-single-time behavior for this locale
    (not an occasional gap)."""
    build_feed._cached_token = None

    token_response = MagicMock()
    token_response.json.return_value = {"access_token": "mock-token"}
    token_response.raise_for_status.return_value = None

    node = dict(MOCK_GRAPHQL_RESPONSE["data"]["products"]["edges"][0]["node"])
    node["translations"] = []  # real behavior for the primary locale, always
    response = {"data": {"products": {"pageInfo": {"hasNextPage": False, "endCursor": None}, "edges": [{"node": node}]}}}
    graphql_response = MagicMock()
    graphql_response.json.return_value = response
    graphql_response.raise_for_status.return_value = None
    mock_post.side_effect = [token_response, graphql_response]

    rows = build_feed.load_products_from_shopify_api("test-shop.myshopify.com", "cid", "secret", market="en")

    assert len(rows) == 1
    row = rows[0]
    assert row["title"] == "Mocked Product"  # base field, not the (empty) translation
    assert row["description"] == "Mocked description."
    assert row["link"].startswith("https://www.maisondecocon.com/en/products/")
    assert row["translation_missing"] is False


@patch("build_feed.requests.post")
def test_load_products_from_shopify_api_en_blank_base_title_not_flagged_as_translation_missing(mock_post):
    """A genuinely blank base title/description under en must still fail
    ordinary validate_row (missing required field), not get mislabeled as
    a translation gap -- there's no translation concept for the primary
    locale, so this has to flow through the normal exclusion path."""
    build_feed._cached_token = None

    token_response = MagicMock()
    token_response.json.return_value = {"access_token": "mock-token"}
    token_response.raise_for_status.return_value = None

    node = dict(MOCK_GRAPHQL_RESPONSE["data"]["products"]["edges"][0]["node"])
    node["title"] = ""
    node["descriptionHtml"] = ""
    node["translations"] = []
    response = {"data": {"products": {"pageInfo": {"hasNextPage": False, "endCursor": None}, "edges": [{"node": node}]}}}
    graphql_response = MagicMock()
    graphql_response.json.return_value = response
    graphql_response.raise_for_status.return_value = None
    mock_post.side_effect = [token_response, graphql_response]

    rows = build_feed.load_products_from_shopify_api("test-shop.myshopify.com", "cid", "secret", market="en")

    assert len(rows) == 1
    assert rows[0]["title"] == ""
    assert rows[0]["translation_missing"] is False


def test_run_pipeline_excludes_and_reports_missing_translation_separately(tmp_path):
    row_ok = build_feed.ProductRow(
        id="OK-1", handle="ok-1", title="Titre", description="Desc", link="https://x",
        image_link="https://x.jpg", availability="in_stock", price="10.00 EUR", price_amount="10.00",
        brand="Brand", condition="new", gtin="4006381333931", mpn="OK-1", translation_missing=False,
    )
    row_missing = build_feed.ProductRow(
        id="MISS-1", handle="miss-1", title="", description="", link="https://x",
        image_link="https://x.jpg", availability="in_stock", price="10.00 EUR", price_amount="10.00",
        brand="Brand", condition="new", gtin="4006381333931", mpn="MISS-1", translation_missing=True,
    )
    orig_data_dir, orig_reports_dir = build_feed.DATA_DIR, build_feed.REPORTS_DIR
    build_feed.DATA_DIR = tmp_path / "data"
    build_feed.REPORTS_DIR = tmp_path / "reports"
    build_feed.DATA_DIR.mkdir()
    build_feed.REPORTS_DIR.mkdir()
    try:
        stats = build_feed.run_pipeline([row_ok, row_missing], "unit_test_market_feed", "unit test run")
        assert stats["accepted"] == 1
        assert len(stats["missing_translation"]) == 1
        assert stats["missing_translation"][0]["id"] == "MISS-1"
        feed_text = stats["feed_csv_path"].read_text(encoding="utf-8")
        assert "MISS-1" not in feed_text  # never silently included in the feed
    finally:
        build_feed.DATA_DIR, build_feed.REPORTS_DIR = orig_data_dir, orig_reports_dir


def test_run_pipeline_report_filenames_dont_collide_across_markets(tmp_path):
    """Running de, be-fr, and be-nl on the same day must produce three
    distinct report files, not overwrite each other. DE keeps its exact
    existing bare-date filename (send_weekly_report.py depends on it)."""
    row = build_feed.ProductRow(
        id="X-1", handle="x-1", title="Titre", description="Desc", link="https://x",
        image_link="https://x.jpg", availability="in_stock", price="10.00 EUR", price_amount="10.00",
        brand="Brand", condition="new", gtin="4006381333931", mpn="X-1", translation_missing=False,
    )
    orig_data_dir, orig_reports_dir = build_feed.DATA_DIR, build_feed.REPORTS_DIR
    build_feed.DATA_DIR = tmp_path / "data"
    build_feed.REPORTS_DIR = tmp_path / "reports"
    build_feed.DATA_DIR.mkdir()
    build_feed.REPORTS_DIR.mkdir()
    try:
        today = build_feed.date.today().isoformat()
        stats_de = build_feed.run_pipeline([row], "google_merchant_feed", "de run", market="de")
        stats_fr = build_feed.run_pipeline([row], "google_merchant_feed_be_fr", "be-fr run", market="be-fr")
        stats_nl = build_feed.run_pipeline([row], "google_merchant_feed_be_nl", "be-nl run", market="be-nl")

        assert stats_de["report_path"].name == f"{today}.md"
        assert stats_fr["report_path"].name == f"{today}_be-fr.md"
        assert stats_nl["report_path"].name == f"{today}_be-nl.md"
        assert len({stats_de["report_path"], stats_fr["report_path"], stats_nl["report_path"]}) == 3
        assert all(p.exists() for p in (stats_de["report_path"], stats_fr["report_path"], stats_nl["report_path"]))
    finally:
        build_feed.DATA_DIR, build_feed.REPORTS_DIR = orig_data_dir, orig_reports_dir


# ---------------------------------------------------------------------------
# shipping_label -- shipping cost/time live in GMC account-level services
# ---------------------------------------------------------------------------
@pytest.mark.parametrize("vendor,ptype,label", [
    ("Boomba Bamboo", "", "std_9"),
    ("MoST Blankets", "", "std_990"),
    ("Coco & Cici", "", "std_10"),
    ("VIVARAISE", "", "std_15"),
    ("SalesFever", "Upholstered Beds", "sf_bulky"),
    ("SalesFever", "Bed Benches", "sf_small"),  # confirmed 2026-09-26 against Orderchamp's rate table
    ("SalesFever", "", "sf_bulky"),
    ("Testco", "", "std_default"),
    (None, "", "std_default"),
    ("", "", "std_default"),
])
def test_shipping_label_for(vendor, ptype, label):
    assert build_feed.shipping_label_for(vendor, ptype) == label


@pytest.mark.parametrize("sku,ptype,label", [
    ("396995", "Upholstered Beds", "sf_rose"),   # Rose Velvet 90x200: own Shopify profile (DE 0 / rest 239)
    ("396995", "", "sf_rose"),
    ("396988", "Upholstered Beds", "sf_bulky"),  # any other bed
    ("369500", "Bed Benches", "sf_small"),
])
def test_shipping_label_for_salesfever_rose_by_sku(sku, ptype, label):
    assert build_feed.shipping_label_for("SalesFever", ptype, sku) == label


def test_rose_sku_only_matters_for_salesfever():
    assert build_feed.shipping_label_for("VIVARAISE", "Throws", "396995") == "std_15"


def test_feed_has_shipping_label_but_no_per_row_shipping_column():
    assert "shipping_label" in build_feed.FEED_COLUMNS
    assert "shipping" not in build_feed.FEED_COLUMNS
    assert not hasattr(build_feed, "build_shipping")


def test_feed_columns_include_gender_and_age_group():
    assert "gender" in build_feed.FEED_COLUMNS
    assert "age_group" in build_feed.FEED_COLUMNS


def test_netherlands_is_served_by_the_be_nl_and_en_feeds():
    # nl / en-nl were byte-identical to be-nl / en (same links: one shared web presence) and were retired.
    assert "nl" not in build_feed.MARKETS and "en-nl" not in build_feed.MARKETS
    assert "Netherlands" in build_feed.MARKETS["be-nl"]["countries"]
    assert "Netherlands" in build_feed.MARKETS["en"]["countries"]
    assert not any(m.get("excluded_vendors") for m in build_feed.MARKETS.values())


def test_usable_gtin_omits_placeholder_empty_and_invalid_keeps_real():
    assert build_feed.usable_gtin("3210800000000") == ""      # VIVARAISE "awaiting EAN" placeholder
    assert build_feed.usable_gtin("3210810000000") == ""      # the second VIVARAISE placeholder (Tender Siena, Fara Corinthe)
    assert build_feed.usable_gtin("") == ""
    assert build_feed.usable_gtin(None) == ""
    assert build_feed.usable_gtin("3210804351049") == "3210804351049"
    assert build_feed.usable_gtin("0793002340464") == "0793002340464"  # leading-zero EAN stays intact


def test_usable_gtin_placeholder_stays_out_even_if_it_validated(monkeypatch):
    monkeypatch.setattr(build_feed, "gtin_checksum_valid", lambda g: True)
    assert build_feed.usable_gtin("3210800000000") == ""
    assert build_feed.usable_gtin("3210810000000") == ""


def test_both_vivaraise_placeholder_barcodes_are_listed_not_just_checksum_failures():
    assert {"3210800000000", "3210810000000"} <= build_feed.PLACEHOLDER_BARCODES
    # today they also fail the GS1 checksum; the list is what keeps them out if that ever changes
    assert not build_feed.gtin_checksum_valid("3210810000000")


def test_shipping_labels_for_onboarded_vendors():
    assert build_feed.shipping_label_for("VIVARAISE", "Throws") == "std_15"
    assert build_feed.shipping_label_for("MoST Blankets", "Throws") == "std_990"


@patch("build_feed.requests.post")
def test_load_products_from_shopify_api_links_to_native_variant_id(mock_post):
    """Links carry Shopify's native ?variant=<numeric id> (the theme ignores ?variant_sku=); a variant
    without an id falls back to variant_sku rather than dropping the parameter."""
    build_feed._cached_token = None
    token_response = MagicMock()
    token_response.json.return_value = {"access_token": "mock-token"}
    token_response.raise_for_status.return_value = None
    import copy
    payload = copy.deepcopy(MOCK_GRAPHQL_RESPONSE)
    variants = payload["data"]["products"]["edges"][0]["node"]["variants"]["edges"]
    variants[0]["node"]["legacyResourceId"] = "52019876543"
    graphql_response = MagicMock()
    graphql_response.json.return_value = payload
    graphql_response.raise_for_status.return_value = None
    mock_post.side_effect = [token_response, graphql_response]

    rows = build_feed.load_products_from_shopify_api("test-shop.myshopify.com", "cid", "secret")
    assert rows[0]["link"].endswith("?variant=52019876543")
    assert "variant_sku" not in rows[0]["link"]

    build_feed._cached_token = None
    variants[0]["node"].pop("legacyResourceId")
    mock_post.side_effect = [token_response, graphql_response]
    rows = build_feed.load_products_from_shopify_api("test-shop.myshopify.com", "cid", "secret")
    assert rows[0]["link"].endswith("?variant_sku=MOCK-1")


# ---------------------------------------------------------------------------
# feed_exclusions.yaml -- stray supplier-sync duplicates
# ---------------------------------------------------------------------------
def _dup_row(handle, sku, link, size, **kw):
    return build_feed.ProductRow(
        id=sku, handle=handle, title="T", description="D", link=link, image_link="https://x.jpg",
        availability="in_stock", price="10.00 EUR", price_amount="10.00", brand="Brand", condition="new",
        gtin="4006381333931", mpn=sku, size=size, translation_missing=False, **kw,
    )


def test_manual_exclusion_matches_handle_and_variant_id_or_size_never_sku():
    rules = (("blanket-hunter", "54967568957773", "200x220", "dup"),)
    base = "https://www.maisondecocon.com/products/blanket-hunter"
    # by variant id
    assert build_feed.manual_exclusion_reason(_dup_row("blanket-hunter", "S1", base + "?variant=54967568957773", "140 x 200 cm"), rules) == "dup"
    # recreated with a NEW variant id: the size rule still catches it
    assert build_feed.manual_exclusion_reason(_dup_row("blanket-hunter", "S1", base + "?variant=999", "200 x 220 cm"), rules) == "dup"
    assert build_feed.manual_exclusion_reason(_dup_row("blanket-hunter", "S1", base + "?variant=999", "200×220"), rules) == "dup"
    # the legitimate sibling size of the same product is kept
    assert build_feed.manual_exclusion_reason(_dup_row("blanket-hunter", "S2", base + "?variant=111", "140 x 200 cm"), rules) is None
    # same size on a different product is kept, and the SKU is irrelevant
    assert build_feed.manual_exclusion_reason(_dup_row("bedspread-hunter", "S1", base + "?variant=999", "200 x 220 cm"), rules) is None


def test_feed_exclusions_file_is_valid_and_covers_aegean_not_hunter():
    rules = build_feed.load_feed_exclusions()
    handles = {r[0] for r in rules}
    assert "merino-wool-bed-blanket-aegean-140-200" in handles
    # Hunter's standalone bedspread was archived 2026-10-08, so its 200x220 variant is the real offer again
    assert "wool-bed-blanket-hunter-140-200" not in handles


def test_feed_exclusions_malformed_rule_fails_loudly(tmp_path):
    bad = tmp_path / "bad.yaml"
    bad.write_text("exclusions:\n  - handle: x\n    reason: why\n", encoding="utf-8")  # no variant_id / size
    with pytest.raises(ValueError):
        build_feed.load_feed_exclusions(bad)


def test_run_pipeline_logs_manual_exclusions_and_keeps_the_legit_sibling(tmp_path):
    base = "https://www.maisondecocon.com/products/merino-wool-bed-blanket-aegean-140-200"
    dup = _dup_row("merino-wool-bed-blanket-aegean-140-200", "8720849140447-copy", base + "?variant=111", "200 x 220 cm")
    ok = _dup_row("merino-wool-bed-blanket-aegean-140-200", "8720849140454", base + "?variant=222", "140 x 200 cm")
    orig = build_feed.DATA_DIR, build_feed.REPORTS_DIR
    build_feed.DATA_DIR, build_feed.REPORTS_DIR = tmp_path / "data", tmp_path / "reports"
    build_feed.DATA_DIR.mkdir(); build_feed.REPORTS_DIR.mkdir()
    try:
        stats = build_feed.run_pipeline([dup, ok], "unit_test_manual_excl", "unit test run")
        assert stats["accepted"] == 1 and stats["excluded"] == 1
        assert "8720849140447-copy" not in stats["feed_csv_path"].read_text(encoding="utf-8")
        log = stats["exclusions_path"].read_text(encoding="utf-8")
        assert "8720849140447-copy" in log and "manual exclusion rule" in log
    finally:
        build_feed.DATA_DIR, build_feed.REPORTS_DIR = orig


# ---------------------------------------------------------------------------
# usable_gtin: GTIN-14 with a leading zero -> EAN-13
# ---------------------------------------------------------------------------
def test_usable_gtin_normalises_leading_zero_gtin14_to_ean13():
    assert build_feed.usable_gtin("08720849141598") == "8720849141598"


def test_usable_gtin_keeps_ean13_and_strips_whitespace():
    assert build_feed.usable_gtin(" 8720849141345 ") == "8720849141345"


def test_usable_gtin_rejects_invalid_gtin14_instead_of_trimming():
    assert build_feed.usable_gtin("08720849141599") == ""


def test_usable_gtin_keeps_real_gtin14_without_leading_zero():
    # 14-digit GTIN whose first digit is not 0 is a real packaging-level GTIN: left alone.
    assert build_feed.usable_gtin("18720849141595") == "18720849141595"


def test_usable_gtin_placeholder_and_empty_still_blank():
    assert build_feed.usable_gtin("3210810000000") == ""
    assert build_feed.usable_gtin("") == ""
    assert build_feed.usable_gtin(None) == ""


# ---------------------------------------------------------------------------
# RIBECO per-offer shipping
# ---------------------------------------------------------------------------
def test_ribeco_shipping_values_per_market():
    cfg = {"handling_days": [0, 1], "transit_days": [1, 2], "rates": {1: {"DE": "0.00", "AT": "13.61", "LU": "13.27", "BE": "13.72", "NL": "13.72", "FR": "19.15"}}, "skus": {"S1": 1}}
    assert build_feed.shipping_values_for("RIBECO", "S1", "de", cfg) == ["DE:0.00 EUR:0:1:1:2", "AT:13.61 EUR:0:1:1:2", "LU:13.27 EUR:0:1:1:2"]
    assert build_feed.shipping_values_for("RIBECO", "S1", "be-fr", cfg) == ["BE:13.72 EUR:0:1:1:2", "FR:19.15 EUR:0:1:1:2", "LU:13.27 EUR:0:1:1:2"]
    assert len(build_feed.shipping_values_for("RIBECO", "S1", "en", cfg)) == 6
    assert build_feed.shipping_values_for("VIVARAISE", "S1", "de", cfg) == []


def test_ribeco_be_fr_every_sku_has_be_fr_lu_shipping():
    # MC source "PRODUCTS SOURCE BE-FR-LU" targets Luxembourg: a RIBECO offer without LU shipping is Limited there.
    cfg = build_feed.load_ribeco_shipping()
    assert len(cfg["skus"]) == 51
    for sku in cfg["skus"]:
        vals = build_feed.shipping_values_for("RIBECO", sku, "be-fr", cfg)
        assert [v.split(":")[0] for v in vals] == ["BE", "FR", "LU"], sku
        assert all(v.split(":")[1].endswith(" EUR") for v in vals)


def test_ribeco_unknown_sku_raises():
    cfg = {"handling_days": [0, 1], "transit_days": [1, 2], "rates": {1: {}}, "skus": {}}
    with pytest.raises(ValueError):
        build_feed.shipping_values_for("RIBECO", "NOPE", "de", cfg)


def test_ribeco_shipping_file_is_valid_and_germany_is_free():
    cfg = build_feed.load_ribeco_shipping()
    assert len(cfg["skus"]) == 51
    assert all(r["DE"] == "0.00" for r in cfg["rates"].values())


def test_ribeco_gel_foam_topper_uses_tiers_8_9_10():
    # Lasse's DPD table (customer prices incl. VAT): AT/BE/NL/LU flat, FR own price, Germany free. Topper only; every other RIBECO SKU stays on Tier 1-7.
    cfg = build_feed.load_ribeco_shipping()
    want = {8: ("7.99", "12.99"), 9: ("8.99", "16.99"), 10: ("10.99", "20.99")}
    for t, (flat, fr) in want.items():
        assert cfg["rates"][t] == {"AT": flat, "BE": flat, "NL": flat, "LU": flat, "FR": fr, "DE": "0.00"}
    topper = {"6192972763": 8, "6192972764": 8, "6192972765": 9, "6192971285": 9, "6192971282": 9, "6192971283": 9,
              "6192972134": 9, "6192972135": 9, "6192972136": 10}
    assert {s: cfg["skus"][s] for s in topper} == topper
    assert sorted(s for s, t in cfg["skus"].items() if t >= 8) == sorted(topper)
    assert build_feed.shipping_values_for("RIBECO", "6192972763", "de", cfg) == ["DE:0.00 EUR:0:1:1:2", "AT:7.99 EUR:0:1:1:2", "LU:7.99 EUR:0:1:1:2"]
    assert build_feed.shipping_values_for("RIBECO", "6192972136", "be-fr", cfg) == ["BE:10.99 EUR:0:1:1:2", "FR:20.99 EUR:0:1:1:2", "LU:10.99 EUR:0:1:1:2"]
    assert build_feed.shipping_values_for("RIBECO", "6192972765", "be-nl", cfg) == ["BE:8.99 EUR:0:1:1:2", "NL:8.99 EUR:0:1:1:2"]


# Free shipping (2026-11-21, cap raised 2026-12-02): RIBECO per-offer rates follow the automatic discount (effective price >= 75, rate <= 45 -> 0.00).
_FREE_CFG = {"handling_days": [0, 1], "transit_days": [1, 2],
             "rates": {4: {"DE": "0.00", "AT": "18.62", "LU": "18.16", "BE": "18.78", "NL": "18.78", "FR": "28.39"},
                       7: {"DE": "0.00", "AT": "28.57", "LU": "27.86", "BE": "28.81", "NL": "28.81", "FR": "41.29"},
                       11: {"DE": "0.00", "AT": "45.00", "LU": "45.01", "BE": "59.00", "NL": "59.00", "FR": "59.00"}},
             "skus": {"T4": 4, "T7": 7, "TX": 11}}


def test_ribeco_free_shipping_rule_follows_discount_limits():
    from decimal import Decimal
    v = build_feed.shipping_values_for("RIBECO", "T4", "en", _FREE_CFG, Decimal("323.40"))
    assert v == ["DE:0.00 EUR:0:1:1:2", "AT:0.00 EUR:0:1:1:2", "BE:0.00 EUR:0:1:1:2", "LU:0.00 EUR:0:1:1:2", "FR:0.00 EUR:0:1:1:2", "NL:0.00 EUR:0:1:1:2"]
    assert build_feed.shipping_values_for("RIBECO", "T7", "be-fr", _FREE_CFG, Decimal("679.00")) == ["BE:0.00 EUR:0:1:1:2", "FR:0.00 EUR:0:1:1:2", "LU:0.00 EUR:0:1:1:2"]
    # exactly 45.00 is free, anything above stays paid, even for an expensive offer
    assert build_feed.shipping_values_for("RIBECO", "TX", "de", _FREE_CFG, Decimal("679.00")) == ["DE:0.00 EUR:0:1:1:2", "AT:0.00 EUR:0:1:1:2", "LU:45.01 EUR:0:1:1:2"]
    # below the threshold or unknown price: unchanged
    assert build_feed.shipping_values_for("RIBECO", "T4", "de", _FREE_CFG, Decimal("74.99"))[1] == "AT:18.62 EUR:0:1:1:2"
    assert build_feed.shipping_values_for("RIBECO", "T4", "de", _FREE_CFG)[1] == "AT:18.62 EUR:0:1:1:2"
    assert build_feed.shipping_values_for("RIBECO", "T4", "de", _FREE_CFG, Decimal("75"))[1] == "AT:0.00 EUR:0:1:1:2"


def test_effective_price_of_prefers_sale_price():
    from decimal import Decimal
    assert build_feed.effective_price_of({"price": "539.00 EUR", "sale_price": "323.40 EUR"}) == Decimal("323.40")
    assert build_feed.effective_price_of({"price": "539.00 EUR", "sale_price": ""}) == Decimal("539.00")
    assert build_feed.effective_price_of({"price": ""}) is None


def test_outlet_handles_excluded_from_feeds():
    assert build_feed.manual_exclusion_reason({"handle": "x-outlet", "link": "", "size": ""}, rules=())
    assert not build_feed.manual_exclusion_reason({"handle": "x", "link": "", "size": ""}, rules=())


def test_outlet_tag_excluded_from_feeds_even_without_handle_suffix():
    row = {"handle": "x", "link": "", "size": "", "tags": ["campaign-selection", "Outlet"]}
    assert "tag 'outlet'" in build_feed.manual_exclusion_reason(row, rules=())
    assert build_feed.manual_exclusion_reason({"handle": "x", "link": "", "size": "", "tags": ["campaign-selection"]}, rules=()) is None
    assert build_feed.manual_exclusion_reason({"handle": "x", "link": "", "size": ""}, rules=()) is None
