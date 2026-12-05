import json

from build_feed import size_from_size_fit


def rich(*paragraphs):
    return json.dumps({"type": "root", "children": [
        {"type": "paragraph", "children": [{"type": "text", "value": p}]} for p in paragraphs]})


def test_single_size():
    assert size_from_size_fit(rich("30 × 50 cm")) == "30x50"
    assert size_from_size_fit(rich("Size: 90 × 200 cm. Overall dimensions: 101.5 × 214.5 × 91 cm.")) == "90x200"


def test_ambiguous_or_missing_stays_blank():
    assert size_from_size_fit(rich("40 × 80 cm · 80 × 80 cm")) == ""
    assert size_from_size_fit(rich("40 × 80 cm", "80 × 80 cm")) == ""
    assert size_from_size_fit(rich("101 × 214 × 91 cm")) == ""
    assert size_from_size_fit("30 × 50 cm") == ""
    assert size_from_size_fit(None) == ""


def test_attribute_only_title_unchanged(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    import build_feed
    monkeypatch.setattr(build_feed, "REPORTS_DIR", tmp_path)
    row = build_feed.ProductRow(
        handle="wool-blanket", id="SKU1", title="Wolldecke „Venezia“ in Grau", description="Wolldecke.",
        link="https://www.maisondecocon.com/products/wool-blanket", image_link="https://cdn.shopify.com/a.jpg",
        price_amount="99.00", price="99.00 EUR", availability="in_stock", vendor="MoST Blankets", brand="MoST Blankets",
        condition="new", gtin="", mpn="SKU1", item_group_id="wool-blanket", size="", fit_size="140x200",
        product_type="Blankets", tags=[])
    seen = []
    monkeypatch.setattr(build_feed.black_week, "gmc_sale_fields", lambda r, now: (seen.append((r["title"], r["size"])) or ("", "")))
    build_feed.run_pipeline([row], str(tmp_path / "feed"), "test")
    assert seen and seen[0][1] == "140x200"
    assert "140x200" not in seen[0][0]
