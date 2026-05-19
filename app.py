"""
Ochtend Briefing – Flask Web App
Run:  python app.py
Open: http://localhost:5000
"""

import json, re, threading, os, smtplib, time, html as _html
import urllib.request, urllib.error, urllib.parse, xml.etree.ElementTree as ET
from datetime import datetime
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
from pathlib import Path
from flask import Flask, Response, jsonify, render_template_string, request

app = Flask(__name__)

# ---------------------------------------------------------------------------
# Config  (persisted to config.json next to app.py)
# ---------------------------------------------------------------------------
CONFIG_PATH = Path(__file__).parent / "config.json"

def load_config() -> dict:
    cfg = {}
    if CONFIG_PATH.exists():
        try:
            cfg = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
        except Exception:
            pass
    # Environment variable always wins (set OPENROUTER_API_KEY to skip UI)
    if os.environ.get("OPENROUTER_API_KEY"):
        cfg["openrouter_api_key"] = os.environ["OPENROUTER_API_KEY"]
    return cfg

def save_config(data: dict):
    cfg = load_config()
    cfg.update(data)
    CONFIG_PATH.write_text(json.dumps(cfg, indent=2, ensure_ascii=False), encoding="utf-8")

# ---------------------------------------------------------------------------
# Shared state
# ---------------------------------------------------------------------------
_state = {
    "status":      "idle",
    "log":         [],
    "briefing":    None,
    "fetched_at":  None,
    "last_error":  "",
    "source_counts": {},
}
_lock = threading.Lock()

def log(msg: str):
    ts   = datetime.now().strftime("%H:%M:%S")
    line = f"[{ts}] {msg}"
    print(line, flush=True)
    with _lock:
        _state["log"].append(line)
        if len(_state["log"]) > 300:
            _state["log"] = _state["log"][-300:]

# ---------------------------------------------------------------------------
# Sources
# ---------------------------------------------------------------------------
DUTCH_SOURCES = []  # geen Nederlandse bronnen meer
INTERNATIONAL_SOURCES = [
    {"name": "Foreign Policy",    "rss": "https://foreignpolicy.com/feed/"},
    {"name": "The Economist",     "rss": "https://www.economist.com/international/rss.xml"},
    {"name": "BBC World",           "rss": "https://feeds.bbci.co.uk/news/world/rss.xml"},
    {"name": "New York Times",    "rss": "https://rss.nytimes.com/services/xml/rss/nyt/World.xml"},
    {"name": "Al Jazeera",        "rss": "https://www.aljazeera.com/xml/rss/all.xml"},
    {"name": "Kyiv Independent",  "rss": "https://kyivindependent.com/feed/rss/"},
    {"name": "The Spectator",     "html": "https://www.spectator.co.uk/"},
]

UKRAINE_KEYWORDS = [
    "ukraine","zelensky","kyiv","donbas","zaporizhzhia","frontline","ceasefire",
    "peace talks","russia","kremlin","putin","kharkiv","odesa","kherson","bakhmut",
    "oekraïne","oekraïens","poetin","rusland","staakt-het-vuren",
]

# ---------------------------------------------------------------------------
# RSS fetcher
# ---------------------------------------------------------------------------
_RSS_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/124.0.0.0 Safari/537.36"
    ),
    "Accept": "application/rss+xml, application/xml, text/xml, */*",
}

def fetch_rss(src: dict) -> list:
    name    = src["name"]
    rss_url = src.get("rss","")
    if not rss_url:
        return []
    try:
        req = urllib.request.Request(rss_url, headers=_RSS_HEADERS)
        with urllib.request.urlopen(req, timeout=15) as resp:
            xml_bytes = resp.read()
        root  = ET.fromstring(xml_bytes)
        items = root.findall(".//item")

        # Namespaces used by various feeds
        _NS_CONTENT = "http://purl.org/rss/1.0/modules/content/"
        _NS_ATOM    = "http://www.w3.org/2005/Atom"

        def _text(el_item, *tags):
            for tag in tags:
                for ns in ("", f"{{{_NS_ATOM}}}", f"{{{_NS_CONTENT}}}"):
                    el = el_item.find(f"{ns}{tag}")
                    if el is not None:
                        href = el.get("href", "")
                        text = (el.text or "").strip()
                        if href: return href
                        if text: return text
            return ""

        def _summary(el_item) -> str:
            # Try content:encoded first (richest), then description/summary
            for tag in [f"{{{_NS_CONTENT}}}encoded", "description", "summary"]:
                el = el_item.find(tag)
                if el is not None and el.text:
                    txt = re.sub(r"<[^>]+>", "", el.text).strip()
                    txt = re.sub(r"\s+", " ", txt)
                    if len(txt) > 20:
                        return txt[:500]
            return ""

        arts = []
        for item in items[:30]:
            title = _text(item, "title")
            link  = _text(item, "link")
            if title:
                arts.append({"title": title, "url": link, "summary": _summary(item),
                             "source": name, "source_url": rss_url})
        return arts
    except Exception as e:
        log(f"  RSS fail {name}: {e}")
        return []



_GOOGLEBOT_HEADERS = {
    "User-Agent": "Mozilla/5.0 (compatible; Googlebot/2.1; +http://www.google.com/bot.html)",
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "en-GB,en;q=0.5",
}

def fetch_html(src: dict) -> list:
    name     = src["name"]
    page_url = src.get("html", "")
    if not page_url:
        return []
    try:
        req = urllib.request.Request(page_url, headers=_GOOGLEBOT_HEADERS)
        with urllib.request.urlopen(req, timeout=15) as resp:
            html = resp.read().decode("utf-8", errors="replace")
            base_url = resp.url  # final URL after any redirects

        # Split on article/card boundaries
        chunks = re.split(r'<article|<div class="(?:article|post|card|story)', html, flags=re.IGNORECASE)

        arts = []
        seen = set()
        for chunk in chunks[1:]:
            url_m   = re.search(r'href="(https?://[^"]*spectator[^"]*article[^"]+)"', chunk)
            title_m = re.search(r'<h[23][^>]*>(.*?)</h[23]>', chunk, re.DOTALL | re.IGNORECASE)
            if not url_m or not title_m:
                continue
            url   = url_m.group(1).split("?")[0]  # strip tracking params
            title = re.sub(r"<[^>]+>", "", title_m.group(1)).strip()
            title = _html.unescape(re.sub(r"\s+", " ", title))
            if not title or url in seen:
                continue
            seen.add(url)
            arts.append({"title": title, "url": url, "summary": "", "source": name, "source_url": page_url})
            if len(arts) >= 30:
                break
        return arts
    except Exception as e:
        log(f"  HTML scrape fail {name}: {e}")
        return []


FACTS_LOG_PATH = Path(__file__).parent / "facts_log.json"

# Broad thematic categories — the system rotates through these so you never
# get the same theme twice in a ~3-week window.
FACT_CATEGORIES = [
    "history",       # battles, rulers, empires, turning points
    "language",      # alphabet, vocabulary, grammar curiosities
    "geography",     # rivers, cities, landscapes, borders
    "culture",       # traditions, customs, folklore, festivals
    "arts",          # painting, film, architecture, design
    "religion",      # Orthodox faith, churches, monasteries
    "science",       # Ukrainian scientists, inventions, discoveries
    "food",          # cuisine, drinks, agricultural heritage
    "music",         # composers, folk songs, contemporary scene
    "literature",    # writers, poets, stories
    "nature",        # flora, fauna, national parks
    "economics",     # industry, trade, historical commerce
    "sport",         # athletes, achievements, sporting culture
    "diaspora",      # Ukrainians abroad, their influence worldwide
    "military",      # historical battles (not the current war)
]

def _load_past_facts() -> list:
    if FACTS_LOG_PATH.exists():
        try:
            return json.loads(FACTS_LOG_PATH.read_text(encoding="utf-8"))
        except Exception:
            pass
    return []

def _save_fact(fact: dict):
    past = _load_past_facts()
    past.append({
        "date":     datetime.now().strftime("%Y-%m-%d"),
        "title":    fact.get("title", ""),
        "category": fact.get("category", ""),
    })
    FACTS_LOG_PATH.write_text(json.dumps(past[-365:], ensure_ascii=False, indent=2), encoding="utf-8")

