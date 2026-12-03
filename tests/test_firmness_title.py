import csv

import pytest

import build_feed
import title_override as to


def opts(name, value, translated=None):
    tr = [{"key": "name", "value": translated}] if translated else []
    return [{"name": name, "value": value, "optionValue": {"translations": tr}},
            {"name": "Size", "value": "40×80 cm", "optionValue": {"translations": []}}]


@pytest.mark.parametrize("locale,primary,translated,expected", [
    ("en", True, None, "Soft"), ("de", False, "Weich", "Weich"), ("fr", False, "Moelleux", "Moelleux"),
    ("nl", False, "Zacht", "Zacht")])
def test_converted_product_gets_firmness_in_every_market(locale, primary, translated, expected):
    assert build_feed.firmness_for(opts("Comfort", "Soft", translated), locale, primary) == (expected, False)


def test_german_base_is_used_for_de_only():
    assert build_feed.firmness_for(opts("Komfort", "Fest"), "de") == ("Fest", False)
    for locale, primary in (("en", True), ("fr", False), ("nl", False)):
        assert build_feed.firmness_for(opts("Komfort", "Fest"), locale, primary) == ("", True)


def test_untranslated_english_base_does_not_leak_into_other_markets():
    assert build_feed.firmness_for(opts("Comfort", "Soft"), "de") == ("", True)


def test_no_firmness_option():
    assert build_feed.firmness_for([{"name": "Größe", "value": "40×80 cm"}], "de") == ("", False)
    assert build_feed.firmness_for(None, "de") == ("", False)


@pytest.mark.parametrize("title,brand,expected", [
    ("3-Kammer-Kissen 40x80 – RIBECO", "RIBECO", "3-Kammer-Kissen 40x80, Weich – RIBECO"),
    ("3-Kammer-Kissen – RIBECO", "RIBECO", "3-Kammer-Kissen 40x80, Weich – RIBECO"),
    ("3-Chamber Pillow", "RIBECO", "3-Chamber Pillow 40x80, Weich"),
    ("Kissen Weich 40x80", "RIBECO", "Kissen Weich 40x80")])
def test_size_added_only_if_missing_and_firmness_before_suffix(title, brand, expected):
    assert to.add_variant_facts(title, "40×80 cm", "Weich", brand) == expected


def test_no_firmness_leaves_title_alone():
    assert to.add_variant_facts("3-Chamber Pillow", "40×80 cm", "", "RIBECO") == "3-Chamber Pillow"


def test_long_title_keeps_size_firmness_and_suffix():
    new = to.add_variant_facts("Kissen " * 30 + "– RIBECO", "40×80 cm", "Weich", "RIBECO")
    assert len(new) <= to.MAX_TITLE_LEN and new.endswith(" 40x80, Weich – RIBECO")


@pytest.mark.parametrize("market,title,firmness,expected", [
    ("de", "3-Kammer-Kissen", ("Weich", "Fest"), ("3-Kammer-Kissen 40x80, Weich – RIBECO", "3-Kammer-Kissen 40x80, Fest – RIBECO")),
    ("be-fr", "Oreiller à 3 chambres", ("Moelleux", "Ferme"), ("Oreiller à 3 chambres 40x80, Moelleux", "Oreiller à 3 chambres 40x80, Ferme"))])
def test_pipeline_titles_differ_by_firmness(tmp_path, monkeypatch, market, title, firmness, expected):
    monkeypatch.setattr(build_feed, "DATA_DIR", tmp_path)
    monkeypatch.setattr(build_feed, "REPORTS_DIR", tmp_path)
    rows = [build_feed.ProductRow(handle="3-chamber-pillow", id=sku, mpn=sku, title=title, description="Text", link="https://x/p",
                                  image_link="https://x/i.jpg", price_amount="50.00", price="50.00 EUR", availability="in_stock",
                                  vendor="RIBECO", brand="RIBECO", condition="new", size="40×80 cm", firmness=f, tags=[])
            for sku, f in zip(("6192972160", "6192972861"), firmness)]
    build_feed.run_pipeline(rows, "feed", "test", market=market)
    with open(tmp_path / "feed.csv", encoding="utf-8") as fh:
        assert tuple(r["title"] for r in csv.DictReader(fh)) == expected


def warm(name, value, translated=None):
    tr = [{"key": "name", "value": translated}] if translated else []
    return [{"name": name, "value": value, "optionValue": {"translations": tr}}]


@pytest.mark.parametrize("locale,primary,translated,expected", [
    ("de", False, "Warm", "Wärmeklasse Warm"), ("nl", False, "Warm", "Warmteklasse Warm"),
    ("en", True, None, "Warm"), ("fr", False, "Chaude", "Chaude")])
def test_warmth_prefix_only_in_de_and_nl(locale, primary, translated, expected):
    assert build_feed.warmth_for(warm("Warmth rating", "Warm", translated), locale, primary) == (expected, False)


def test_warmth_without_translation_stays_out():
    assert build_feed.warmth_for(warm("Warmth rating", "Light"), "fr") == ("", True)
    assert build_feed.warmth_for(warm("Wärmeklasse", "Leicht"), "de") == ("Wärmeklasse Leicht", False)


@pytest.mark.parametrize("title,brand,fact,expected", [
    ("Daunendecke 200x200 – RIBECO", "RIBECO", "Wärmeklasse Warm", "Daunendecke 200x200, Wärmeklasse Warm – RIBECO"),
    ("Down Duvet", "RIBECO", "Warm", "Down Duvet 200x200, Warm"),
    ("Couette en duvet", "RIBECO", "Chaude", "Couette en duvet 200x200, Chaude")])
def test_warmth_title_shape(title, brand, fact, expected):
    assert to.add_variant_facts(title, "200×200 cm", fact, brand) == expected
