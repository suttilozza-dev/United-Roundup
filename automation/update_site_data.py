#!/usr/bin/env python3
"""
Builds the homepage data feed from Laurie's Inoreader Pro output feeds
(JSON Feed format) and writes:

  assets/latest-data.js          LATEST_ITEMS / LATEST_UPDATED, read by index.html
                                 (wire items + the newest videos)
  automation/research-data.json  rolling 8-day file (max 3,000 items) built from the
                                 "United Roundup" tag (all feeds), for the research tasks

Inoreader refreshes these feeds every 30 minutes and sends no CORS header, so
they are fetched here (server-side, in the GitHub Action) and republished on
GitHub Pages. Nothing here touches Netlify.

If a feed cannot be fetched, the previous published items of that kind are
kept (and LATEST_UPDATED is left alone if nothing could be refreshed), so the
page's "last checked" time stays honest.
"""
import html
import json
import re
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import urlparse

HERE = Path(__file__).parent
SITE_DATA_PATH = HERE.parent / "assets" / "latest-data.js"
RESEARCH_PATH = HERE / "research-data.json"

BASE = "https://www.inoreader.com/stream/user/1004339620/tag/"
WIRE_URL = BASE + "UR%20Wire/view/json?n=200"
VIDEO_URL = BASE + "UR%20Video/view/json?n=60"
RESEARCH_URL = BASE + "United%20Roundup/view/json?n=100"  # merged into an 8-day rolling file each run

MAX_WIRE = 100         # wire items kept in latest-data.js (n=200 fetched: Google News items are many and recent)
MAX_VIDEOS = 9         # videos kept for "Latest video & podcast coverage"
MAX_PER_CHANNEL = 2    # so one busy channel cannot fill the whole video row

# Direct-feed hosts -> outlet names as written on the Sources page.
# None means "drop" (RedCafe is no longer a wire source).
HOST_SOURCES = {
    "skysports.com": "Sky Sports",
    "bbc.co.uk": "BBC Sport",
    "bbc.com": "BBC Sport",
    "theguardian.com": "The Guardian",
    "manchestereveningnews.co.uk": "Manchester Evening News",
    "independent.co.uk": "The Independent",
    "dailymail.co.uk": "Daily Mail",
    "manutd.com": "Manchester United",
    "strettynews.com": "Stretty News",
    "republikofmancunia.com": "Republik of Mancunia",
    "unitedinfocus.com": "United In Focus",
    "stretfordpaddock.com": "Stretford Paddock",
    "talksport.com": "talkSPORT",
    "theathletic.com": "The Athletic",
    "nytimes.com": "The Athletic",
    "telegraph.co.uk": "The Telegraph",
    "thetimes.co.uk": "The Times",
    "thetimes.com": "The Times",
    "reuters.com": "Reuters",
    "espn.com": "ESPN",
    "espn.co.uk": "ESPN",
    "themill.com": "The Mill",
    "dailymail.com": "Daily Mail",
    "therepublikofmancunia.com": "Republik of Mancunia",
    "utdreport.co.uk": "UTD Report",
    "roundtable.io": "Roundtable",
    "redcafe.net": None,
}

# Outlet text at the end of a Google News title (" - The Sun") -> outlet name.
# Longest suffixes first so "The Athletic - The New York Times" wins.
GOOGLE_SUFFIXES = {
    "the athletic - the new york times": "The Athletic",
    "the athletic": "The Athletic",
    "the new york times": "The New York Times",
    "the times": "The Times",
    "the sunday times": "The Times",
    "the telegraph": "The Telegraph",
    "the sun": "The Sun",
    "espn": "ESPN",
    "reuters": "Reuters",
    "talksport": "talkSPORT",
    "the mill": "The Mill",
    "the mill football": "The Mill",
}