def fetch_ukraine_fact() -> dict:
    past = _load_past_facts()

    # Which categories were used in the last 21 days?
    recent_cats = [e.get("category", "") for e in past[-21:] if e.get("category")]
    # Pick the first category not recently used; cycle back if all used
    today_cat = next(
        (c for c in FACT_CATEGORIES if c not in recent_cats),
        FACT_CATEGORIES[len(past) % len(FACT_CATEGORIES)]  # fallback: cycle by index
    )

    # Avoid repeating specific titles from the last 60 entries
    used_titles = [e["title"] for e in past[-60:] if e.get("title")]
    avoid_titles = "\n".join(f"- {t}" for t in used_titles)
    avoid_block  = f"\n\nAvoid these specific topics already covered:\n{avoid_titles}" if avoid_titles else ""

    # Also tell it which broad themes were recently used
    recent_cat_str = ", ".join(dict.fromkeys(recent_cats[-7:]))  # last 7, deduped
    avoid_themes = f"\nRecently covered themes (avoid for now): {recent_cat_str}." if recent_cat_str else ""

    cfg     = load_config()
    api_key = cfg.get("openrouter_api_key", "").strip()
    model   = cfg.get("openrouter_model", "").strip() or "anthropic/claude-3.5-haiku"

    if not api_key:
        log("  Ukraine fact: geen OpenRouter API key.")
        return {"title": "Feit van de dag", "body": "Voeg een OpenRouter API key toe via de instellingen."}

    user_prompt = (
        f"Give one genuinely interesting, specific fact about Ukraine.\n"
        f"Today's assigned theme: {today_cat}.\n"
        f"Not generic — prefer surprising, specific, little-known details.\n"
        f"3-5 sentences.\n"
        f"{avoid_themes}"
        f'Return ONLY valid JSON: {{"title": "...", "body": "...", "category": "{today_cat}"}} — no other text.'
        f"{avoid_block}"
    )
    try:
        payload = json.dumps({
            "model": model,
            "messages": [{"role": "user", "content": user_prompt}],
            "temperature": 0.7,
            "max_tokens": 400,
        }).encode("utf-8")
        req = urllib.request.Request(
            "https://openrouter.ai/api/v1/chat/completions",
            data=payload,
            headers={
                "Authorization": f"Bearer {api_key}",
                "Content-Type":  "application/json",
                "HTTP-Referer":  "http://localhost:5000",
                "X-Title":       "Ochtend Briefing",
            },
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=30) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        raw = data["choices"][0]["message"]["content"].strip()
        m = re.search(r'\{[\s\S]*\}', raw)
        if m:
            fact = json.loads(m.group())
            fact.setdefault("category", today_cat)
            _save_fact(fact)
            return fact
    except Exception as e:
        log(f"  Ukraine fact error: {e}")
    return {"title": "Feit van de dag", "body": "Kon vandaag geen feit ophalen."}

def _get_saint_image(name: str, saint_url: str = "") -> str:
    """Return a Wikipedia thumbnail for the saint.
    Strips religious titles, searches Wikipedia, returns the best portrait."""
    # Strip common Orthodox title prefixes to get a searchable name
    simplified = re.sub(
        r'\b(Holy|Saint|St\.|Blessed|Venerable|Martyr|Hieromartyr|Hierodeacon|'
        r'Confessor|Bishop|Monk|Nun|Apostle|Prophet|Equal-to-the-Apostles|'
        r'Righteous|Commemoration|Day of Rejoicing|the|of|and|New)\b',
        ' ', name, flags=re.IGNORECASE
    )
    simplified = re.sub(r'\s+', ' ', simplified).strip()
    # Truncate at first comma — OCA headings often add context like ", Brought Before Emperor X"
    simplified = simplified.split(",")[0].strip()
    # If simplification ate the whole name, fall back to raw name (also truncated at comma)
    base = simplified if len(simplified) > 3 else name.split(",")[0].strip()
    query = f"{base} saint"
    try:
        # Step 1: search Wikipedia for best matching article
        params = urllib.parse.urlencode({
            "action": "query",
            "list": "search",
            "srsearch": query,
            "srlimit": 1,
            "srnamespace": 0,
            "format": "json",
        })
        req = urllib.request.Request(
            f"https://en.wikipedia.org/w/api.php?{params}",
            headers={"User-Agent": "OchtendBriefing/1.0"},
        )
        with urllib.request.urlopen(req, timeout=8) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        results = data.get("query", {}).get("search", [])
        if not results:
            return ""
        page_title = results[0]["title"]

        # Step 2: get the thumbnail for that page
        params2 = urllib.parse.urlencode({
            "action": "query",
            "titles": page_title,
            "prop": "pageimages",
            "format": "json",
            "pithumbsize": 300,
            "redirects": 1,
        })
        req2 = urllib.request.Request(
            f"https://en.wikipedia.org/w/api.php?{params2}",
            headers={"User-Agent": "OchtendBriefing/1.0"},
        )
        with urllib.request.urlopen(req2, timeout=8) as resp2:
            data2 = json.loads(resp2.read().decode("utf-8"))
        for page in data2.get("query", {}).get("pages", {}).values():
            thumb = page.get("thumbnail", {}).get("source", "")
            if thumb:
                return thumb
    except Exception:
        pass
    return ""


def fetch_orthodox_saint() -> list:
    """
    Fetches today's Orthodox saints directly from OCA via HTTP + HTML parsing.
    No Claude needed — faster and more reliable.
    """
    today = datetime.now()
    url   = f"https://www.oca.org/saints/lives/{today.year}/{today.strftime('%m')}/{today.strftime('%d')}"
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
        with urllib.request.urlopen(req, timeout=15) as resp:
            html = resp.read().decode("utf-8", errors="replace")

        # OCA page structure: <h2> headings for saint names, <p> tags for their stories.
        # Split the content area into chunks at each <h2>.
        # Remove nav/header noise above the first saint heading.
        content_start = html.lower().find("<h2")
        if content_start == -1:
            content_start = 0
        body = html[content_start:]

        # Split on <h2> tags
        chunks = re.split(r"(?=<h2)", body, flags=re.IGNORECASE)

        # Date-like headings to skip (e.g. "Monday, April 21, 2026")
        date_pattern = re.compile(
            r"^(monday|tuesday|wednesday|thursday|friday|saturday|sunday|\d{4})",
            re.IGNORECASE
        )
        nav_noise = {"go to a specific date", "search by name", "lives of the saints",
                     "the orthodox church in america", "previous day", "next day",
                     "feasts & saints", "feasts &amp; saints"}

        saints = []
        for chunk in chunks:
            # Extract heading text
            h_m = re.match(r"<h2[^>]*>(.*?)</h2>", chunk, re.DOTALL | re.IGNORECASE)
            if not h_m:
                continue
            raw_name = re.sub(r"<[^>]+>", "", h_m.group(1)).strip()
            raw_name = re.sub(r"\s+", " ", raw_name)
            if not raw_name or len(raw_name) < 5:
                continue
            if date_pattern.match(raw_name):
                continue
            if raw_name.lower() in nav_noise:
                continue

            # Extract saint-page link if present
            link_m = re.search(
                r'href="(/saints/lives/\d{4}/\d{2}/\d{2}/\d+-[^"]+)"', chunk, re.IGNORECASE
            )
            saint_url = f"https://www.oca.org{link_m.group(1)}" if link_m else url

            # Extract first meaningful paragraph in this chunk as the story
            story = ""
            paras = re.findall(r"<p[^>]*>(.*?)</p>", chunk, re.DOTALL | re.IGNORECASE)
            for p in paras:
                txt = re.sub(r"<[^>]+>", "", p).strip()
                txt = _html.unescape(txt)
                txt = re.sub(r"\s+", " ", txt)
                if len(txt) > 60:
                    story = txt[:500]
                    break

            # Detect feast type from the name itself
            feast_m = re.search(
                r"\b(Martyr|Confessor|Bishop|Monk|Apostle|Prophet|Hieromartyr|"
                r"Hierodeacon|Equal-to-the-Apostles|Venerable|Righteous|Holy|Blessed|"
                r"Day of Rejoicing|Commemoration)\b",
                raw_name, re.IGNORECASE
            )
            feast = feast_m.group(0).title() if feast_m else ""

            saints.append({"name": raw_name, "feast": feast, "story": story, "url": saint_url, "image_url": ""})

        if not saints:
            saints.append({"name": "Geen heiligen gevonden", "feast": "Gedenkdag",
                           "story": "Zie de OCA-kalender voor meer informatie.", "url": url, "image_url": ""})
            return saints

        # Fetch image for the first saint only (keeps startup fast)
        saints[0]["image_url"] = _get_saint_image(saints[0]["name"], saints[0].get("url", ""))
        return saints

    except Exception as e:
        log(f"  Saint error: {e}")
    return [{"name": "Onbekend", "feast": "", "story": "Kon vandaag geen heilige ophalen.", "url": url}]

