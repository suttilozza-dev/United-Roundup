# United Roundup — technical architecture

Moved out of CLAUDE.md so the house rules stay short. This file lives in `automation/`, so editing it never triggers a Netlify deploy. CLAUDE.md still governs editorial rules, the publishing checklist, images and privacy.

## What this is

United Roundup — a Manchester United fan news website. Plain static HTML/CSS/JS, no build tools, no framework, no server required. A Python pipeline (`automation/`) runs daily via GitHub Actions to pull news from RSS/YouTube/Google News sources, classify it with the Claude API, and regenerate the homepage's data feed. Deploys via Netlify (deploy preview on every PR, presumably auto-deploy on `main`).

## Commands

**Run the site locally:**
```bash
python3 -m http.server 8000
```
Then visit `http://localhost:8000`. Opening HTML files directly also mostly works, but a server is needed for the nav/footer includes (`fetch()` calls) to resolve.

**Sanity-check a Python file after editing:**
```bash
python3 -m py_compile automation/<file>.py
```
No test suite exists for `automation/`. The closest thing to a test run is:
```bash
cd automation
python3 validate_sources.py      # checks each source URL/feed actually works
python3 fetch_sources.py         # pulls real current headlines into raw_items.json
python3 classify.py --dry-run    # free, keyword-based classification (no API key needed)
python3 update_site_data.py      # writes classified_items.json into assets/latest-data.js
```
Only run `classify.py` without `--dry-run` (the real Claude API path) if `ANTHROPIC_API_KEY` is set — it's the only step in the pipeline that costs money.

**No build/lint step** for the HTML/CSS/JS — there's nothing to compile, and no linter configured.

## Architecture

### Front-end: shared partials via client-side includes

Every top-level page and nested article page (`briefings/*/index.html`, `whos-saying-what/*/index.html`) shares the same nav and footer, but there's no build step to template them. Instead:
- The canonical markup lives in `assets/partials/nav.html` and `assets/partials/footer.html`, with every internal link written **root-relative** (`/about.html`, not `about.html`) so the same partial works unmodified at any page depth.
- Each page has `<div data-include="nav"></div>` / `<div data-include="footer"></div>` placeholders plus `<script src="/assets/includes.js" defer></script>`.
- `assets/includes.js` fetches each partial and swaps it into the placeholder via `outerHTML`, then fires a `partials:ready` event on `document` once all placeholders on the page have resolved.
- Anything that depends on the nav/footer existing (e.g. the mobile menu toggle in `assets/main.js`) must wire up on `partials:ready`, not just `DOMContentLoaded` — the header doesn't exist in the DOM yet at `DOMContentLoaded` time.
- **To add a new shared partial:** drop root-relative markup into `assets/partials/<name>.html`, add a matching `data-include` placeholder, done. No build step.
- `press-room-watch.html` is the one exception — it has its own standalone `prw-header`/`prw-footer` and never used the shared partials.

### Homepage-only header behavior

`index.html`'s `<body>` carries a `class="home"` that nothing else has. It gates CSS in `assets/extra.css` that hides the UR nameplate while the hero banner is on screen and slides it in (as a "back to top" button) once the banner scrolls out of view, via an `IntersectionObserver` in `assets/main.js` that adds `.past-banner` to `<body>`. Don't drop that class when editing the homepage. The X/Facebook/Instagram/Substack icons and the "Support United Roundup" (Kit) button live at the end of the nav bar on every page (`.nav-extras` in `nav.html`); because of them the nav folds into the menu button below 1240px (see the "Top nav bar" block in `extra.css`), not style.css's 900px.

### Cookie consent and third-party scripts

Consent is collected by **CookieYes** (free plan, a Google-certified CMP, banner set to Worldwide). Its dashboard is where the banner wording, the cookie lists per category and the Google Consent Mode setting live; CookieYes only runs on the domain registered in its account, so the banner does not appear on `localhost` or Netlify deploy previews (and nothing from Google loads there either).

`assets/cookie-consent.js` (loaded by every page) is the only place third-party scripts are switched on. It queues a Google Consent Mode default of "denied", injects the CookieYes script, and listens for the `cookieyes_banner_load` and `cookieyes_consent_update` events. Nothing loads until the visitor has actively chosen, and each tool needs its own category:

