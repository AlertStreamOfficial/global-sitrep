"""GLOBAL SITREP fetcher.

Reads each RSS/Atom feed in FEEDS, works out which country each item is about,
adds a short brief from the feed's own summary, and optionally adds an AI summary.
Writes alerts.json next to index.html. Uses only the Python standard library.
Feeds with an empty url are skipped (for example, Google Alerts feeds until you add their URLs).

AI summaries need an Anthropic API key in the environment variable ANTHROPIC_API_KEY.
Without it, the script still runs and just leaves the AI summary empty.
"""
import json
import os
import re
import time
import urllib.request
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from html import unescape

# (feed id, feed URL, categories it feeds, default country or None)
FEEDS = [
    ("bbc-world",   "https://feeds.bbci.co.uk/news/world/rss.xml", ["SURGE", "REGIONAL", "POLITICS"], None),
    ("aj-all",      "https://www.aljazeera.com/xml/rss/all.xml", ["SURGE", "CONFLICT", "REGIONAL"], None),
    ("reliefweb",   "https://reliefweb.int/updates/rss.xml", ["CONFLICT", "REGIONAL"], None),
    ("gdacs",       "https://www.gdacs.org/xml/rss.xml", ["SURGE", "REGIONAL"], None),
    ("nws-us",      "https://alerts.weather.gov/cap/us.php?x=0", ["SURGE", "REGIONAL"], "United States"),
    ("cisa",        "https://www.cisa.gov/cybersecurity-advisories/all.xml", ["SURGE", "CYBER"], "United States"),
    ("thn",         "https://feeds.feedburner.com/TheHackersNews", ["CYBER"], None),
    ("bleeping",    "https://www.bleepingcomputer.com/feed/", ["CYBER"], None),
    # Google Alerts RSS links are read from GitHub secrets, so they stay out of the public code.
    # Four Google Alerts feeds, all filed under TERRORISM. Same feed id so the source name stays "Google Alerts: terrorism".
    ("ga-terror",   os.environ.get("GA_SUICIDEATTACK_URL", ""),    ["TERRORISM"], None),
    ("ga-terror",   os.environ.get("GA_BOMBING_URL", ""),          ["TERRORISM"], None),
    ("ga-terror",   os.environ.get("GA_TERRORISM_URL", ""),        ["TERRORISM"], None),
    ("ga-terror",   os.environ.get("GA_TERRORISTATTACK_URL", ""),  ["TERRORISM"], None),
]

MAX_ITEMS = 300

# AI summaries: model and a cap on how many new summaries one run may create (controls cost).
API_KEY = os.environ.get("ANTHROPIC_API_KEY", "")
MODEL = "claude-haiku-5-5"
MAX_NEW_SUMMARIES = 100
CACHE = {}          # link -> AI summary from the previous alerts.json, so old items are not re-summarized
new_summaries = 0