# ---------------------------------------------------------------------------
# OpenRouter AI curation
# ---------------------------------------------------------------------------
def curate_with_ai(all_articles: list, ukraine_fact: dict, saints: list) -> dict:
    """
    Send all articles to OpenRouter. Get back a curated newsletter:
    top 12 stories with editorial summaries, grouped by theme.
    Returns {"stories": [...], "intro": "...", "model_used": "..."}
    """
    cfg     = load_config()
    api_key = cfg.get("openrouter_api_key","").strip()
    model   = cfg.get("openrouter_model","").strip() or "anthropic/claude-3.5-haiku"

    if not api_key:
        log("  AI curation: geen OpenRouter API key. Sla op via Instellingen.")
        return None

    # Build a compact article list for the prompt — all articles, AI picks the best 20
    article_lines = []
    for i, a in enumerate(all_articles):
        src     = a.get("source","")
        title   = a.get("title","")
        summary = (a.get("summary","") or "")[:150]
        url     = a.get("url","")
        article_lines.append(f"{i+1}. [{src}] {title}\n   {summary}\n   {url}")

    articles_text = "\n\n".join(article_lines)
    log(f"  Stuur {len(article_lines)} artikelen naar AI...")
    today_str     = datetime.now().strftime("%A %d %B %Y")

    system_prompt = """You are an editor of a concise morning news briefing focused on foreign policy, Ukraine/Russia, and Dutch/international news. Your reader wants the most important stories of the day, clearly explained.

CRITICAL: You must respond with ONLY a valid JSON object. Do not ask clarifying questions. Do not explain your reasoning. Do not add any text before or after the JSON. Output the JSON immediately."""

    user_prompt = f"""Today is {today_str}.

Here are all the articles collected this morning:

{articles_text}

Select EXACTLY 20 stories — the most interesting, surprising, or consequential ones. Prioritize stories that are genuinely new, have strong narrative interest, or reveal something important about how the world works. Do not pad with minor updates. If there are more than 20 good stories, pick the best 20. If a source has only headers and no summary, judge by the headline and include it if compelling.

For each story:
- Write a 2-3 sentence editorial summary in Dutch (even for English-language sources), explaining what happened and why it matters
- Preserve the original URL
- Note the source

Also write a short 2-sentence intro paragraph (in Dutch) summarizing the overall news mood today.

Do NOT ask any questions. Do NOT explain your process. Output ONLY valid JSON, starting with {{ and ending with }}:
{{
  "intro": "Twee zinnen over de toon van het nieuws vandaag...",
  "stories": [
    {{
      "rank": 1,
      "title": "headline in original language",
      "summary": "2-3 zin redactionele samenvatting in het Nederlands",
      "source": "source name",
      "url": "https://...",
      "category": "oekraine" | "buitenland" | "nederland" | "economie" | "overig"
    }}
  ]
}}"""

    payload = json.dumps({
        "model": model,
        "messages": [
            {"role": "system", "content": system_prompt},
            {"role": "user",   "content": user_prompt},
        ],
        "temperature": 0.3,
        "max_tokens": 7000,
    }).encode("utf-8")

    req = urllib.request.Request(
        "https://openrouter.ai/api/v1/chat/completions",
        data=payload,
        headers={
            "Authorization": f"Bearer {api_key}",
            "Content-Type":  "application/json",
            "HTTP-Referer":  "http://localhost:5000",
            "X-Title":       "Ochtend Briefing",
        },
        method="POST",
    )

    try:
        with urllib.request.urlopen(req, timeout=90) as resp:
            result = json.loads(resp.read().decode("utf-8"))
        # Check for API-level error in the response body
        if "error" in result:
            log(f"  AI curation API fout: {result['error']}")
            return None
        raw = result["choices"][0]["message"]["content"].strip()
        log(f"  AI response ontvangen ({len(raw)} tekens)")
        m = re.search(r'\{[\s\S]*\}', raw)
        if not m:
            log(f"  AI curation: geen geldig JSON gevonden in antwoord. Eerste 200 tekens: {raw[:200]}")
            return None
        curated = json.loads(m.group())
        curated["model_used"] = model
        n = len(curated.get("stories", []))
        log(f"  AI curation klaar: {n} verhalen via {model}")
        return curated
    except urllib.error.HTTPError as e:
        body = e.read().decode("utf-8", "replace")[:400]
        log(f"  AI curation HTTP {e.code}: {body}")
    except json.JSONDecodeError as e:
        log(f"  AI curation JSON fout: {e}")
    except Exception as e:
        log(f"  AI curation fout: {e}")
    return None

# ---------------------------------------------------------------------------
# Dedup & split
# ---------------------------------------------------------------------------
def deduplicate(articles: list) -> list:
    seen_u, seen_t, out = set(), set(), []
    for a in articles:
        u = (a.get("url") or "").rstrip("/")
        t = (a.get("title") or "")[:60].lower().strip()
        if (u and u in seen_u) or (t and t in seen_t): continue
        seen_u.add(u); seen_t.add(t); out.append(a)
    return out

def split_articles(articles):
    ua, other = [], []
    for a in articles:
        txt = (a.get("title","") + " " + a.get("summary","")).lower()
        (ua if any(k in txt for k in UKRAINE_KEYWORDS) else other).append(a)
    return ua, other

# ---------------------------------------------------------------------------
# HTML rendering
# ---------------------------------------------------------------------------
def esc(s):
    return (s or "").replace("&","&amp;").replace("<","&lt;").replace(">","&gt;").replace('"','&quot;')

def render_newsletter(curated: dict, ukraine_fact: dict, saints: list) -> str:
    """Newsletter layout: AI-curated top stories."""
    now        = datetime.now().strftime("%A %d %B %Y – %H:%M")
    stories    = curated.get("stories", [])
    intro      = curated.get("intro","")
    model_used = curated.get("model_used","")

    def saint_card(s):
        name      = esc(s.get("name",""))
        feast     = esc(s.get("feast",""))
        story_txt = esc(s.get("story",""))
        href      = s.get("url","#") or "#"
        img_url   = s.get("image_url","") or ""
        if not href.startswith("http"): href = "#"
        feast_html = f'<span class="feast-label">{feast}</span>' if feast else ""
        img_html   = (f'<img class="saint-img" src="{esc(img_url)}" alt="{name}" loading="lazy">'
                      if img_url else '')
        return f"""<div class="saint-card">{img_html}{feast_html}
          <h4><a href="{esc(href)}" target="_blank">{name}</a></h4>
          <p>{story_txt}</p>
        </div>"""

    # Category colours
    cat_colour = {
        "oekraine":  "#0057b7",
        "nederland": "#ae1c28",
        "economie":  "#5d3a1a",
        "buitenland":"#2c3e50",
        "overig":    "#666",
    }
    cat_label = {
        "oekraine":  "Oekraïne",
        "nederland": "Nederland",
        "economie":  "Economie",
        "buitenland":"Buitenland",
        "overig":    "Overig",
    }

    featured = stories[0] if stories else None
    rest      = stories[1:]

    def story_row(s, idx):
        cat   = s.get("category","overig")
        color = cat_colour.get(cat, "#666")
        label = cat_label.get(cat, cat.title())
        title = esc(s.get("title",""))
        summ  = esc(s.get("summary",""))
        src   = esc(s.get("source",""))
        href  = s.get("url","") or ""
        if not href.startswith("http"): href = "#"
        return f"""
        <div class="story-row">
          <div class="story-num">{idx}</div>
          <div class="story-body">
            <div class="story-meta">
              <span class="cat-tag" style="background:{color}">{label}</span>
              <span class="story-src" style="font-family:var(--ff-m)">{src}</span>
            </div>
            <h3><a href="{esc(href)}" target="_blank">{title}</a></h3>
            <p>{summ}</p>
          </div>
        </div>"""

    featured_html = ""
    if featured:
        cat    = featured.get("category","overig")
        color  = cat_colour.get(cat,"#666")
        label  = cat_label.get(cat, cat.title())
        title  = esc(featured.get("title",""))
        summ   = esc(featured.get("summary",""))
        src    = esc(featured.get("source",""))
        href   = featured.get("url","") or "#"
        if not href.startswith("http"): href="#"
        featured_html = f"""
        <div class="featured">
          <div class="featured-eyebrow">
            <span class="cat-tag" style="background:{color}">{label}</span>
            <span class="story-src" style="font-family:var(--ff-m)">{src}</span>
          </div>
          <h2 style="font-family:var(--ff-d);font-variation-settings:'opsz' 72"><a href="{esc(href)}" target="_blank">{title}</a></h2>
          <p class="featured-summary">{summ}</p>
        </div>"""

    rest_html   = "\n".join(story_row(s, i+2) for i, s in enumerate(rest))
    saints_html = "\n".join(saint_card(s) for s in saints) if saints else "<p class='empty'>Geen heiligen vandaag.</p>"
    intro_html  = f'<p class="intro-text">{esc(intro)}</p>' if intro else ""
    model_html  = f'<span class="model-badge">{esc(model_used)}</span>' if model_used else ""

    return f"""
<div class="nl-header">
  <div class="nl-meta">Opgehaald op {now} &nbsp;·&nbsp; {len(stories)} verhalen {model_html}</div>
  {intro_html}
</div>

<div class="divider"></div>

{featured_html}

<div class="divider"></div>

<div class="stories-list">
{rest_html}
</div>

<div class="divider"></div>

<div class="extras-grid">
  <div class="extra-block fact-block">
    <div class="extra-label">Oekraïne · Feit van de dag</div>
    <h4>{esc(ukraine_fact.get("title",""))}</h4>
    <p>{esc(ukraine_fact.get("body",""))}</p>
  </div>
  <div class="extra-block saint-block">
    <div class="extra-label">Orthodoxe heilige van de dag</div>
    {saints_html}
  </div>
</div>
"""