# Laurie's rule (8 Dec 2026): the wire and the video row show Manchester United
# content only. The one exception is the Manchester City charges story (the
# Premier League case: hearing, verdict, sanctions, appeals). Nothing else about
# City, and nothing about any other club.
# Broad outlets and general football channels cover every club, so their items
# are kept only when the HEADLINE is about United (or the City charges); a
# passing mention in the summary is not enough.
# Club and United-only outlets/channels skip this check.
UNITED_ONLY = {
    "Manchester United", "Stretty News", "Republik of Mancunia",
    "United In Focus", "Stretford Paddock", "The Mill",
    "UTD Report", "Roundtable",
}
UNITED_ONLY_CHANNELS = {  # YouTube/podcast channels that only cover United (lower case)
    "manchester united", "talksport man utd", "reddevilslatest", "the united stand",
    "united view", "unitedviewtv", "stephen howson", "webby & o'neill", "stretford paddock",
}
UNITED_KEYWORDS = re.compile(
    r"manchester united|man utd|man united|old trafford|carrington|red devils|pochettino"
    r"|mauricio|\bpoch\b|glazers?\b|ratcliffe|ineos|berrada|cantona",
    re.IGNORECASE,
)
CITY = re.compile(r"\b(?:man city|manchester city)\b", re.IGNORECASE)
CITY_CHARGES = re.compile(
    r"charge|\b115\b|\b130\b|commission|hearing|verdict|sanction|points? deduction|appeal",
    re.IGNORECASE,
)
# Not news: job adverts and match data pages.
NOT_NEWS = re.compile(
    r"box score|final score|game analysis|match stats|\bhead chef\b|hospitality manchester united|\bvacanc(?:y|ies)\b|\bjob vacancy\b",
    re.IGNORECASE,
)


def is_city_charges(title: str) -> bool:
    return bool(CITY.search(title) and CITY_CHARGES.search(title))


def headline_ok(title: str) -> bool:
    """A general outlet's or channel's item: keep only if the headline is about
    United, or about the Manchester City charges."""
    return bool(UNITED_KEYWORDS.search(title)) or is_city_charges(title)


# Same keyword rules as classify.py's classify_dry_run(), in the same order.
CATEGORY_RULES = [
    ("transfers", ["transfer", "signing", "loan", "£", "fee", "bid", "deal"]),
    ("team", ["injury", "injured", "fitness", "out for", "return to training", "sidelined"]),
    ("academy", ["academy", "u21", "u18", "youth", "women's"]),
    ("interviews", ["press conference", "interview", "carrick said", "asked about"]),
    ("club", ["statement", "ownership", "club has", "announced"]),
]


def fetch_json(url: str, tries: int = 3) -> dict | None:
    req = urllib.request.Request(url, headers={"User-Agent": "UnitedRoundupBot/1.0 (+https://unitedroundup.com)"})
    for attempt in range(tries):
        try:
            with urllib.request.urlopen(req, timeout=30) as resp:
                return json.loads(resp.read().decode("utf-8"))
        except (urllib.error.URLError, TimeoutError, ValueError) as exc:
            print(f"fetch failed ({attempt + 1}/{tries}): {url} -> {exc}", file=sys.stderr)
            time.sleep(3 * (attempt + 1))
    return None


def strip_html(text: str) -> str:
    return html.unescape(re.sub(r"<[^>]+>", " ", text or "")).strip()


def iso(raw: str) -> str:
    """UTC ISO time, or "" if the feed gave no usable date (date_for() then
    dates the item by when we first saw it and marks it as such)."""
    try:
        return datetime.fromisoformat(raw).astimezone(timezone.utc).isoformat()
    except (ValueError, TypeError):
        return ""


# --- Keeping the wire in true time order -------------------------------------
# Inoreader's output feeds give each article the time Inoreader picked it up,
# not the time the outlet published it. Google News in particular keeps
# re-surfacing older articles, which then arrive stamped "now". Three guards:
#   1. first seen: an article (same url, or same outlet + headline) keeps the
#      earliest time we have ever recorded for it (from the 8-day research
#      file and the last published wire), so a re-crawl can't bump it up;
#   2. url date: where the link itself carries a date (/2026/12/08/), an older
#      url date wins;
#   3. maximum age: nothing older than WIRE_MAX_AGE_DAYS goes on the wire.
WIRE_MAX_AGE_DAYS = 7
FIRST_SEEN: dict = {}  # url or (source, norm title) -> earliest ISO time


def remember(key, published: str) -> None:
    if published and (key not in FIRST_SEEN or published < FIRST_SEEN[key]):
        FIRST_SEEN[key] = published