# Region -> countries. Keep in step with the COUNTRIES list in index.html.
COUNTRIES = {
    "North America": ["Canada", "Mexico", "United States"],
    "Central America & Caribbean": ["Antigua and Barbuda", "Bahamas", "Barbados", "Belize", "Costa Rica", "Cuba", "Dominica", "Dominican Republic", "El Salvador", "Grenada", "Guatemala", "Haiti", "Honduras", "Jamaica", "Nicaragua", "Panama", "Saint Kitts and Nevis", "Saint Lucia", "Saint Vincent and the Grenadines", "Trinidad and Tobago"],
    "South America": ["Argentina", "Bolivia", "Brazil", "Chile", "Colombia", "Ecuador", "Guyana", "Paraguay", "Peru", "Suriname", "Uruguay", "Venezuela"],
    "Europe": ["Albania", "Andorra", "Austria", "Belarus", "Belgium", "Bosnia and Herzegovina", "Bulgaria", "Croatia", "Cyprus", "Czechia", "Denmark", "Estonia", "Finland", "France", "Germany", "Greece", "Hungary", "Iceland", "Ireland", "Italy", "Kosovo", "Latvia", "Liechtenstein", "Lithuania", "Luxembourg", "Malta", "Moldova", "Monaco", "Montenegro", "Netherlands", "North Macedonia", "Norway", "Poland", "Portugal", "Romania", "Russia", "San Marino", "Serbia", "Slovakia", "Slovenia", "Spain", "Sweden", "Switzerland", "Ukraine", "United Kingdom", "Vatican City"],
    "Africa": ["Algeria", "Angola", "Benin", "Botswana", "Burkina Faso", "Burundi", "Cabo Verde", "Cameroon", "Central African Republic", "Chad", "Comoros", "Democratic Republic of the Congo", "Republic of the Congo", "Côte d'Ivoire", "Djibouti", "Egypt", "Equatorial Guinea", "Eritrea", "Eswatini", "Ethiopia", "Gabon", "Gambia", "Ghana", "Guinea", "Guinea-Bissau", "Kenya", "Lesotho", "Liberia", "Libya", "Madagascar", "Malawi", "Mali", "Mauritania", "Mauritius", "Morocco", "Mozambique", "Namibia", "Niger", "Nigeria", "Rwanda", "São Tomé and Príncipe", "Senegal", "Seychelles", "Sierra Leone", "Somalia", "South Africa", "South Sudan", "Sudan", "Tanzania", "Togo", "Tunisia", "Uganda", "Zambia", "Zimbabwe"],
    "Middle East": ["Bahrain", "Iran", "Iraq", "Israel", "Jordan", "Kuwait", "Lebanon", "Oman", "Palestine", "Qatar", "Saudi Arabia", "Syria", "Turkey", "United Arab Emirates", "Yemen"],
    "Asia": ["Afghanistan", "Armenia", "Azerbaijan", "Bangladesh", "Bhutan", "Brunei", "Cambodia", "China", "Georgia", "India", "Indonesia", "Japan", "Kazakhstan", "Kyrgyzstan", "Laos", "Malaysia", "Maldives", "Mongolia", "Myanmar", "Nepal", "North Korea", "Pakistan", "Philippines", "Singapore", "South Korea", "Sri Lanka", "Taiwan", "Tajikistan", "Thailand", "Timor-Leste", "Turkmenistan", "Uzbekistan", "Vietnam"],
    "Oceania": ["Australia", "Fiji", "Kiribati", "Marshall Islands", "Micronesia", "Nauru", "New Zealand", "Palau", "Papua New Guinea", "Samoa", "Solomon Islands", "Tonga", "Tuvalu", "Vanuatu"],
}

# Other names a headline may use for a country: demonyms, capitals, big cities, short forms.
ALIASES = {
    "United States": ["US", "USA", "U.S.", "U.S.A.", "United States of America"],
    "United Kingdom": ["UK", "Britain", "Great Britain", "England", "Scotland", "Wales", "British"],
    "United Arab Emirates": ["UAE", "Dubai", "Abu Dhabi"],
    "Russia": ["Russian", "Moscow"],
    "Ukraine": ["Ukrainian", "Kyiv", "Kiev"],
    "China": ["Chinese", "Beijing"],
    "Israel": ["Israeli", "Tel Aviv"],
    "Palestine": ["Palestinian", "Gaza", "West Bank"],
    "Iran": ["Iranian", "Tehran"],
    "Iraq": ["Iraqi", "Baghdad"],
    "Syria": ["Syrian", "Damascus"],
    "Turkey": ["Turkish", "Ankara", "Istanbul"],
    "Saudi Arabia": ["Saudi", "Riyadh"],
    "North Korea": ["Pyongyang"],
    "South Korea": ["Seoul"],
    "Taiwan": ["Taiwanese", "Taipei"],
    "Japan": ["Japanese", "Tokyo"],
    "India": ["Indian", "New Delhi", "Mumbai"],
    "Pakistan": ["Pakistani", "Islamabad"],
    "Afghanistan": ["Afghan", "Kabul"],
    "Philippines": ["Philippine", "Filipino", "Manila"],
    "Sudan": ["Sudanese", "Khartoum"],
    "Mexico": ["Mexican"],
    "France": ["French", "Paris"],
    "Germany": ["German", "Berlin"],
    "Italy": ["Italian", "Rome"],
    "Spain": ["Spanish", "Madrid"],
    "Canada": ["Canadian", "Ottawa"],
    "Brazil": ["Brazilian"],
    "Nigeria": ["Nigerian", "Lagos"],
    "Egypt": ["Egyptian", "Cairo"],
    "South Africa": ["South African"],
    "Democratic Republic of the Congo": ["DRC", "DR Congo", "Congolese"],
}