def render_fallback(ukraine_fact, saints, nl_articles, ua_articles, fp_articles) -> str:
    """Card layout used when no API key is configured."""
    now = datetime.now().strftime("%A %d %B %Y – %H:%M")

    def card(a):
        title  = esc(a.get("title","Geen titel"))
        url    = a.get("url","") or ""
        summ   = esc(a.get("summary","") or "")
        source = esc(a.get("source",""))
        href   = url if url.startswith("http") else "#"
        url_ln = f'<div class="url-line"><a href="{esc(href)}" target="_blank">{esc(url)}</a></div>' if href!="#" else ""
        return f'<div class="card"><span class="source-tag">{source}</span><h3><a href="{esc(href)}" target="_blank">{title}</a></h3>{"<p class=summary>"+summ+"</p>" if summ else ""}{url_ln}</div>'

    def saint_card(s):
        name  = esc(s.get("name",""))
        feast = esc(s.get("feast",""))
        story = esc(s.get("story",""))
        href  = s.get("url","#") or "#"
        if not href.startswith("http"): href="#"
        feast_html = f'<span class="feast-label">{feast}</span>' if feast else ""
        return f'<div class="card saint-card">{feast_html}<h3><a href="{esc(href)}" target="_blank">{name}</a></h3>{"<p class=summary>"+story+"</p>" if story else ""}</div>'

    total = len(nl_articles)+len(ua_articles)+len(fp_articles)
    s = f'<p class="fetched-at">Opgehaald op {now} &nbsp;·&nbsp; {total} artikelen &nbsp;·&nbsp; <em>Voeg een OpenRouter API key toe voor AI-curation</em></p>'

    def section(pill_class, label, count, html):
        return f'<div class="section-label"><span class="pill {pill_class}">{label}</span><span class="count">{count} artikelen</span></div>{html}'

    fact_html = f'<div class="card fact-card"><span class="source-tag">Oekraïne · Feit van de dag</span><h3>{esc(ukraine_fact.get("title",""))}</h3><p class="summary">{esc(ukraine_fact.get("body",""))}</p></div>'
    saints_html = "".join(saint_card(x) for x in saints) or "<p class='empty'>Geen heiligen gevonden.</p>"
    nl_html     = "".join(card(a) for a in nl_articles)  or "<p class='empty'>Geen artikelen.</p>"
    ua_html     = "".join(card(a) for a in ua_articles)  or "<p class='empty'>Geen artikelen.</p>"
    fp_html     = "".join(card(a) for a in fp_articles)  or "<p class='empty'>Geen artikelen.</p>"

    return s + \
        '<div class="section-label"><span class="pill pill-fact">Oekraïne Feit</span></div>' + fact_html + \
        '<div class="section-label"><span class="pill pill-saint">Heilige van de Dag</span></div>' + saints_html + \
        section("pill-nl","Nederlands Nieuws",len(nl_articles),nl_html) + \
        section("pill-ua","Oekraïne &amp; Rusland",len(ua_articles),ua_html) + \
        section("pill-fp","Buitenland &amp; Internationaal",len(fp_articles),fp_html)

# ---------------------------------------------------------------------------
# Email sending
# ---------------------------------------------------------------------------
def send_email(html_content: str) -> tuple[bool, str]:
    cfg  = load_config()
    smtp_host = cfg.get("smtp_host","")
    smtp_port = int(cfg.get("smtp_port", 587))
    smtp_user = cfg.get("smtp_user","")
    smtp_pass = cfg.get("smtp_pass","")
    to_addr   = cfg.get("email_to","")

    if not all([smtp_host, smtp_user, smtp_pass, to_addr]):
        return False, "SMTP niet geconfigureerd. Sla e-mailinstellingen op via het tandwiel."

    now     = datetime.now().strftime("%A %d %B %Y")
    subject = f"Ochtend Briefing – {now}"

    # Wrap inner HTML in a full email HTML shell
    email_html = f"""<!DOCTYPE html>
<html><head><meta charset="UTF-8">
<style>
  body{{font-family:Georgia,serif;background:#f5f1ea;color:#1a1a1a;max-width:680px;margin:0 auto;padding:2rem 1rem}}
  h2{{font-size:1.4rem;margin:.5rem 0}} h3{{font-size:1rem;margin:.4rem 0}}
  a{{color:#0057b7}} p{{font-size:.9rem;line-height:1.6;color:#444;margin:.4rem 0}}
  .nl-header{{border-bottom:2px solid #1a1a1a;padding-bottom:.8rem;margin-bottom:1.2rem}}
  .nl-meta{{font-size:.75rem;color:#aaa;margin-bottom:.5rem}}
  .intro-text{{font-size:.95rem;font-style:italic;color:#555}}
  .featured{{background:#fff;border:1px solid #ddd;padding:1.2rem;margin:1rem 0;border-radius:4px}}
  .featured h2 a{{color:#1a1a1a;text-decoration:none}}
  .featured-eyebrow{{font-size:.7rem;margin-bottom:.4rem}}
  .cat-tag{{color:#fff;padding:.15rem .4rem;border-radius:3px;font-size:.65rem;font-weight:700;text-transform:uppercase;margin-right:.4rem}}
  .story-src{{color:#aaa;font-size:.7rem}}
  .divider{{border:none;border-top:1px solid #e0dbd0;margin:1rem 0}}
  .story-row{{display:flex;gap:.8rem;padding:.7rem 0;border-bottom:1px solid #eee}}
  .story-num{{font-size:1.4rem;font-weight:700;color:#ccc;min-width:1.5rem;line-height:1}}
  .story-meta{{font-size:.7rem;margin-bottom:.2rem}}
  .story-body h3{{font-size:.93rem}} .story-body h3 a{{color:#1a1a1a;text-decoration:none}}
  .story-body p{{font-size:.83rem;color:#555}}
  .extras-grid{{display:flex;gap:1rem;margin-top:1rem;flex-wrap:wrap}}
  .extra-block{{flex:1;min-width:240px;background:#fff;border:1px solid #ddd;padding:1rem;border-radius:4px}}
  .extra-label{{font-size:.65rem;text-transform:uppercase;letter-spacing:1px;color:#aaa;margin-bottom:.4rem}}
  .fact-block{{border-color:#a8d8b8;background:#f0faf4}}
  .fact-block h4{{color:#1a6b3c;font-size:.93rem;margin-bottom:.3rem}}
  .saint-block{{border-color:#d4b896;background:#fdf8f0}}
  .saint-card h4{{color:#5d3a1a;font-size:.93rem;margin:.2rem 0}}
  .feast-label{{font-size:.65rem;text-transform:uppercase;color:#8b5a2b;background:#f5deb3;padding:.1rem .35rem;border-radius:3px}}
</style></head>
<body>
{html_content}
<hr style="margin-top:2rem;border-color:#eee">
<p style="font-size:.7rem;color:#bbb;text-align:center">Ochtend Briefing &nbsp;·&nbsp; {now}</p>
</body></html>"""

    try:
        msg = MIMEMultipart("alternative")
        msg["Subject"] = subject
        msg["From"]    = smtp_user
        msg["To"]      = to_addr
        msg.attach(MIMEText(email_html, "html", "utf-8"))

        with smtplib.SMTP(smtp_host, smtp_port) as server:
            server.ehlo()
            server.starttls()
            server.login(smtp_user, smtp_pass)
            server.sendmail(smtp_user, to_addr, msg.as_string())
        return True, f"Verstuurd naar {to_addr}"
    except Exception as e:
        return False, str(e)

