#!/usr/bin/env python3
"""Publish gate: sanity-check a freshly built latest-data.js (and research file)
BEFORE it is published to GitHub Pages.

Usage:
  python automation/validate_feed.py assets/latest-data.js \
      [--baseline /path/to/last-good/latest-data.js] \
      [--research automation/research-data.json] \
      [--research-baseline /path/to/last-good/research-data.json]

Exit code 0 = safe to publish, 1 = reject (the workflow then keeps the last
good copy). Everything is printed so the Actions log shows exactly why.

latest-data.js checks (all failures reject):
  - parses: LATEST_ITEMS array + LATEST_UPDATED stamp
  - at least MIN_ITEMS items, and not under 60% of the baseline's count
  - every item has id/title/source/category/published/url/type, an http(s)
    URL and a parseable date; type is article or video
  - ids are unique
  - nothing dated more than 1 day in the future; LATEST_UPDATED not in the
    future and not older than the baseline's
  - not an obvious wipe: the newest item must not be older than the baseline's
    newest item by more than 48h (guards against a stale/empty source)
Unknown categories only warn (new sections get added over time).

research-data.json checks: valid JSON with an "items" list, not under 50% of
the baseline's size (when the baseline has 100+ items).
"""
import argparse
import json
import re
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

MIN_ITEMS = 30
KEEP_RATIO = 0.6
RESEARCH_KEEP_RATIO = 0.5
REQUIRED = ("id", "title", "source", "category", "published", "url", "type")
KNOWN_CATEGORIES = {"club", "transfers", "videos", "academy", "team"}
KNOWN_TYPES = {"article", "video"}


def ts(value):
    dt = datetime.fromisoformat(str(value).strip())
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def parse_feed(path):
    """Return (items, updated_datetime). Raises ValueError with a clear message."""
    text = Path(path).read_text(encoding="utf-8")
    arr = re.search(r"LATEST_ITEMS\s*=\s*(\[.*?\n\]);", text, re.S)
    upd = re.search(r'LATEST_UPDATED\s*=\s*"([^"]+)"', text)
    if not arr:
        raise ValueError("LATEST_ITEMS array not found")
    if not upd:
        raise ValueError("LATEST_UPDATED stamp not found")
    try:
        items = json.loads(arr.group(1))
    except json.JSONDecodeError as e:
        raise ValueError(f"LATEST_ITEMS is not valid JSON: {e}")
    if not isinstance(items, list):
        raise ValueError("LATEST_ITEMS is not a list")
    try:
        return items, ts(upd.group(1))
    except ValueError:
        raise ValueError(f"LATEST_UPDATED is not a valid date: {upd.group(1)!r}")


def newest(items):
    dates = []
    for it in items:
        try:
            dates.append(ts(it["published"]))
        except Exception:
            pass
    return max(dates) if dates else None


def check_feed(path, baseline_path):
    problems, warnings = [], []
    try:
        items, updated = parse_feed(path)
    except (ValueError, OSError) as e:
        return [f"cannot read candidate feed: {e}"], warnings

    now = datetime.now(timezone.utc)
    base_items = base_updated = None
    if baseline_path and Path(baseline_path).is_file():
        try:
            base_items, base_updated = parse_feed(baseline_path)
        except (ValueError, OSError) as e:
            warnings.append(f"baseline unreadable, comparisons skipped: {e}")

    # Size
    n = len(items)
    if n < MIN_ITEMS:
        problems.append(f"only {n} items (minimum {MIN_ITEMS})")
    if base_items and n < KEEP_RATIO * len(base_items):
        problems.append(f"item count fell from {len(base_items)} to {n} (more than {round((1-KEEP_RATIO)*100)}% drop)")

    # Per-item shape
    seen, dupes, bad = set(), set(), []
    for i, it in enumerate(items):
        if not isinstance(it, dict):
            bad.append(f"#{i}: not an object")
            continue
        missing = [k for k in REQUIRED if not str(it.get(k, "")).strip()]
        if missing:
            bad.append(f"#{i} ({str(it.get('title', ''))[:40]!r}): missing {', '.join(missing)}")
            continue
        if not it["url"].startswith(("http://", "https://")):
            bad.append(f"#{i}: url is not http(s): {it['url'][:60]!r}")
        if it["type"] not in KNOWN_TYPES:
            bad.append(f"#{i}: unknown type {it['type']!r}")
        if it["category"] not in KNOWN_CATEGORIES:
            warnings.append(f"new category {it['category']!r}")
        try:
            if ts(it["published"]) > now + timedelta(days=1):
                bad.append(f"#{i}: published date is in the future ({it['published']})")
        except ValueError:
            bad.append(f"#{i}: unparseable published date {it['published']!r}")
        if it["id"] in seen:
            dupes.add(it["id"])
        seen.add(it["id"])
    if bad:
        problems.append(f"{len(bad)} malformed item(s): " + "; ".join(bad[:5]) + (" ..." if len(bad) > 5 else ""))
    if dupes:
        problems.append(f"{len(dupes)} duplicate id(s), e.g. {sorted(dupes)[0]}")

    # Stamp
    if updated > now + timedelta(minutes=10):
        problems.append(f"LATEST_UPDATED is in the future ({updated.isoformat()})")
    if base_updated and updated < base_updated:
        problems.append(f"LATEST_UPDATED went backwards ({base_updated.isoformat()} -> {updated.isoformat()})")

    # Not a stale/empty wipe
    new_newest, old_newest = newest(items), (newest(base_items) if base_items else None)
    if new_newest and old_newest and new_newest < old_newest - timedelta(hours=48):
        problems.append(f"newest story moved back more than 48h ({old_newest:%Y-%m-%d %H:%M} -> {new_newest:%Y-%m-%d %H:%M})")

    print(f"latest-data.js: {n} items, updated {updated:%Y-%m-%d %H:%M} UTC"
          + (f" (baseline {len(base_items)} items)" if base_items else " (no baseline)"))
    return problems, warnings


def check_research(path, baseline_path):
    problems = []
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
        items = data["items"]
        if not isinstance(items, list):
            raise ValueError("'items' is not a list")
    except (OSError, ValueError, KeyError, json.JSONDecodeError) as e:
        return [f"research-data.json unusable: {e}"]
    if baseline_path and Path(baseline_path).is_file():
        try:
            base = json.loads(Path(baseline_path).read_text(encoding="utf-8"))["items"]
            if len(base) >= 100 and len(items) < RESEARCH_KEEP_RATIO * len(base):
                problems.append(f"research items fell from {len(base)} to {len(items)}")
        except (OSError, ValueError, KeyError, json.JSONDecodeError):
            pass
    print(f"research-data.json: {len(items)} items")
    return problems


def main():
    p = argparse.ArgumentParser()
    p.add_argument("feed")
    p.add_argument("--baseline")
    p.add_argument("--research")
    p.add_argument("--research-baseline")
    a = p.parse_args()

    problems, warnings = check_feed(a.feed, a.baseline)
    if a.research and Path(a.research).is_file():
        problems += check_research(a.research, a.research_baseline)

    for w in sorted(set(warnings))[:10]:
        print(f"warning: {w}")
    if problems:
        print("\nREJECTED - do not publish:")
        for pr in problems:
            print(f"- {pr}")
        return 1
    print("OK: safe to publish.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
