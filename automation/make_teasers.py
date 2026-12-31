#!/usr/bin/env python3
"""
Cut UR Originals article pages down to their free opening, with a
"Read the rest on Substack" box. Substack is the only paywall: the full
article lives there for paid subscribers, the site carries the opening.

Run from the site folder:
    python3 automation/make_teasers.py            # every article page
    python3 automation/make_teasers.py briefings/some-slug/index.html

What stays in the article body:
  - an editor's note (p.article-note), the lead (p.article-lead) and a
    dateline (p.ur-dateline), if present
  - then up to EXTRA_PARAS plain paragraphs, stopping at the first heading,
    label box, table, list or other block
Embeds, figures, source lists and everything after that are removed.
Citation links like [1] are taken out of the kept paragraphs, because the
source list they point to is now on Substack.

Each Substack link comes from automation/substack_links.json
({"briefings/slug/": "https://unitedroundup.substack.com/p/..."}). An article
with no entry links to the Substack home page until one is added; re-running
the script on an already-cut page only updates the link.

The full text is NOT kept on the site (anything in this repo is public on
Netlify). It is in git history, the Markdown archive and on Substack.

Needs beautifulsoup4 and lxml.
"""
import json
import re
import sys
from pathlib import Path

from bs4 import BeautifulSoup, Comment

ROOT = Path(__file__).resolve().parent.parent
LINKS = Path(__file__).resolve().parent / "substack_links.json"
SUBSTACK_HOME = "https://unitedroundup.substack.com/"
EXTRA_PARAS = 2
MARKER = "ur-teaser"
KEEP_FIRST = {"article-note", "article-lead", "ur-dateline"}

BOX = """<aside class="ur-paywall" data-ur-teaser>
  <p class="eyebrow">UNITED ROUNDUP ON SUBSTACK</p>
  <h2>The rest of this article is for paid subscribers</h2>
  <p>The full article is on Substack for paid subscribers. Subscribe there to read it, along with every new United Roundup piece.</p>
  <a class="ur-paywall-link" href="{url}">Read the rest on Substack</a>
</aside>"""


def classes(tag):
    return set(tag.get("class") or [])


OPEN = '<article class="article-body">'
CLOSE = "</article>"


def splice(html, inner):
    """Replace only the article body's contents, leaving the rest byte-for-byte."""
    start = html.index(OPEN) + len(OPEN)
    end = html.index(CLOSE, start)
    return html[:start] + inner + html[end:]


def cut(path, url):
    html = path.read_text(encoding="utf-8")
    if OPEN not in html:
        return "skipped (no article body)"
    start = html.index(OPEN)
    soup = BeautifulSoup(html[start:html.index(CLOSE, start) + len(CLOSE)], "html.parser")
    body = soup.find("article", class_="article-body")

    box = body.find("aside", attrs={"data-ur-teaser": True})
    if box is not None:  # already cut: refresh the link only
        a = box.find("a", class_="ur-paywall-link")
        if a.get("href") == url:
            return "unchanged"
        # Swap only the href text, so nothing else on the page is rewritten.
        old = f'class="ur-paywall-link" href="{a.get("href")}"'
        if html.count(old) != 1:
            return "skipped (paywall link not found once)"
        path.write_text(html.replace(old, f'class="ur-paywall-link" href="{url}"'), encoding="utf-8")
        return "link updated"

    kept, extra, stop = [], 0, False
    for child in list(body.children):
        if isinstance(child, Comment) or not getattr(child, "name", None):
            if not stop and str(child).strip() == "":
                continue
            child.extract()
            continue
        if not stop:
            if child.name == "p" and classes(child) & KEEP_FIRST:
                kept.append(child)
                continue
            if child.name == "p" and not classes(child) and extra < EXTRA_PARAS:
                kept.append(child)
                extra += 1
                continue
            if child.name in ("figure", "hr") or "ur-ad" in classes(child):
                child.decompose()  # skip embeds and ads in the opening
                continue
            stop = True
        child.decompose()

    for p in kept:
        for a in p.find_all("a", class_="cite"):
            a.decompose()
        for a in p.find_all("a", href=re.compile(r"^#")):
            a.unwrap()

    body.clear()
    body.append("\n  ")
    body.append(Comment(f" {MARKER}: opening only, full article on Substack "))
    for p in kept:
        body.append("\n  ")
        body.append(p)
    body.append("\n  ")
    body.append(BeautifulSoup(BOX.format(url=url), "html.parser"))
    body.append("\n")
    path.write_text(splice(html, body.decode_contents()), encoding="utf-8")
    return f"cut to {len(kept)} paragraph(s)"


def main(args):
    links = json.loads(LINKS.read_text(encoding="utf-8")) if LINKS.exists() else {}
    paths = [Path(a) for a in args] or sorted(
        p.relative_to(ROOT) for p in ROOT.glob("*/*/index.html")
        if p.parts[-3] in ("briefings", "whos-saying-what", "the-big-story"))
    for rel in paths:
        key = str(rel.parent).rstrip("/") + "/"
        url = links.get(key) or SUBSTACK_HOME
        print(f"{key}: {cut(ROOT / rel, url)} -> {url}")


if __name__ == "__main__":
    main(sys.argv[1:])