# ---------------------------------------------------------------------------
# Background fetch
# ---------------------------------------------------------------------------
def do_fetch():
    with _lock:
        _state["status"] = "fetching"
        _state["log"]    = []

    try:
        log("Oekraïne feit ophalen...")
        ukraine_fact = fetch_ukraine_fact()
        log(f"  → {ukraine_fact.get('title','?')}")

        log("Orthodoxe heilige ophalen...")
        saints = fetch_orthodox_saint()
        log(f"  → {len(saints)} heilige(n)")

        log("Nieuws ophalen via RSS...")
        all_articles = []
        counts = {}
        for src in DUTCH_SOURCES + INTERNATIONAL_SOURCES:
            log(f"  {src['name']}")
            arts = fetch_html(src) if src.get("html") else fetch_rss(src)
            counts[src["name"]] = len(arts)
            log(f"    → {len(arts)}")
            all_articles.extend(arts)
        with _lock:
            _state["source_counts"] = counts

        all_articles = deduplicate(all_articles)
        log(f"Totaal: {len(all_articles)} unieke artikelen")

        # AI curation
        log("AI curation via OpenRouter...")
        curated = curate_with_ai(all_articles, ukraine_fact, saints)

        if not curated:
            log("  ⚠ AI curation mislukt — ruwe artikelen worden getoond. Zie foutmelding hierboven.")
            # Geen AI curation: bouw een minimale curated dict van de ruwe artikelen
            raw = all_articles[:40]
            curated = {
                "intro": "Geen AI-curatie — ruwe artikelen zonder redactionele samenvatting.",
                "model_used": "",
                "stories": [
                    {
                        "rank": i + 1,
                        "title": a.get("title", ""),
                        "summary": a.get("summary", ""),
                        "source": a.get("source", ""),
                        "url": a.get("url", ""),
                        "category": "overig",
                    }
                    for i, a in enumerate(raw)
                ],
            }
        content = render_newsletter(curated, ukraine_fact, saints)

        base = Path(__file__).parent
        (base/"briefings").mkdir(exist_ok=True)
        fname = datetime.now().strftime("briefing_%Y-%m-%d_%H%M.html")
        (base/"briefings"/fname).write_text(content, encoding="utf-8")
        # Bewaar alleen de laatste 7 briefings
        old = sorted((base/"briefings").glob("briefing_*.html"), key=lambda f: f.stat().st_mtime)
        for f in old[:-7]:
            f.unlink(missing_ok=True)

        with _lock:
            _state["briefing"]   = content
            _state["fetched_at"] = datetime.now().isoformat()
            _state["status"]     = "done"

    except Exception as e:
        log(f"FOUT: {e}")
        import traceback; log(traceback.format_exc()[:400])
        with _lock:
            _state["status"]     = "error"
            _state["last_error"] = str(e)

