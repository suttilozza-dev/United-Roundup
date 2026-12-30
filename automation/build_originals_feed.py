#!/usr/bin/env python3
"""
Build originals-feed.xml: an RSS 2.0 feed of every article linked from the
UR Originals page (originals.html), with the full article text in
<content:encoded>, so Substack's "Import posts" (or any reader) can take it.

Run from the site folder:  python3 automation/build_originals_feed.py
Re-run it whenever an Original is added, and commit originals-feed.xml with
that article's commit (no extra Netlify deploy).

Needs beautifulsoup4 and lxml.

30 Dec 2026: Substack is now the only paywall and article pages carry only
their opening (see make_teasers.py), so originals-feed.xml was taken off the
site. Don't re-publish a full-text feed: the full articles live on Substack.
"""
import json
import re
import sys
from datetime import datetime, timezone
from email.utils import format_datetime
from pathlib import Path
from xml.sax.saxutils import escape

from bs4 import BeautifulSoup, Comment

SITE = "https://unitedroundup.com"
ROOT = Path(__file__).resolve().parent.parent
FEED_PATH = "originals-feed.xml"
AUTHOR = "Laurie Sutcliffe"

# Decorative brand art inside article bodies (dividers, roundels, flames).
DECORATIVE_IMG = re.compile(r"/assets/img/(brand/|Flame-)", re.I)
DROP_TAGS = ["script", "style", "noscript", "svg", "button", "form", "input",
             "iframe", "template", "link", "meta"]
DROP_CLASSES = ["ur-ad", "ur-embed-placeholder", "originals-divider"]
KEEP_ATTRS = {"a": {"href", "title"}, "img": {"src", "alt", "width", "height"},
              "td": {"colspan", "rowspan"}, "th": {"colspan", "rowspan", "scope"},
              "blockquote": {"cite"}, "ol": {"start"}}


def absolute(url):
    if not url or url.startswith(("http://", "https://", "mailto:", "#")):
        return url
    if url.startswith("//"):
        return "https:" + url
    if url.startswith("/"):
        return SITE + url
    return None  # relative paths are resolved per article below


def article_paths():
    soup = BeautifulSoup((ROOT / "originals.html").read_text(encoding="utf-8"), "lxml")
    seen, paths = set(), []
    for a in soup.find_all("a", href=True):
        href = a["href"].split("#")[0].split("?")[0].lstrip("/")
        if re.fullmatch(r"(briefings|the-big-story|whos-saying-what)/[a-z0-9-]+/", href):
            if href not in seen:
                seen.add(href)
                paths.append(href)
    return paths


def ld_article(soup):
    for tag in soup.find_all("script", type="application/ld+json"):
        try:
            data = json.loads(tag.string or "")
        except ValueError:
            continue
        for item in data if isinstance(data, list) else [data]:
            if isinstance(item, dict) and "Article" in str(item.get("@type", "")):
                return item
    return {}


def clean_body(node, page_url):
    for comment in node.find_all(string=lambda s: isinstance(s, Comment)):
        comment.extract()
    for name in DROP_TAGS:
        for t in node.find_all(name):
            t.decompose()
    for cls in DROP_CLASSES:
        for t in node.select("." + cls):
            t.decompose()
    for img in node.find_all("img"):
        if DECORATIVE_IMG.search(img.get("src", "")):
            img.decompose()
    base = page_url.rsplit("/", 1)[0] + "/"
    for t in node.find_all(True):
        for attr in ("href", "src"):
            if t.has_attr(attr):
                url = absolute(t[attr])
                t[attr] = url if url is not None else base + t[attr]
        allowed = KEEP_ATTRS.get(t.name, set())
        t.attrs = {k: v for k, v in t.attrs.items() if k in allowed}
    for t in node.find_all(["span", "small", "section", "aside", "footer", "div"]):
        if t.name in ("aside", "section", "div") and not t.get_text(strip=True) and not t.find("img"):
            t.decompose()
    for t in node.find_all("span"):
        t.unwrap()
    for fig in node.find_all("figure"):
        if not fig.get_text(strip=True) and not fig.find("img"):
            fig.decompose()
    return node.decode_contents().strip()