- `analytics` -> GA4 (`G-81QGG9136Z`).
- `advertisement` -> the Google Ads tag (`AW-18489674283`), AdSense (`assets/ads.js`, which is never in a page's `<script>` tags) embedded X posts (`widgets.js`), embedded Bluesky posts (`embed.bsky.app/static/embed.js`, from `blockquote.bluesky-embed` markup with the post's DID and CID, which Bluesky's oEmbed endpoint returns) and embedded YouTube videos (a `figure.ur-embed--video[data-youtube="ID"]` gets a youtube-nocookie.com iframe added by `cookie-consent.js` after consent).
- `functional` -> nothing at present. (Until 31 Dec 2026 it loaded Kit's checkout behind the "Support United Roundup" button; that button now goes to `/support.html`, which only links to Substack and Buy Me a Coffee.)

GA4 and the Ads tag share one `gtag.js` request (loaded with the AW id once either category is accepted) and one `gtag`. The Consent Mode signals are updated from the categories on every change, including withdrawal. A click on any `a[href^="https://unitedroundup.substack.com/subscribe"]` link (the newsletter is on Substack since 31 Dec 2026; it was Kit before) sends `gtag('event', 'newsletter_click')` (needs analytics or advertisement consent) and, with advertisement consent, the Google Ads conversion `AW-18489674283/PsRJCMSquK0dEKuUyPBE` (action "Newsletter click", a secondary action that counts the click-through to Kit, not a confirmed sign-up). A second conversion, `AW-18489674283/UnN5CJ226K8dEKuUyPBE` (action "Sign-up"), fires once per page view on `/subscribed.html` (noindex, not in the sitemap) with advertisement consent. That page must be set as Kit's after-confirmation redirect (Kit form or landing page settings); it is the only confirmed sign-up signal. Rejecting after accepting does not unload scripts that already ran; a reload does.

**Rules when editing:** never add a Google, X, Kit or other third-party script to a page's `<head>` or to a partial; add it to `cookie-consent.js` under the right category. Keep `privacy.html` and the CookieYes cookie lists in step with what is actually loaded. CookieYes's "Check GCM status" reports "Default consent not set" because we deliberately load no Google tag before consent; Google's own consent state (`google_tag_data.ics`) shows the default and update correctly after Accept. IAB TCF is not on the free plan, so UK/EEA AdSense ads are expected to be limited.

### Homepage sections built from the data feed

`assets/home-latest.js` fills the news wire and **"Latest video & podcast coverage"** (`#videos .video-grid`, up to nine videos, at most two per channel, marked OFFICIAL or FAN CHANNEL) from `LATEST_ITEMS`, using each item's `image` thumbnail. The hand-written video cards in `index.html` are only a fallback. The Weekly Roundup and Who's Saying What cards (`.feature-pair`) are hand-edited: update them in `index.html` when a new edition/analysis is published; they are the editor's pick at the top of the page (there is no automatic "Top story" card any more).

- **Wire labels.** Each wire item carries a label for who published it: **Confirmed** for the club (`CLUB_SOURCES`), **Reported** for a listed newsroom (`NATIONAL_REGIONAL_OUTLETS`), **Independent** for everything else (blogs, fanzines, forums, YouTube). Add an outlet to `NATIONAL_REGIONAL_OUTLETS` to have it labelled Reported. Attributed and Speculation are used claim by claim inside our own articles only. The wire's big lead slot only goes to a newsroom story or a real club announcement.
- **Academy.** There is no separate academy section: the nav's `/#academy` link opens the wire with the Youth & academy filter on.
- **Phones.** The wire list is not a scroll box below 900px; it shows 12 stories and a "Show all" button.

### Generated files — never hand-edit

- `assets/latest-data.js` — generated by the automation pipeline (`update_site_data.py`). The live copy is published hourly to GitHub Pages (https://suttilozza-dev.github.io/United-Roundup/latest-data.js), which is what `index.html` loads; the copy in the repo is only a fallback and is no longer updated by the bot. Don't hand-edit either.
- Every conference in `automation/press_room_conferences.json` carries a `manager` (Carrick, Pochettino or a named caretaker). The page's main live count, hero and homepage promo are Pochettino's (counted from 20 Nov 2026); a "2026-27 season, all managers" section shows club-level topics only; "Michael Carrick: final record" is a closed section further down. `rebuild_press_room.py` builds all three; `build_press_room_pages.py` publishes them to GitHub Pages.
- `assets/press-room-data.js` and `press-room-watch.html`'s data sections — generated from `automation/press_room_conferences.json` + `automation/press_room_response_counts.json`. New conferences are added with `automation/add_press_conference.py <draft.json>` (validates tags/framings, refuses duplicates, updates the two JSON files and `assets/press-room-data.js` only). Don't hand-edit the output.
- `assets/style.css` — a minified Tailwind v4 build artifact, not hand-written source. Custom styles go in `assets/extra.css`.

### The automation pipeline

Since 1 Dec 2026 the wire and videos come from Laurie's Inoreader Pro output feeds (JSON Feed), not from the individual publisher feeds. `.github/workflows/source-tracking.yml` runs `7,37 * * * *` UTC (every 30 minutes, which matches Inoreader's own refresh; GitHub's scheduler is unreliable, with gaps of 8-17 hours seen on 30 Nov-1 Dec, so the cron is only a backup: each run ends with the `next-run` job, which waits 25 minutes and starts the next run with the built-in token, no secret. A newer run cancels an older waiting job, so there is only ever one chain), on manual dispatch, and on Press Room data pushes:
1. Restores the last published `latest-data.js` from GitHub Pages (kept if Inoreader is unreachable).
2. `update_site_data.py` fetches three feeds (`https://www.inoreader.com/stream/user/1004339620/tag/<tag>/view/json?n=N`; no CORS header, so server-side only; `robots.txt` blocks Claude's fetcher):
   - `UR Wire` (n=200) -> up to 100 wire items in `assets/latest-data.js`. Google News items carry the outlet at the end of the title (" - The Sun"); it is stripped and used as `source`. Other items are named by host (`HOST_SOURCES`). Broad outlets must mention United (`UNITED_KEYWORDS`). Categories use the old dry-run keyword rules (no Claude API call). RedCafe is dropped. Google News links are kept as Google links.
   - `UR Video` (n=60) -> newest 9 videos, at most 2 per channel, `type: "video"`, thumbnail `https://i.ytimg.com/vi/<id>/hqdefault.jpg`.
   - `United Roundup` (n=100) -> `research-data.json`, published beside `latest-data.js` for the scheduled research tasks. Shape `{updated, items:[{title, source, published, url, summary, kind, feed}]}`; each run merges into the file restored from Pages, de-duplicates by url, keeps 8 days, newest first, max 3,000. `kind` is wire/video/bluesky; Inoreader's JSON has no feed-name field, so `feed` is the outlet, channel or Bluesky account name. Bluesky handles are mapped to names in `BSKY_NAMES` (only Ornstein so far).
3. Publishes everything to GitHub Pages. If one feed fails its previous items are kept; if both fail the script exits non-zero and nothing is replaced.

`classify.py`, `fetch_sources.py`, `validate_sources.py` and `sources.json` are no longer part of the workflow (kept for reference). `home-latest.js` shows non-video items in the wire and the video items in "Latest video & podcast coverage".

### Press Room Watch

- The live Press Room Watch numbers come from GitHub Pages, not Netlify. On every push that changes the press-room data files (see the workflow's `push: paths`), the workflow runs `automation/build_press_room_pages.py public`, which builds in memory (the repo isn't touched) `press-room-data.js`, `press-room-sections.json` (hero scoreboard, findings, visuals, narratives as HTML) and `press-room-summary.js` (homepage promo numbers) and publishes them with the news feed.
- `press-room-watch.html` loads `press-room-data.js` from Pages (falls back to `assets/press-room-data.js`) and an inline script swaps in the four sections from `press-room-sections.json`. `index.html`'s PRW promo numbers (`#prw-sum-*`) are updated from `press-room-summary.js`. The numbers baked into the HTML are only fallbacks.
- `automation/rebuild_press_room.py` still rewrites `press-room-watch.html` itself; run it occasionally (manually) to refresh the fallback copy. Its patterns tolerate whitespace between tags.
- A daily Claude scheduled task on Laurie's PC is research-only: it finds new Carrick press conferences in the manutd.com sitemaps, reads them in Claude's built-in browser (manutd.com blocks servers), drafts the Q&A and publishes a "Press Room Watch review" artifact with its proposal. It does not touch the repo. Laurie applies the proposal in Claude Code with the `/press-room` slash command (`.claude/commands/press-room.md`), which runs `add_press_conference.py`, checks the build with `build_press_room_pages.py`, and commits locally (never pushes). Laurie approves by pushing in GitHub Desktop. `automation/PRESS_ROOM_PLAYBOOK.md` is the research procedure.

### Netlify deploys

`netlify.toml` has a `[build] ignore` command: Netlify skips the production deploy (0 credits) when a push only changes `automation/`, `.github/`, `assets/press-room-data.js`, `assets/latest-data.js`, `CLAUDE.md`, `AGENTS.md`, `.claude/`, `README.md` or `.gitignore`. A Press Room approval push is therefore free; anything touching served HTML/CSS still deploys (15 credits).

Intermediate/generated pipeline files (`raw_items.json`, `classified_items.json`, `classify_checkpoint2.json`) are gitignored — if you add a new one, gitignore it too.

The workflow no longer commits to `main`. Its last steps publish `latest-data.js`, `classify_cache.json` and the Press Room Watch files to GitHub Pages (every Pages deploy replaces the whole site, so this one workflow must build everything that is published there) (repo Settings -> Pages -> Source: GitHub Actions) with `actions/upload-pages-artifact` + `actions/deploy-pages`. This is deliberate: every push to `main` is a Netlify production deploy (15 credits), so the hourly refresh must never commit to `main`. `index.html` loads the feed from GitHub Pages and falls back to the repo copy if that fails.
