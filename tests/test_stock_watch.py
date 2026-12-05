from send_weekly_report import stock_watch

HEAD = "id,link,size,availability\n"


def feed(tmp_path, *rows):
    path = tmp_path / "feed.csv"
    path.write_text(HEAD + "".join(rows), encoding="utf-8")
    return path


def row(handle, size, availability):
    return f"1,https://maisondecocon.com/products/{handle}?variant=1,{size},{availability}\n"


def test_reports_sold_out_back_in_stock_and_missing(tmp_path):
    path = feed(tmp_path, row("a", "140x200", "out_of_stock"), row("b", "200x200", "in_stock"), row("b-kids", "100x135", "in_stock"))
    text = "\n".join(stock_watch(path, ("a", "b", "c")))
    assert "a: still sold out (1 variants)" in text
    assert "b: BACK IN STOCK (200x200)" in text
    assert "c: CHECK FAILED" in text


def test_missing_feed_is_reported(tmp_path):
    assert "CHECK FAILED" in "\n".join(stock_watch(tmp_path / "none.csv"))