def load_first_seen(previous_items: list[dict]) -> None:
    records = list(previous_items)
    try:
        records += json.loads(RESEARCH_PATH.read_text(encoding="utf-8")).get("items", [])
    except (OSError, ValueError):
        pass
    for r in records:
        published = r.get("published", "")
        if r.get("url"):
            remember(r["url"], published)
        if r.get("title") and r.get("source"):
            remember((r["source"], norm_title(r["title"])), published)


URL_DATE = re.compile(r"/(20\d\d)[/-](0[1-9]|1[0-2])[/-](0[1-9]|[12]\d|3[01])(?:/|-|$)")


def url_date(url: str) -> str:
    m = URL_DATE.search(url)
    if not m:
        return ""
    try:
        return datetime(int(m.group(1)), int(m.group(2)), int(m.group(3)), 12, tzinfo=timezone.utc).isoformat()
    except ValueError:
        return ""


def true_published(item: dict) -> str:
    """The earliest credible time for an item (see the guards above)."""
    candidates = [item["published"],
                  FIRST_SEEN.get(item["url"], ""),
                  FIRST_SEEN.get((item["source"], norm_title(item["title"])), "")]
    from_url = url_date(item["url"])
    # A url date is a day, not a time: only use it when it is clearly older.
    if from_url and item["published"] and \
            datetime.fromisoformat(from_url) < datetime.fromisoformat(item["published"]) - timedelta(days=1):
        candidates.append(from_url)
    return min(c for c in candidates if c) if any(candidates) else ""


def date_for(raw: str, url: str, source: str, title: str) -> tuple[str, str]:
    """(published, date_note). An item whose feed gives no usable date is not
    dropped: it is dated by when this script first saw it (kept between runs in
    the research file and the published wire) and marked date_note="first_seen"
    so the page and the research tasks know the time is ours, not the outlet's."""
    published = iso(raw)
    if published:
        return published, ""
    seen = FIRST_SEEN.get(url) or FIRST_SEEN.get((source, norm_title(title)))
    return seen or datetime.now(timezone.utc).isoformat(), "first_seen"


def too_old(published: str) -> bool:
    cutoff = datetime.now(timezone.utc) - timedelta(days=WIRE_MAX_AGE_DAYS)
    return not published or datetime.fromisoformat(published) < cutoff


def host_of(url: str) -> str:
    host = urlparse(url).netloc.lower()
    return host[4:] if host.startswith("www.") else host


def source_for_host(host: str) -> str | None:
    """Outlet name for a host, or None to drop. Unknown hosts keep the bare host."""
    for known, name in HOST_SOURCES.items():
        if host == known or host.endswith("." + known):
            return name
    return host or "Unknown"


def split_google_title(title: str) -> tuple[str, str | None]:
    """'Headline - The Sun' -> ('Headline', 'The Sun')."""
    lowered = title.lower()
    for suffix in sorted(GOOGLE_SUFFIXES, key=len, reverse=True):
        if lowered.endswith(" - " + suffix):
            return title[: -(len(suffix) + 3)].rstrip(), GOOGLE_SUFFIXES[suffix]
    head, sep, tail = title.rpartition(" - ")
    if sep and 0 < len(tail) <= 40:
        return head.rstrip(), tail.strip()
    return title, None


def parse_item(entry: dict) -> dict | None:
    """Normalise one JSON Feed entry to {title, source, published, url, image}."""
    url = entry.get("url") or ""
    title = html.unescape((entry.get("title") or "").strip())
    if not url.startswith("https://") or not title:
        return None
    host = host_of(url)
    if host == "news.google.com":
        title, source = split_google_title(title)
        source = source or "Google News"
    elif host in ("bsky.app", "bsky.social", "youtube.com", "youtu.be", "m.youtube.com"):
        authors = entry.get("authors") or []
        source = (authors[0].get("name") if authors else None) or host
    else:
        source = source_for_host(host)
    if source is None:
        return None
    image = ""
    for att in entry.get("attachments") or []:
        u = html.unescape(att.get("url") or "")
        if u.startswith("https://") and (att.get("mime_type", "").startswith("image/") or
                                         "image" in (att.get("mime_type") or "")):
            image = u
            break
    published, date_note = date_for(entry.get("date_published", ""), url, source, title)
    return {
        "title": title,
        "source": source,
        "published": published,
        "date_note": date_note,
        "url": url,
        "image": image,
        "text": strip_html(entry.get("content_html", ""))[:400],
    }


