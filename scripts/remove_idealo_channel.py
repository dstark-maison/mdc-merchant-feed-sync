#!/usr/bin/env python3
"""
One-time removal of the idealo channel (idealo contract ends 2026-12-30). Run by
.github/workflows/remove-idealo-channel.yml on 2026-12-31; safe to run by hand on a copy:

    python scripts/remove_idealo_channel.py --root <repo or copy of repo>

Removes: idealo_feed.py, data/idealo_feed*.csv, reports/*_idealo.md, tests/test_idealo_feed.py.
Edits (surgical, every anchor is asserted -- a drifted file aborts the run instead of being guessed at):
  * tests/test_brand_overlap_idealo.py -> keeps the GMC-relevant overlap tests as tests/test_brand_title_overlap.py
  * tests/test_black_week.py           -> drops only the tests that call the idealo pipeline
  * brand_title_dryrun.py              -> drops the idealo source row
NOT touched: build_feed.py, the GMC feeds/data, black_week.py (shared pricing helpers), README/CHANGELOG, the
build-idealo-feed.yml workflow (a GITHUB_TOKEN push cannot modify workflow files; the caller handles it).

Exit code 0 = applied, 1 = an anchor did not match (nothing half-applied is committed by the caller).
"""
import argparse
import ast
import re
import sys
from pathlib import Path


class Drift(Exception):
    pass


def read(p):
    with open(p, encoding="utf-8", newline="") as fh:
        text = fh.read()
    crlf = "\r\n" in text
    return text.replace("\r\n", "\n"), crlf


def write(p, text, crlf):
    p.write_text(text.replace("\n", "\r\n") if crlf else text, encoding="utf-8", newline="")


def replace_once(text, old, new, label, count=1):
    n = text.count(old)
    if n != count:
        raise Drift(f"{label}: expected {count} occurrence(s) of {old[:70]!r}, found {n}")
    return text.replace(old, new)


def delete_top_level_defs(text, names, label):
    """Remove whole top-level functions (decorators included) plus the blank lines after them."""
    tree = ast.parse(text)
    lines = text.split("\n")
    spans = []
    found = set()
    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name in names:
            start = min([node.lineno] + [d.lineno for d in node.decorator_list]) - 1
            spans.append((start, node.end_lineno))  # [start, end) in 0-based line indices
            found.add(node.name)
    missing = set(names) - found
    if missing:
        raise Drift(f"{label}: functions not found: {sorted(missing)}")
    for start, end in sorted(spans, reverse=True):
        while end < len(lines) and lines[end].strip() == "":
            end += 1
        del lines[start:end]
    return "\n".join(lines)