# Build one pattern covering every name and alias, longest first, so
# "Papua New Guinea" wins over "Guinea" and "Niger" does not match "Nigeria".
VARIANT_TO_COUNTRY = {}
for _region, _names in COUNTRIES.items():
    for _name in _names:
        VARIANT_TO_COUNTRY[_name] = _name
for _name, _alts in ALIASES.items():
    for _alt in _alts:
        VARIANT_TO_COUNTRY[_alt] = _name
COUNTRY_REGION = {c: r for r, names in COUNTRIES.items() for c in names}
_variants = sorted(VARIANT_TO_COUNTRY, key=len, reverse=True)
COUNTRY_PATTERN = re.compile(
    r"(?<![A-Za-z])(" + "|".join(re.escape(v) for v in _variants) + r")(?![A-Za-z])"
)


# Broad news feeds publish everything, so their stories are tagged by content, not by feed.
# Specialized feeds (cyber, weather, terrorism) keep the tags set in FEEDS.
KEYWORD_FEEDS = {"bbc-world", "aj-all"}
KEYWORD_TAGS = {
    "CONFLICT": r"war|warfare|airstrike|air strike|shelling|troops|military|clashes|ceasefire|offensive|missile|drone strike|invasion|casualties|killed",
    "POLITICS": r"election|parliament|minister|government|president|prime minister|sanctions|treaty|summit|vote|lawmakers|congress|cabinet|coalition|referendum|diplomat",
    "REGIONAL": r"flood|flooding|earthquake|typhoon|hurricane|cyclone|tsunami|wildfire|storm|drought|eruption|landslide|humanitarian|displacement|evacuat\w*",
    "CYBER": r"hack\w*|cyber\w*|ransomware|malware|data breach|phishing|vulnerabilit\w*|zero-day|botnet|ddos",
    "TERRORISM": r"terror\w*|bombing|bomb|explosive\w*|extremist\w*|hostage\w*|suicide attack|plot",
}
KEYWORD_PATTERNS = {tag: re.compile(rf"\b(?:{pattern})\b", re.I) for tag, pattern in KEYWORD_TAGS.items()}


def keyword_tags(text):
    """Return the categories whose keywords appear in the text."""
    return [tag for tag, pattern in KEYWORD_PATTERNS.items() if pattern.search(text or "")]


def find_country(text):
    """Return the country the text mentions first, or None."""
    match = COUNTRY_PATTERN.search(text or "")
    return VARIANT_TO_COUNTRY[match.group(1)] if match else None


def fetch(url):
    req = urllib.request.Request(url, headers={"User-Agent": "GLOBAL-SITREP/1.0"})
    with urllib.request.urlopen(req, timeout=30) as resp:
        return resp.read()


def local(tag):
    return tag.split("}")[-1]


def entries(xml_bytes):
    """Return a list of dicts for RSS <item> or Atom <entry> elements."""
    root = ET.fromstring(xml_bytes)
    out = []
    for el in root.iter():
        if local(el.tag) not in ("item", "entry"):
            continue
        d = {}
        for child in el:
            name = local(child.tag)
            if name == "link":
                d["link"] = child.get("href") or (child.text or "").strip()
            else:
                d[name] = (child.text or "").strip()
        out.append(d)
    return out


def strip_html(text):
    return re.sub(r"<[^>]+>", " ", text or "")


def clean_text(text):
    """Remove HTML tags (such as the <b> tags Google Alerts adds), decode entities, and tidy spacing."""
    return re.sub(r"\s+", " ", unescape(strip_html(text or ""))).strip()


def make_brief(text, limit=280):
    """A short excerpt of the feed's own summary, cut at a word boundary."""
    text = re.sub(r"\s+", " ", unescape(text or "")).strip()
    if len(text) <= limit:
        return text
    return text[:limit].rsplit(" ", 1)[0] + "…"