def categorise(item: dict) -> str:
    if is_city_charges(item["title"]):
        return "club"
    text = (item["title"] + " " + item["text"]).lower()
    for category, keywords in CATEGORY_RULES:
        if any(k in text for k in keywords):
            return category
    return "club"


def norm_title(title: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", title.lower()).strip()


def build_wire(feed: dict) -> list[dict]:
    seen_titles, out = set(), []
    for entry in feed.get("items", []):
        item = parse_item(entry)
        if not item:
            continue
        if NOT_NEWS.search(item["title"]):
            continue
        if item["source"] not in UNITED_ONLY and not headline_ok(item["title"]):
            continue
        key = (item["source"], norm_title(item["title"]))
        if key in seen_titles:
            continue
        item["published"] = true_published(item)
        if item["published"] and item["published"] == url_date(item["url"]):
            item["date_note"] = "url_date"  # day from the link; time of day unknown
        if too_old(item["published"]):
            continue
        seen_titles.add(key)
        out.append(item)
    out.sort(key=lambda x: x["published"], reverse=True)
    return out[:MAX_WIRE]


def youtube_id(url: str) -> str:
    m = re.search(r"(?:youtube\.com/(?:watch\?(?:.*&)?v=|shorts/|embed/|live/)|youtu\.be/)([\w-]{11})", url)
    return m.group(1) if m else ""


def build_videos(feed: dict) -> list[dict]:
    candidates = []
    for entry in feed.get("items", []):
        url = entry.get("url") or ""
        vid = youtube_id(url)
        title = html.unescape((entry.get("title") or "").strip())
        authors = entry.get("authors") or []
        channel = (authors[0].get("name") if authors else "") or "YouTube"
        if channel.lower().startswith("manchester united"):
            channel = "Manchester United"
        if not vid or not title:
            continue
        if NOT_NEWS.search(title):
            continue
        if html.unescape(channel).strip().lower() not in UNITED_ONLY_CHANNELS and not headline_ok(title):
            continue
        published, date_note = date_for(entry.get("date_published", ""), url, channel, title)
        item = {"title": title, "source": channel, "url": url,
                "published": published, "date_note": date_note}
        item["published"] = true_published(item)
        if too_old(item["published"]):
            continue
        candidates.append({
            **item,
            "image": f"https://i.ytimg.com/vi/{vid}/hqdefault.jpg",
            "type": "video",
            "category": "videos",
        })
    candidates.sort(key=lambda x: x["published"], reverse=True)
    out, per_channel = [], {}
    for item in candidates:
        if per_channel.get(item["source"], 0) >= MAX_PER_CHANNEL:
            continue
        per_channel[item["source"]] = per_channel.get(item["source"], 0) + 1
        out.append(item)
        if len(out) >= MAX_VIDEOS:
            break
    return out


RESEARCH_DAYS = 8
RESEARCH_CAP = 3000
BSKY_NAMES = {  # Bluesky handle -> journalist (others fall back to the handle)
    "david-ornstein.bsky.social": "David Ornstein",
}


def research_item(entry: dict) -> dict | None:
    """One research record. Inoreader's JSON has no feed-name field, so `feed`
    is the outlet / channel / Bluesky account name worked out from the item."""
    url = entry.get("url") or ""
    tags = entry.get("tags") or []
    if "bsky.app" in url:
        m = re.search(r"/profile/([^/]+)", url)
        handle = m.group(1) if m else "bluesky"
        name = BSKY_NAMES.get(handle, handle)
        title = html.unescape((entry.get("title") or "").strip())
        if not title or not url.startswith("https://"):
            return None
        source, kind = name, "bluesky"
    else:
        item = parse_item(entry)
        if not item:
            return None
        title, source = item["title"], item["source"]
        kind = "video" if "UR Video" in tags or "youtube.com" in url or "youtu.be" in url else "wire"
    summary = re.sub(r"\s+", " ", strip_html(entry.get("content_html", "")))[:300].strip()
    published, date_note = date_for(entry.get("date_published", ""), url, source, title)
    return {"title": title, "source": source, "published": published, "date_note": date_note,
            "url": url, "summary": summary, "kind": kind, "feed": source}


def build_research(feed: dict) -> list[dict]:
    """Merge this run's items into the existing file (restored from GitHub
    Pages by the workflow): de-duplicate by url, keep 8 days, newest first,
    at most 3,000."""
    merged = {}
    try:
        for old in json.loads(RESEARCH_PATH.read_text(encoding="utf-8")).get("items", []):
            merged[old["url"]] = old
    except (OSError, ValueError, KeyError):
        pass
    for entry in feed.get("items", []):
        rec = research_item(entry)
        if rec:
            old = merged.get(rec["url"])
            if old and old.get("published") and old["published"] < rec["published"]:
                rec["published"] = old["published"]  # a re-crawl keeps the first time seen
            merged[rec["url"]] = rec
    cutoff = (datetime.now(timezone.utc) - timedelta(days=RESEARCH_DAYS)).isoformat()
    items = [r for r in merged.values() if r["published"] >= cutoff]
    items.sort(key=lambda x: x["published"], reverse=True)
    return items[:RESEARCH_CAP]


def load_previous() -> tuple[list[dict], str]:
    try:
        text = SITE_DATA_PATH.read_text(encoding="utf-8")
        start = text.index("const LATEST_ITEMS = ") + len("const LATEST_ITEMS = ")
        end = text.index(";\nconst LATEST_UPDATED")
        updated = re.search(r'const LATEST_UPDATED = "([^"]+)"', text)
        return json.loads(text[start:end]), (updated.group(1) if updated else "")
    except (OSError, ValueError):
        return [], ""


def main():
    previous, previous_updated = load_previous()
    load_first_seen(previous)
    wire_feed = fetch_json(WIRE_URL)
    video_feed = fetch_json(VIDEO_URL)
    research_feed = fetch_json(RESEARCH_URL)

    if wire_feed is None and video_feed is None:
        print("Neither the wire nor the video feed could be fetched; leaving the published data as it is.",
              file=sys.stderr)
        sys.exit(1)

    wire = build_wire(wire_feed) if wire_feed is not None else \
        [p for p in previous if p.get("type") != "video"]
    videos = build_videos(video_feed) if video_feed is not None else \
        [p for p in previous if p.get("type") == "video"]

    out_items = []
    for it in wire:
        if "text" in it:
            it = {**it, "type": "article", "category": categorise(it)}
            it.pop("text")
        out_items.append(it)
    out_items += videos
    # Stable ids (position-free) so an item keeps its id between runs.
    import hashlib
    for it in out_items:
        it["id"] = "item-" + hashlib.md5(it["url"].encode("utf-8")).hexdigest()[:8]
    out_items = [{k: it.get(k, "") for k in ("id", "title", "source", "category", "published", "date_note", "url", "type", "image")}
                 for it in out_items]
    out_items.sort(key=lambda x: x["published"], reverse=True)

    if wire_feed is None or video_feed is None:
        print("Warning: one feed failed; its previous items were kept.", file=sys.stderr)
    updated_iso = datetime.now(timezone.utc).isoformat()
    js_content = (
        "// Auto-generated by automation/update_site_data.py from Inoreader -- do not edit by hand.\n"
        f"// Last updated: {updated_iso}\n"
        "const LATEST_ITEMS = " + json.dumps(out_items, indent=2, ensure_ascii=False) + ";\n"
        f"const LATEST_UPDATED = \"{updated_iso}\";\n"
    )
    SITE_DATA_PATH.write_text(js_content, encoding="utf-8")
    print(f"Wrote {len(wire)} wire + {len(videos)} video items -> {SITE_DATA_PATH}")

    if research_feed is not None:
        research = build_research(research_feed)
        RESEARCH_PATH.write_text(json.dumps({"updated": updated_iso, "items": research},
                                            indent=1, ensure_ascii=False), encoding="utf-8")
        print(f"Wrote {len(research)} research items -> {RESEARCH_PATH}")
    else:
        print("Research feed unavailable; research-data.json not written.", file=sys.stderr)


if __name__ == "__main__":
    main()