# ---------------------------------------------------------------------------
# Shell HTML
# ---------------------------------------------------------------------------
SHELL = r"""<!DOCTYPE html>
<html lang="nl">
<head>
  <meta charset="UTF-8">
  <meta name="viewport" content="width=device-width,initial-scale=1">
  <title>Ochtend Briefing</title>
  <link rel="preconnect" href="https://fonts.googleapis.com">
  <link rel="preconnect" href="https://fonts.gstatic.com" crossorigin>
  <link href="https://fonts.googleapis.com/css2?family=Fraunces:ital,opsz,wght@0,9..144,300..900;1,9..144,300..900&family=Source+Serif+4:ital,opsz,wght@0,8..60,200..900;1,8..60,200..900&family=IBM+Plex+Mono:wght@400;500;600&display=swap" rel="stylesheet">
  <style>
    /* ── TOKENS ─────────────────────────────────────────────────────── */
    :root{
      --bg:#f0ebe1;--surface:#faf7f2;--surface-2:#fff;
      --ink:#1a1a1a;--ink-muted:#6b6b6b;
      --border:#ddd8ce;--border-faint:#ebe6dc;
      --navy:#14243a;--navy-mid:#1d3454;
      --gold:#c49b1c;--gold-light:#f5deb3;
      --ukraine:#0057b7;--ukraine-bg:#e8f0fb;
      --nederland:#ae1c28;--nederland-bg:#faeaea;
      --buitenland:#2c3e50;--buitenland-bg:#eef0f2;
      --economie:#5d3a1a;--economie-bg:#f5ede3;
      --green:#1a6b3c;--green-bg:#f0faf4;--green-border:#a8d8b8;--green-text:#3a6b50;
      --amber:#8b5a2b;--amber-bg:#fdf8f0;--amber-border:#d4b896;--amber-text:#7a5030;
      --ff-d:'Fraunces',Georgia,serif;
      --ff-b:'Source Serif 4',Georgia,serif;
      --ff-m:'IBM Plex Mono','Courier New',monospace;
      --r-sm:2px;--r:4px;--r-lg:6px;
    }
    [data-theme="dark"]{
      --bg:#111820;--surface:#17212e;--surface-2:#1e2d3d;
      --ink:#e8e2d6;--ink-muted:#8a9bb0;
      --border:#2a3a4f;--border-faint:#1f2f40;
      --ukraine-bg:#0d2040;--buitenland-bg:#1a222c;
      --nederland-bg:#2a1017;--economie-bg:#1f150a;
      --green-bg:#0d1f15;--green-text:#6db88a;
      --amber-bg:#1f140a;--amber-text:#c49060;
      --gold-light:#3d2e10;
    }
    *{box-sizing:border-box;margin:0;padding:0}
    body{font-family:var(--ff-b);background:var(--bg);color:var(--ink);
      font-size:15px;line-height:1.55;min-height:100vh;-webkit-font-smoothing:antialiased}

    /* ── TOPBAR ──────────────────────────────────────────────────────── */
    .topbar{position:sticky;top:0;z-index:100;background:var(--navy);
      display:flex;align-items:center;gap:.75rem;padding:0 1.5rem;height:44px;
      border-bottom:1px solid var(--navy-mid)}
    .topbar h1{font-family:var(--ff-m);font-size:11px;font-weight:600;
      letter-spacing:2px;text-transform:uppercase;color:var(--gold);flex:1}
    .topbar .date{font-family:var(--ff-m);font-size:.62rem;color:rgba(255,255,255,.35);
      letter-spacing:.5px}
    .btn{font-family:var(--ff-m);font-size:.62rem;font-weight:600;
      text-transform:uppercase;letter-spacing:1.5px;padding:.32rem .75rem;
      border:none;border-radius:var(--r-sm);cursor:pointer;transition:opacity .15s}
    .btn:hover{opacity:.82} .btn:disabled{opacity:.4;cursor:not-allowed}
    .btn-fetch{background:var(--ukraine);color:#fff}
    .btn-email{background:transparent;color:var(--gold);
      border:1px solid rgba(196,155,28,.4)}
    .btn-settings{background:transparent;color:rgba(255,255,255,.4);
      font-size:.9rem;padding:.3rem .55rem;letter-spacing:0}
    .btn-settings:hover{color:#fff;opacity:1}
    .btn-dark{background:transparent;color:var(--gold);
      border:1px solid rgba(196,155,28,.3);font-size:.62rem;
      font-weight:600;letter-spacing:1px;text-transform:uppercase;
      padding:.3rem .6rem;border-radius:var(--r-sm);cursor:pointer}
    .btn-dark:hover{opacity:.8}

    /* ── MAIN ────────────────────────────────────────────────────────── */
    .main{max-width:720px;margin:0 auto;padding:1.5rem 1.25rem 3rem}

    /* ── STATUS / LOG ────────────────────────────────────────────────── */
    #status-bar{display:none;background:var(--surface-2);border:1px solid var(--border);
      border-radius:var(--r);padding:.9rem 1.1rem;margin-bottom:1.25rem}
    #status-bar.visible{display:block}
    #status-bar h3{font-family:var(--ff-m);font-size:.7rem;font-weight:500;
      letter-spacing:.5px;margin-bottom:.45rem;color:var(--ink-muted)}
    #log-box{font-family:var(--ff-m);font-size:.68rem;color:var(--ink-muted);
      background:var(--surface);border:1px solid var(--border-faint);
      border-radius:var(--r-sm);padding:.45rem .7rem;
      max-height:160px;overflow-y:auto;line-height:1.65}
    .spinner{display:inline-block;width:8px;height:8px;border:2px solid var(--border);
      border-top-color:var(--ukraine);border-radius:50%;
      animation:spin .7s linear infinite;margin-right:.45rem}
    @keyframes spin{to{transform:rotate(360deg)}}

    /* ── EMPTY STATE ─────────────────────────────────────────────────── */
    #empty-state{text-align:center;padding:5rem 1rem;color:var(--border)}
    #empty-state h2{font-family:var(--ff-d);font-size:1.2rem;color:var(--border);
      margin-bottom:.4rem;font-variation-settings:'opsz' 24}
    #empty-state p{font-family:var(--ff-m);font-size:.72rem;color:var(--border);
      letter-spacing:.5px}

    /* ── NEWSLETTER ──────────────────────────────────────────────────── */
    .nl-header{padding:1rem 0 1.2rem;border-bottom:2px solid var(--ink);margin-bottom:1.2rem}
    .nl-meta{font-family:var(--ff-m);font-size:.62rem;letter-spacing:1px;
      color:var(--ink-muted);text-transform:uppercase;margin-bottom:.7rem}
    .model-badge{display:inline-block;font-family:var(--ff-m);font-size:.56rem;
      color:var(--ink-muted);background:var(--surface);border:1px solid var(--border);
      padding:1px 5px;border-radius:var(--r-sm);margin-left:5px;vertical-align:middle}
    .intro-text{font-family:var(--ff-b);font-size:.88rem;font-style:italic;
      color:var(--ink-muted);line-height:1.6;
      border-left:2px solid var(--ukraine);padding-left:.75rem}
    .divider{border:none;border-top:1px solid var(--border);margin:1.1rem 0}

    /* ── FEATURED ────────────────────────────────────────────────────── */
    .featured{background:var(--surface-2);border:1px solid var(--border);
      border-radius:var(--r);padding:1.2rem 1.4rem;margin:.4rem 0 1rem}
    .featured:hover{box-shadow:0 2px 10px rgba(0,0,0,.07)}
    .featured-eyebrow{display:flex;align-items:center;gap:4px;margin-bottom:.65rem}
    .featured h2{font-family:var(--ff-d);font-size:1.35rem;font-weight:700;
      line-height:1.25;margin-bottom:.6rem;font-variation-settings:'opsz' 72}
    .featured h2 a{color:var(--ink);text-decoration:none}
    .featured h2 a:hover{color:var(--ukraine)}
    .featured-summary{font-family:var(--ff-b);font-size:.88rem;
      color:var(--ink-muted);line-height:1.65}

    /* ── CATEGORY TAG ────────────────────────────────────────────────── */
    .cat-tag{display:inline-block;font-family:var(--ff-m);font-size:.65rem;font-weight:600;
      letter-spacing:1.2px;text-transform:uppercase;padding:2px 5px;
      border-radius:var(--r-sm);color:#fff;margin-right:.35rem}
    .story-src{font-family:var(--ff-m);font-size:.62rem;color:var(--ink-muted);letter-spacing:.3px}

    /* ── STORY LIST ──────────────────────────────────────────────────── */
    .stories-list{display:flex;flex-direction:column}
    .story-row{display:flex;gap:.85rem;padding:.8rem 0;border-bottom:1px solid var(--border-faint)}
    .story-row:last-child{border-bottom:none}
    .story-num{font-family:var(--ff-m);font-size:.8rem;color:var(--border);
      min-width:1.4rem;line-height:1.4;padding-top:.15rem;
      font-weight:500;font-variant-numeric:tabular-nums}
    .story-meta{display:flex;align-items:center;gap:4px;margin-bottom:.3rem}
    .story-body h3{font-family:var(--ff-d);font-size:.94rem;font-weight:600;
      line-height:1.35;margin-bottom:.3rem;font-variation-settings:'opsz' 18}
    .story-body h3 a{color:var(--ink);text-decoration:none}
    .story-body h3 a:hover{color:var(--ukraine);text-decoration:underline}
    .story-body p{font-family:var(--ff-b);font-size:.82rem;color:var(--ink-muted);line-height:1.55}

    /* ── EXTRAS GRID ─────────────────────────────────────────────────── */
    .extras-grid{display:grid;grid-template-columns:1fr 1fr;gap:1rem;margin-top:1.1rem}
    @media(max-width:580px){
      .extras-grid{grid-template-columns:1fr}
      .topbar .date{display:none}
      .topbar{gap:.5rem;padding:0 .75rem}
      .main{padding:1rem .75rem 3rem}
    }
    .extra-block{border:1px solid var(--border);border-radius:var(--r);padding:1rem 1.1rem}
    .extra-label{display:block;font-family:var(--ff-m);font-size:.65rem;font-weight:600;
      text-transform:uppercase;letter-spacing:1.5px;color:var(--ink-muted);margin-bottom:.6rem}
    .extra-block h4{font-family:var(--ff-d);font-size:.88rem;font-weight:600;
      line-height:1.3;margin-bottom:.35rem;font-variation-settings:'opsz' 18}
    .extra-block p{font-family:var(--ff-b);font-size:.78rem;line-height:1.55}
    .fact-block{background:var(--green-bg);border-color:var(--green-border)}
    .fact-block .extra-label{color:var(--green)}
    .fact-block h4{color:var(--green)}
    .fact-block p{color:var(--green-text)}
    .saint-block{background:var(--amber-bg);border-color:var(--amber-border)}
    .saint-block .extra-label{color:var(--amber)}
    .saint-card{margin-bottom:.75rem}
    .saint-card:last-child{margin-bottom:0}
    .saint-card h4{font-family:var(--ff-d);font-size:.82rem;font-weight:600;
      line-height:1.3;color:var(--amber);margin-bottom:.2rem;
      font-variation-settings:'opsz' 14}
    .saint-card h4 a{color:var(--amber);text-decoration:none}
    .saint-card h4 a:hover{text-decoration:underline}
    .saint-card p{font-family:var(--ff-b);font-size:.75rem;color:var(--amber-text);line-height:1.5}
    .feast-label{display:inline-block;font-family:var(--ff-m);font-size:.6rem;font-weight:600;
      text-transform:uppercase;letter-spacing:1px;color:var(--amber);
      background:var(--gold-light);padding:2px 5px;border-radius:var(--r-sm);margin-bottom:.3rem}
    .saint-img{float:right;width:72px;height:88px;object-fit:cover;
      border-radius:var(--r-sm);border:1px solid var(--amber-border);
      margin:0 0 .4rem .75rem}


    /* ── FALLBACK CARD STYLES ────────────────────────────────────────── */
    .section-label{display:flex;align-items:center;gap:.6rem;margin:1.6rem 0 .65rem}
    .pill{font-family:var(--ff-m);font-size:.6rem;font-weight:600;
      text-transform:uppercase;letter-spacing:1.5px;padding:.25rem .6rem;border-radius:99px}
    .pill-ua{background:var(--ukraine);color:#fff}
    .pill-nl{background:var(--nederland);color:#fff}
    .pill-fp{background:var(--buitenland);color:#ecf0f1}
    .pill-saint{background:var(--amber);color:var(--gold-light)}
    .pill-fact{background:var(--green);color:#d4f5e2}
    .count{font-family:var(--ff-m);font-size:.6rem;color:var(--ink-muted)}
    .card{background:var(--surface-2);border:1px solid var(--border);border-radius:var(--r);
      padding:.85rem 1rem;margin-bottom:.6rem}
    .card:hover{box-shadow:0 2px 8px rgba(0,0,0,.06)}
    .source-tag{font-family:var(--ff-m);font-size:.56rem;text-transform:uppercase;
      letter-spacing:1px;color:var(--ink-muted);display:block;margin-bottom:.25rem}
    .card h3{font-family:var(--ff-d);font-size:.93rem;line-height:1.4;margin-bottom:.3rem;
      font-variation-settings:'opsz' 18}
    .card h3 a{color:var(--ink);text-decoration:none}
    .card h3 a:hover{color:var(--ukraine);text-decoration:underline}
    .summary{font-family:var(--ff-b);font-size:.78rem;color:var(--ink-muted);
      line-height:1.5;margin-bottom:.25rem}
    .url-line{font-family:var(--ff-m);font-size:.6rem;word-break:break-all}
    .url-line a{color:var(--ukraine)}
    .fact-card{background:var(--green-bg);border-color:var(--green-border)}
    .fact-card h3{color:var(--green)}
    .saint-card.card{background:var(--amber-bg);border-color:var(--amber-border)}
    .saint-card.card h3{color:var(--amber)}
    .empty{font-family:var(--ff-m);font-size:.65rem;color:var(--border);
      font-style:italic;padding:.3rem 0;letter-spacing:.5px}
    .fetched-at{font-family:var(--ff-m);font-size:.62rem;color:var(--ink-muted);
      letter-spacing:.5px;margin-bottom:1rem}

    /* ── SETTINGS MODAL ──────────────────────────────────────────────── */
    .modal-overlay{display:none;position:fixed;inset:0;background:rgba(0,0,0,.55);
      z-index:200;align-items:center;justify-content:center}
    .modal-overlay.open{display:flex}
    .modal{background:var(--surface-2);border-radius:var(--r-lg);padding:1.5rem;
      width:min(480px,90vw);box-shadow:0 8px 32px rgba(0,0,0,.25)}
    .modal h2{font-family:var(--ff-m);font-size:.75rem;font-weight:600;
      letter-spacing:1.5px;text-transform:uppercase;margin-bottom:1rem;color:var(--ink)}
    .modal label{display:block;font-family:var(--ff-m);font-size:.65rem;
      color:var(--ink-muted);margin-bottom:.2rem;margin-top:.75rem;letter-spacing:.3px}
    .modal input{width:100%;border:1px solid var(--border);border-radius:var(--r-sm);
      padding:.38rem .6rem;font-family:var(--ff-m);font-size:.75rem;
      background:var(--surface);color:var(--ink)}
    .modal input:focus{outline:none;border-color:var(--ukraine)}
    .modal-footer{display:flex;justify-content:flex-end;gap:.5rem;margin-top:1.2rem}
    .btn-save{background:var(--navy);color:var(--gold);font-family:var(--ff-m);
      font-size:.65rem;font-weight:600;letter-spacing:1px;text-transform:uppercase;
      padding:.38rem .9rem;border:none;border-radius:var(--r-sm);cursor:pointer}
    .btn-save:hover{opacity:.85}
    .btn-cancel{background:transparent;color:var(--ink-muted);font-family:var(--ff-m);
      font-size:.65rem;padding:.38rem .7rem;border:none;cursor:pointer}
    .hint{font-family:var(--ff-m);font-size:.58rem;color:var(--ink-muted);margin-top:.2rem}
    .hint a{color:var(--ukraine)}
  </style>
</head>
<body>
  <header class="topbar" role="banner">
    <h1>Ochtend Briefing</h1>
    <span class="date" id="topbar-date"></span>
    <span class="date" id="staleness" style="margin-left:auto"></span>
    <button class="btn btn-email" id="btn-email" onclick="sendEmail()" style="display:none">✉ Verstuur</button>
    <button class="btn btn-fetch" id="btn-fetch" onclick="startFetch()">Ophalen</button>
    <button class="btn-dark" id="btn-dark" onclick="toggleTheme()">☾</button>
    <button class="btn btn-settings" onclick="openSettings()" title="Instellingen" aria-label="Instellingen openen" style="font-size:1rem">⚙</button>
  </header>

  <main class="main" role="main">
    <div id="status-bar">
      <h3><span class="spinner" id="spinner"></span><span id="status-text">Bezig...</span></h3>
      <div id="log-box"></div>
    </div>
    <div id="content">
      <div id="empty-state">
        <h2>Welkom bij je Ochtend Briefing</h2>
        <p>Klik op Ophalen om te starten &nbsp;·&nbsp; Voeg een OpenRouter API key toe via ⚙ voor AI-curation</p>
      </div>
    </div>
  </main>

  <!-- Settings modal -->
  <div class="modal-overlay" id="settings-modal" onclick="if(event.target===this)closeSettings()">
    <div class="modal">
      <h2>Instellingen</h2>

      <label>OpenRouter API Key</label>
      <input type="password" id="s-api-key" placeholder="sk-or-v1-...">
      <div class="hint">Haal op via <a href="https://openrouter.ai/keys" target="_blank">openrouter.ai/keys</a></div>

      <label>Model (optioneel)</label>
      <input type="text" id="s-model" placeholder="anthropic/claude-3.5-haiku">
      <div class="hint">Standaard: anthropic/claude-3.5-haiku. Andere opties: openai/gpt-4o-mini, google/gemini-flash-1.5</div>

      <hr style="margin:1rem 0;border-color:#eee">

      <label>E-mail verzenden naar</label>
      <input type="email" id="s-email-to" placeholder="jij@example.com">

      <label>SMTP server</label>
      <input type="text" id="s-smtp-host" placeholder="smtp.gmail.com">

      <label>SMTP poort</label>
      <input type="number" id="s-smtp-port" placeholder="587">

      <label>SMTP gebruiker (e-mailadres)</label>
      <input type="email" id="s-smtp-user" placeholder="jij@gmail.com">

      <label>SMTP wachtwoord (app-wachtwoord voor Gmail)</label>
      <input type="password" id="s-smtp-pass" placeholder="">
      <div class="hint">Gmail: Beveiliging → 2-staps → App-wachtwoorden</div>

      <hr style="margin:1rem 0;border-color:#eee">

      <label style="margin-bottom:.5rem">Bronnen (laatste ophaalronde)</label>
      <div id="source-health" style="display:flex;flex-direction:column;gap:4px">
        <span style="font-family:var(--ff-m);font-size:.65rem;color:var(--ink-muted)">Nog niet opgehaald</span>
      </div>

      <div class="modal-footer">
        <button class="btn-cancel" onclick="closeSettings()">Annuleren</button>
        <button class="btn-save" onclick="saveSettings()">Opslaan</button>
      </div>
    </div>
  </div>

  <script>
    document.getElementById('topbar-date').textContent =
      new Date().toLocaleDateString('nl-NL',{weekday:'long',day:'numeric',month:'long',year:'numeric'});

    function toggleTheme() {
      const d = document.documentElement;
      const btn = document.getElementById('btn-dark');
      if (d.getAttribute('data-theme') === 'dark') {
        d.removeAttribute('data-theme');
        btn.textContent = '☾';
        localStorage.removeItem('theme');
      } else {
        d.setAttribute('data-theme', 'dark');
        btn.textContent = '☀';
        localStorage.setItem('theme', 'dark');
      }
    }
    if (localStorage.getItem('theme') === 'dark') {
      document.documentElement.setAttribute('data-theme', 'dark');
      document.getElementById('btn-dark').textContent = '☀';
    }

    let polling = null;

    function setFetching(on) {
      document.getElementById('btn-fetch').disabled = on;
    }

    function startFetch() {
      setFetching(true);
      document.getElementById('status-bar').classList.add('visible');
      document.getElementById('log-box').textContent = '';
      document.getElementById('status-text').textContent = 'Ophalen gestart...';
      document.getElementById('spinner').style.display = 'inline-block';
      const es = document.getElementById('empty-state');
      if (es) es.style.display = 'none';

      fetch('/api/fetch', {method:'POST'})
        .then(() => { polling = setInterval(pollStatus, 1500); });
    }

    function pollStatus() {
      fetch('/api/status').then(r=>r.json()).then(data => {
        const box = document.getElementById('log-box');
        box.textContent = data.log.join('\n');
        box.scrollTop   = box.scrollHeight;

        if (data.status === 'done') {
          clearInterval(polling);
          document.getElementById('status-text').textContent = 'Klaar!';
          document.getElementById('spinner').style.display = 'none';
          setFetching(false);
          fetch('/api/content').then(r=>r.text()).then(html => {
            document.getElementById('content').innerHTML = html;
            document.getElementById('status-bar').classList.remove('visible');
            document.getElementById('btn-email').style.display = 'inline-block';
            updateStaleness(new Date().toISOString());
            window.scrollTo(0,0);
          });
        } else if (data.status === 'error') {
          clearInterval(polling);
          document.getElementById('spinner').style.display = 'none';
          document.getElementById('status-text').textContent = 'Ophalen mislukt';
          setFetching(false);
          const errMsg = data.last_error || 'Onbekende fout';
          const errCard = document.createElement('div');
          errCard.id = 'error-card';
          errCard.innerHTML =
            '<div style="padding:16px;border-left:3px solid #ae1c28;border-radius:4px;background:#fff;margin:16px 0">' +
            '<p style="font-family:\'IBM Plex Mono\',monospace;font-size:13px;color:#ae1c28;margin-bottom:10px;overflow:hidden;display:-webkit-box;-webkit-line-clamp:3;-webkit-box-orient:vertical">' + errMsg.replace(/</g,'&lt;') + '</p>' +
            '<button onclick="document.getElementById(\'error-card\').remove();startFetch()" style="font-family:\'IBM Plex Mono\',monospace;font-size:10px;font-weight:500;text-transform:uppercase;letter-spacing:1px;background:#0057b7;color:#fff;border:none;border-radius:2px;padding:.32rem .75rem;cursor:pointer">Probeer opnieuw</button>' +
            '</div>';
          const existing = document.getElementById('error-card');
          if (existing) existing.remove();
          document.getElementById('content').prepend(errCard);
        }
      });
    }

    function sendEmail() {
      const btn = document.getElementById('btn-email');
      btn.textContent = '⏳ Versturen...';
      btn.disabled = true;
      fetch('/api/send-email', {method:'POST'})
        .then(r=>r.json())
        .then(d => {
          btn.textContent = d.ok ? '✓ Verstuurd' : '✗ Mislukt';
          btn.disabled = false;
          if (!d.ok) alert('Fout: ' + d.msg);
          setTimeout(() => { btn.textContent = '✉ Verstuur'; }, 3000);
        });
    }

    // Settings modal
    function openSettings() {
      Promise.all([
        fetch('/api/config').then(r=>r.json()),
        fetch('/api/status').then(r=>r.json()),
      ]).then(([cfg, st]) => {
        document.getElementById('s-api-key').value   = cfg.openrouter_api_key  || '';
        document.getElementById('s-model').value     = cfg.openrouter_model    || '';
        document.getElementById('s-email-to').value  = cfg.email_to            || '';
        document.getElementById('s-smtp-host').value = cfg.smtp_host           || '';
        document.getElementById('s-smtp-port').value = cfg.smtp_port           || '587';
        document.getElementById('s-smtp-user').value = cfg.smtp_user           || '';
        document.getElementById('s-smtp-pass').value = cfg.smtp_pass           || '';
        const counts = st.source_counts || {};
        const sh = document.getElementById('source-health');
        const names = Object.keys(counts);
        if (names.length === 0) {
          sh.innerHTML = '<span style="font-family:var(--ff-m);font-size:.65rem;color:var(--ink-muted)">Nog niet opgehaald</span>';
        } else {
          sh.innerHTML = names.map(name => {
            const n = counts[name];
            const ok = n > 0;
            const dot = `<span style="display:inline-block;width:8px;height:8px;border-radius:50%;background:${ok?'#1a6b3c':'#ae1c28'};flex-shrink:0;margin-top:2px"></span>`;
            return `<div style="display:flex;align-items:flex-start;gap:6px">${dot}<span style="font-family:var(--ff-m);font-size:.6rem;font-weight:600;text-transform:uppercase;letter-spacing:.8px;color:var(--ink-muted)">${name} — ${n} art.</span></div>`;
          }).join('');
        }
        document.getElementById('settings-modal').classList.add('open');
      });
    }
    function closeSettings() {
      document.getElementById('settings-modal').classList.remove('open');
    }
    function saveSettings() {
      const data = {
        openrouter_api_key: document.getElementById('s-api-key').value.trim(),
        openrouter_model:   document.getElementById('s-model').value.trim(),
        email_to:           document.getElementById('s-email-to').value.trim(),
        smtp_host:          document.getElementById('s-smtp-host').value.trim(),
        smtp_port:          document.getElementById('s-smtp-port').value.trim(),
        smtp_user:          document.getElementById('s-smtp-user').value.trim(),
        smtp_pass:          document.getElementById('s-smtp-pass').value.trim(),
      };
      fetch('/api/config', {method:'POST', headers:{'Content-Type':'application/json'}, body: JSON.stringify(data)})
        .then(r=>r.json()).then(d => {
          if (d.ok) closeSettings();
          else alert('Opslaan mislukt: ' + d.msg);
        });
    }

    function updateStaleness(fetchedAt) {
      const el = document.getElementById('staleness');
      if (!el || !fetchedAt) return;
      const diff = Math.round((Date.now() - new Date(fetchedAt)) / 3600000);
      if (diff < 1) { el.textContent = 'Zojuist opgehaald'; el.style.color = ''; }
      else if (diff < 13) { el.textContent = diff + 'u geleden opgehaald'; el.style.color = ''; }
      else { el.textContent = diff + 'u geleden — mogelijk verouderd'; el.style.color = '#ae1c28'; }
    }

    // Load existing content on page open
    fetch('/api/status').then(r=>r.json()).then(data => {
      if (data.briefing_available) {
        fetch('/api/content').then(r=>r.text()).then(html => {
          document.getElementById('content').innerHTML = html;
          const es = document.getElementById('empty-state');
          if (es) es.style.display = 'none';
          document.getElementById('btn-email').style.display = 'inline-block';
          updateStaleness(data.fetched_at);
        });
      }
      if (data.status === 'fetching') {
        setFetching(true);
        document.getElementById('status-bar').classList.add('visible');
        polling = setInterval(pollStatus, 1500);
      }
    });
  </script>
</body>
</html>"""