def collapse_blank_runs(text):
    return re.sub(r"\n{4,}", "\n\n\n", text)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--root", default=".")
    root = Path(ap.parse_args().root).resolve()
    actions = []

    try:
        # ---- 1. plain deletions ------------------------------------------------------------------
        targets = [root / "idealo_feed.py", root / "data" / "idealo_feed.csv",
                   root / "data" / "idealo_feed_exclusions.csv", root / "tests" / "test_idealo_feed.py"]
        targets += sorted((root / "reports").glob("*_idealo.md"))
        for t in targets:
            if t.exists():
                t.unlink()
                actions.append(f"deleted  {t.relative_to(root).as_posix()}")

        # ---- 2. tests/test_brand_overlap_idealo.py: keep the GMC overlap tests ---------------------
        old = root / "tests" / "test_brand_overlap_idealo.py"
        if old.exists():
            text, crlf = read(old)
            marker = "# idealo: same mapping, shared function"
            if text.count(marker) != 1:
                raise Drift(f"{old.name}: idealo section marker not found exactly once")
            head = text[: text.index(marker)]
            head = head[: head.rindex("# ----")].rstrip() + "\n"  # cut the banner line above the marker
            head = replace_once(head, "import idealo_feed  # noqa: E402\n", "", old.name)
            head = replace_once(
                head,
                'Tests for (1) the brand/title overlap merge and (2) the brands.yaml mapping as\napplied to the idealo feed (shared function, same rules as the GMC feed).',
                "Tests for the brand/title overlap merge (build_feed.title_with_brand).",
                old.name,
            )
            if "csv." not in head:
                head = replace_once(head, "import csv\n", "", old.name)
            if "idealo" in head.lower():
                raise Drift(f"{old.name}: idealo text left in the kept part")
            new = root / "tests" / "test_brand_title_overlap.py"
            write(new, head, crlf)
            old.unlink()
            actions.append("split    tests/test_brand_overlap_idealo.py -> tests/test_brand_title_overlap.py (GMC overlap tests kept)")

        # ---- 3. tests/test_black_week.py: drop only the idealo-pipeline tests -----------------------
        p = root / "tests" / "test_black_week.py"
        if p.exists():
            text, crlf = read(p)
            text = replace_once(
                text,
                '    ide = _run_idealo(tmp_path, monkeypatch, "i_xmas_off", berlin(2026, 12, 10, 12, 0))\n'
                '    assert [r["price"] for r in ide if r["sku"].endswith("-VV")] and all(r["price"] == "29.95" for r in ide if r["sku"].endswith("-VV"))\n',
                "",
                p.name,
            )
            text = delete_top_level_defs(
                text,
                ["_run_idealo", "test_idealo_pipeline_price_inside_and_outside_window", "test_idealo_pipeline_christmas_window"],
                p.name,
            )
            text = re.sub(r"^# ---- end to end through the idealo pipeline -+\n", "", text, flags=re.M)
            text = collapse_blank_runs(text)
            if "idealo_feed" in text or "_run_idealo" in text:
                raise Drift(f"{p.name}: idealo_feed/_run_idealo still referenced after the edit")
            write(p, text, crlf)
            actions.append("edited   tests/test_black_week.py (idealo-pipeline tests removed; black_week.idealo_price tests kept)")

        # ---- 4. brand_title_dryrun.py: drop the idealo source row ---------------------------------
        p = root / "brand_title_dryrun.py"
        if p.exists():
            text, crlf = read(p)
            text = replace_once(text, '    ("idealo", "idealo", "de", "idealo_feed"),\n', "", p.name)
            text = replace_once(
                text,
                '                if feed == "idealo":  # idealo columns: sku/brand/title\n'
                '                    raw = {**raw, "id": raw["sku"], "item_group_id": raw["sku"]}\n',
                "",
                p.name,
            )
            text = replace_once(text, 'for market in ("de", "idealo"):', 'for market in ("de",):', p.name, count=2)
            text = replace_once(text, "the four GMC markets and idealo, built with", "the four GMC markets, built with", p.name)
            if "idealo" in text.lower():
                raise Drift(f"{p.name}: idealo still mentioned after the edit")
            write(p, text, crlf)
            actions.append("edited   brand_title_dryrun.py (idealo source row removed)")

        # ---- 5. nothing may still import the removed module; edited files must compile ------------
        for py in root.rglob("*.py"):
            if ".git" in py.parts or "__pycache__" in py.parts:
                continue
            src = py.read_text(encoding="utf-8", errors="replace")
            if re.search(r"^\s*(import idealo_feed|from idealo_feed)\b", src, re.M):
                raise Drift(f"{py.relative_to(root).as_posix()}: still imports idealo_feed")
        for name in ("tests/test_black_week.py", "tests/test_brand_title_overlap.py", "brand_title_dryrun.py"):
            f = root / name
            if f.exists():
                compile(f.read_text(encoding="utf-8"), str(f), "exec")  # syntax check only, writes nothing
    except (Drift, SyntaxError) as e:
        print(f"ABORT: {e}", file=sys.stderr)
        return 1

    print("\n".join(actions))
    print(f"-- {sum(a.startswith('deleted') for a in actions)} file(s) deleted, "
          f"{sum(not a.startswith('deleted') for a in actions)} file(s) split/edited")
    return 0


if __name__ == "__main__":
    sys.exit(main())