def ai_summary(title, brief):
    """Ask Claude for a two-sentence summary based only on the headline and excerpt."""
    prompt = (
        f"Headline: {title}\n"
        f"Excerpt: {brief or '(none provided)'}\n\n"
        "Write a two-sentence factual summary using only the headline and excerpt. "
        "If there is no excerpt, summarize only what the headline states, in one sentence. Do not speculate."
    )
    body = {"model": MODEL, "max_tokens": 150, "messages": [{"role": "user", "content": prompt}]}
    req = urllib.request.Request(
        "https://api.anthropic.com/v1/messages",
        data=json.dumps(body).encode("utf-8"),
        headers={"x-api-key": API_KEY, "anthropic-version": "2023-06-01", "content-type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=60) as resp:
            data = json.loads(resp.read())
        text = "".join(b.get("text", "") for b in data.get("content", []) if b.get("type") == "text").strip()
        if not text:
            print(f"empty AI response for: {title}")
        return text
    except Exception as err:  # a failed summary should not stop the run
        print(f"AI summary failed: {err}")
        return ""


def summarize(link, title, brief):
    """Reuse a cached summary, or create one if the key is set and the per-run cap allows."""
    global new_summaries
    if link in CACHE:
        return CACHE[link]
    if not API_KEY or new_summaries >= MAX_NEW_SUMMARIES:
        return ""
    new_summaries += 1
    return ai_summary(title, brief)


def load_cache():
    """Read the previous alerts.json so existing summaries are kept, not regenerated."""
    try:
        with open("alerts.json", encoding="utf-8") as f:
            return {a["url"]: a["ai_summary"] for a in json.load(f) if a.get("ai_summary")}
    except (OSError, ValueError, KeyError):
        return {}


def parse_time(text):
    if not text:
        return None
    try:
        when = parsedate_to_datetime(text)                          # RSS style dates
    except (TypeError, ValueError):
        try:
            when = datetime.fromisoformat(text.replace("Z", "+00:00"))  # Atom style dates
        except ValueError:
            return None
    if when.tzinfo is None:
        when = when.replace(tzinfo=timezone.utc)
    return when.astimezone(timezone.utc)


# ---- DISCORD -----------------------------------------------------------------
# Posts new items to a Discord channel through a webhook (stored in the DISCORD_WEBHOOK_URL secret).
# posted.json records every URL already sent, so nothing is posted twice.
DISCORD_WEBHOOK = os.environ.get("DISCORD_WEBHOOK_URL", "")
# Discord gets stories from every category. The blocked-word list below still keeps out sports and entertainment.
DISCORD_TAGS = {"SURGE", "CONFLICT", "TERRORISM", "REGIONAL", "CYBER", "POLITICS"}
DISCORD_FEEDS = {"gdacs", "nws-us"}   # weather and disaster feeds always go to Discord
# Anything matching these words is kept off Discord, even if it's in a wanted category.
DISCORD_BLOCK = re.compile(
    r"\b(UFC|MMA|boxing|NBA|NFL|NHL|MLB|soccer|football|cricket|tennis|golf|Formula 1|F1|"
    r"Premier League|World Cup|Oscars?|Grammy|celebrity|box office|movie|album|concert)\b",
    re.I,
)
MAX_POSTS_PER_RUN = 10        # keeps a busy run from flooding the channel
MAX_AGE_HOURS = 6             # older items are skipped, not posted late
POSTED_FILE = "posted.json"
FEED_NAMES = {
    "bbc-world": "BBC World", "aj-all": "Al Jazeera", "reliefweb": "ReliefWeb",
    "gdacs": "GDACS Disasters", "nws-us": "NWS Alerts (US)", "cisa": "CISA Advisories",
    "thn": "The Hacker News", "bleeping": "BleepingComputer", "ga-terror": "Google",
}


def load_posted():
    """Return (list of posted URLs, whether the record file already existed)."""
    try:
        with open(POSTED_FILE, encoding="utf-8") as f:
            return json.load(f), True
    except (OSError, ValueError):
        return [], False


def save_posted(urls):
    with open(POSTED_FILE, "w", encoding="utf-8") as f:
        json.dump(urls[-2000:], f, indent=1)


def discord_embed(a):
    summary = a.get("ai_summary") or a.get("brief") or "No summary available."
    feed = FEED_NAMES.get(a["feed"], a["feed"])
    place = a.get("country") or ""
    footer = f"Source: {feed}" + (f" · {place}" if place else "")
    return {
        "title": a["title"][:256],
        "url": a["url"],
        "description": summary[:1000],
        "color": 0xE25D4A,
        "footer": {"text": footer},
        "timestamp": a["time"],
    }


def post_to_discord(alert):
    body = json.dumps({"embeds": [discord_embed(alert)]}).encode("utf-8")
    req = urllib.request.Request(
        DISCORD_WEBHOOK,
        data=body,
        headers={"Content-Type": "application/json", "User-Agent": "GLOBAL-SITREP/1.0"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=20):
            return True
    except Exception as err:  # a failed post is retried on the next run
        print(f"Discord post failed: {err}")
        return False


def discord_wanted(a):
    """True for conflict, terrorism, cyber, and weather stories, unless they match a blocked word."""
    if DISCORD_BLOCK.search(a["title"]) or DISCORD_BLOCK.search(a.get("brief") or ""):
        return False
    return bool(set(a["tags"]) & DISCORD_TAGS) or a["feed"] in DISCORD_FEEDS


def post_new_to_discord(alerts):
    if not DISCORD_WEBHOOK:
        return
    posted, existed = load_posted()
    if not existed:
        # First run: record what is already published without posting it, so the channel isn't flooded.
        save_posted([a["url"] for a in alerts])
        print("Discord: first run, recorded current items without posting")
        return
    posted_set = set(posted)
    now = datetime.now(timezone.utc)
    sent = 0
    for a in sorted(alerts, key=lambda x: x["time"]):  # oldest first
        if a["url"] in posted_set or not discord_wanted(a):
            continue
        if now - datetime.fromisoformat(a["time"]) > timedelta(hours=MAX_AGE_HOURS):
            posted.append(a["url"])
            posted_set.add(a["url"])
            continue
        if sent >= MAX_POSTS_PER_RUN:
            break
        if post_to_discord(a):
            posted.append(a["url"])
            posted_set.add(a["url"])
            sent += 1
            time.sleep(2)  # stay well under Discord's rate limit
    save_posted(posted)
    print(f"Discord: posted {sent} new items")


def main():
    global CACHE
    CACHE = load_cache()
    alerts, seen = [], set()
    for feed_id, url, tags, default_country in FEEDS:
        if not url:
            continue
        try:
            found = entries(fetch(url))[:30]
        except Exception as err:  # one broken feed should not stop the rest
            print(f"skipped {feed_id}: {err}")
            continue
        for e in found:
            title, link = clean_text(e.get("title")), e.get("link")
            if not title or not link or link in seen:
                continue
            seen.add(link)
            # Look in the headline first, then the summary text.
            summary = strip_html(e.get("description") or e.get("summary") or e.get("content"))
            country = find_country(title) or find_country(summary) or default_country
            brief = make_brief(summary)
            item_tags = ["SURGE"] + keyword_tags(f"{title} {summary}") if feed_id in KEYWORD_FEEDS else tags
            when = parse_time(e.get("pubDate") or e.get("updated") or e.get("published"))
            when = when or datetime.now(timezone.utc)
            alerts.append({
                "feed": feed_id,
                "title": title,
                "url": link,
                "time": when.isoformat(),
                "brief": brief,
                "ai_summary": summarize(link, title, brief),
                "tags": item_tags,
                "country": country,
                "region": COUNTRY_REGION.get(country, "Global"),
            })

    alerts.sort(key=lambda a: a["time"], reverse=True)
    alerts = alerts[:MAX_ITEMS]
    with open("alerts.json", "w", encoding="utf-8") as f:
        json.dump(alerts, f, indent=1, ensure_ascii=False)
    post_new_to_discord(alerts)
    with_country = sum(1 for a in alerts if a["country"])
    with_ai = sum(1 for a in alerts if a["ai_summary"])
    print(f"wrote {len(alerts)} items, {with_country} with a country, {with_ai} with an AI summary, {new_summaries} new AI summaries")


if __name__ == "__main__":
    main()