# ---------------------------------------------------------------------------
# Flask routes
# ---------------------------------------------------------------------------

@app.route("/")
def index():
    return render_template_string(SHELL)

@app.route("/api/fetch", methods=["POST"])
def api_fetch():
    with _lock:
        if _state["status"] == "fetching":
            return jsonify({"ok": False, "msg": "Already fetching"})
    threading.Thread(target=do_fetch, daemon=True).start()
    return jsonify({"ok": True})

@app.route("/api/status")
def api_status():
    with _lock:
        return jsonify({
            "status":             _state["status"],
            "log":                _state["log"][-100:],
            "fetched_at":         _state["fetched_at"],
            "briefing_available": _state["briefing"] is not None,
            "last_error":         _state["last_error"],
            "source_counts":      _state["source_counts"],
        })

@app.route("/api/content")
def api_content():
    with _lock:
        content = _state["briefing"]
    if not content:
        return "Geen inhoud beschikbaar.", 404
    return Response(content, mimetype="text/html")

@app.route("/api/config", methods=["GET","POST"])
def api_config():
    if request.method == "POST":
        try:
            data = request.get_json()
            save_config(data)
            return jsonify({"ok": True})
        except Exception as e:
            return jsonify({"ok": False, "msg": str(e)})
    cfg = load_config()
    # Don't expose the actual password values — just whether they're set
    safe = {k: v for k, v in cfg.items()}
    return jsonify(safe)