def build_item(path):
    page_url = f"{SITE}/{path}"
    soup = BeautifulSoup((ROOT / path / "index.html").read_text(encoding="utf-8"), "lxml")
    ld = ld_article(soup)
    hero = soup.select_one("section.article-hero")
    body = soup.select_one("article.article-body")
    if body is None:
        sys.exit(f"No article body in {path}")

    h1 = hero.find("h1") if hero else None
    title = h1.get_text(" ", strip=True) if h1 else ld.get("headline", "")
    standfirst = hero.select_one(".ur-standfirst") if hero else None
    subhead = hero.select_one("h2.article-subtitle") if hero else None
    description = (standfirst.get_text(" ", strip=True) if standfirst
                   else ld.get("description", ""))

    published = datetime.fromisoformat(ld["datePublished"])
    image = ld.get("image")
    if isinstance(image, list):
        image = image[0] if image else None
    if isinstance(image, dict):
        image = image.get("url")
    image = absolute(image) if image else None

    parts = []
    if image:
        parts.append(f'<p><img src="{escape(image)}" alt="{escape(title)}"></p>')
    if standfirst:
        parts.append(f"<p><em>{escape(description)}</em></p>")
    if subhead:
        parts.append(f"<h3>{escape(subhead.get_text(' ', strip=True))}</h3>")
    parts.append(clean_body(body, page_url))
    parts.append(f'<p><em>First published on <a href="{page_url}">United Roundup</a>.</em></p>')
    content = "\n".join(parts).replace("]]>", "]]]]><![CDATA[>")

    lines = [
        "    <item>",
        f"      <title>{escape(title)}</title>",
        f"      <link>{page_url}</link>",
        f'      <guid isPermaLink="true">{page_url}</guid>',
        f"      <pubDate>{format_datetime(published)}</pubDate>",
        f"      <dc:creator>{escape(AUTHOR)}</dc:creator>",
        f"      <description>{escape(description)}</description>",
    ]
    if image:
        mime = "image/webp" if image.endswith(".webp") else (
            "image/png" if image.endswith(".png") else "image/jpeg")
        lines.append(f'      <enclosure url="{escape(image)}" length="0" type="{mime}"/>')
    lines += [f"      <content:encoded><![CDATA[{content}]]></content:encoded>", "    </item>"]
    return published, "\n".join(lines)


def main():
    items = sorted((build_item(p) for p in article_paths()), key=lambda x: x[0], reverse=True)
    newest = items[0][0] if items else datetime.now(timezone.utc)
    xml = "\n".join([
        '<?xml version="1.0" encoding="UTF-8"?>',
        '<rss version="2.0" xmlns:content="http://purl.org/rss/1.0/modules/content/"'
        ' xmlns:dc="http://purl.org/dc/elements/1.1/" xmlns:atom="http://www.w3.org/2005/Atom">',
        "  <channel>",
        "    <title>United Roundup: UR Originals</title>",
        f"    <link>{SITE}/originals.html</link>",
        f'    <atom:link href="{SITE}/{FEED_PATH}" rel="self" type="application/rss+xml"/>',
        "    <description>Original Manchester United reporting and analysis from United Roundup.</description>",
        "    <language>en-gb</language>",
        f"    <lastBuildDate>{format_datetime(newest)}</lastBuildDate>",
        *[item for _, item in items],
        "  </channel>",
        "</rss>",
        "",
    ])
    (ROOT / FEED_PATH).write_text(xml, encoding="utf-8")
    print(f"Wrote {FEED_PATH} with {len(items)} articles")


if __name__ == "__main__":
    main()
