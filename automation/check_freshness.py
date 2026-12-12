#!/usr/bin/env python3
"""Check that the published United Roundup feed is fresh.

Reads latest-data.js (from the live GitHub Pages URL, or a local file with
--file) and checks two things:

  1. "Last updated" stamp  -> the pipeline itself is still running.
     Stale beyond --max-age-hours (default 2) is a FAILURE.
  2. Newest item's `published` date -> the sources are still producing news.
     Older than --max-item-age-hours (default 12) is a FAILURE too, because
     a pipeline that runs but finds nothing is just as broken for readers.

Exit code 0 = fresh, 1 = stale/broken, 2 = could not fetch or parse.
Prints a short human-readable report (used as the alert issue body in CI).
No third-party packages needed.
"""
import argparse
import json
import re
import sys
import urllib.request
from datetime import datetime, timezone

DEFAULT_URL = "https://suttilozza-dev.github.io/United-Roundup/latest-data.js"


def parse_ts(value):
    dt = datetime.fromisoformat(value.strip())
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def load_text(args):
    if args.file:
        with open(args.file, encoding="utf-8") as f:
            return f.read()
    req = urllib.request.Request(
        f"{args.url}?t={int(datetime.now().timestamp())}",  # bypass CDN cache
        headers={"User-Agent": "ur-freshness-check", "Cache-Control": "no-cache"},
    )
    with urllib.request.urlopen(req, timeout=30) as resp:
        return resp.read().decode("utf-8")


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--url", default=DEFAULT_URL)
    p.add_argument("--file", help="check a local latest-data.js instead of the live URL")
    p.add_argument("--max-age-hours", type=float, default=2.0)
    p.add_argument("--max-item-age-hours", type=float, default=12.0)
    args = p.parse_args()

    try:
        text = load_text(args)
    except Exception as e:  # network error, 404, etc.
        print(f"CANNOT FETCH feed: {e}")
        return 2

    # Prefer the LATEST_UPDATED constant, fall back to the header comment.
    m = re.search(r'LATEST_UPDATED\s*=\s*"([^"]+)"', text) or re.search(r"Last updated:\s*(\S+)", text)
    arr = re.search(r"LATEST_ITEMS\s*=\s*(\[.*?\n\]);", text, re.S)
    if not m or not arr:
        print("CANNOT PARSE feed: missing 'Last updated' stamp or LATEST_ITEMS array.")
        return 2
    try:
        items = json.loads(arr.group(1))
        updated = parse_ts(m.group(1))
    except Exception as e:
        print(f"CANNOT PARSE feed: {e}")
        return 2

    now = datetime.now(timezone.utc)
    age_h = (now - updated).total_seconds() / 3600
    problems = []
    lines = [f"Feed last updated: {updated:%Y-%m-%d %H:%M} UTC ({age_h:.1f}h ago, limit {args.max_age_hours:g}h)"]

    if age_h > args.max_age_hours:
        problems.append(
            f"Pipeline looks stalled: feed is {age_h:.1f}h old (limit {args.max_age_hours:g}h). "
            "Check the 'Update Latest news feed' workflow runs and the 'next-run' chain."
        )

    dates = []
    for it in items:
        try:
            dates.append(parse_ts(it["published"]))
        except Exception:
            pass
    if not items or not dates:
        problems.append("Feed contains no dated items.")
    else:
        newest = max(dates)
        item_age_h = (now - newest).total_seconds() / 3600
        lines.append(
            f"Newest item: {newest:%Y-%m-%d %H:%M} UTC ({item_age_h:.1f}h ago, "
            f"limit {args.max_item_age_hours:g}h), {len(items)} items total"
        )
        if item_age_h > args.max_item_age_hours:
            problems.append(
                f"No new stories for {item_age_h:.1f}h (limit {args.max_item_age_hours:g}h). "
                "Pipeline may be running but sources/Inoreader feeds are dead or empty."
            )

    print("\n".join(lines))
    if problems:
        print("\nPROBLEMS:\n- " + "\n- ".join(problems))
        return 1
    print("\nOK: feed is fresh.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