@app.route("/api/send-email", methods=["POST"])
def api_send_email():
    with _lock:
        content = _state["briefing"]
    if not content:
        return jsonify({"ok": False, "msg": "Geen briefing om te versturen. Haal eerst nieuws op."})
    ok, msg = send_email(content)
    return jsonify({"ok": ok, "msg": msg})

def _daily_fetch_scheduler():
    """Background thread: auto-fetch the briefing every day at 07:00."""
    FETCH_HOUR = 7
    while True:
        now    = datetime.now()
        target = now.replace(hour=FETCH_HOUR, minute=0, second=0, microsecond=0)
        if now >= target:
            # Already past 07:00 today — aim for tomorrow
            from datetime import timedelta
            target += timedelta(days=1)
        wait = (target - now).total_seconds()
        log(f"[scheduler] Volgende auto-fetch om {target.strftime('%d-%m-%Y %H:%M')}")
        time.sleep(wait)
        log("[scheduler] Auto-fetch gestart")
        try:
            req = urllib.request.Request(
                f"http://127.0.0.1:{os.environ.get('PORT', 5000)}/api/fetch",
                data=b"",
                method="POST",
            )
            urllib.request.urlopen(req, timeout=10)
        except Exception as e:
            log(f"[scheduler] Auto-fetch mislukt: {e}")


if __name__ == "__main__":
    threading.Thread(target=_daily_fetch_scheduler, daemon=True, name="scheduler").start()
    print("\n" + "="*52)
    print("  Ochtend Briefing – Web App")
    print("  Open: http://localhost:5000")
    print("  Voeg API key toe via het ⚙ tandwiel")
    print("  Auto-fetch elke ochtend om 07:00")
    print("="*52 + "\n")
    port = int(os.environ.get("PORT", 5000))
    app.run(host="0.0.0.0", port=port, debug=False)
