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
import urllib.request
import xml.etree.ElementTree as ET
from datetime import datetime, timezone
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
MAX_NEW_SUMMARIES = 40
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
        f"Excerpt: {brief}\n\n"
        "Write a two-sentence factual summary using only the headline and excerpt. "
        "If the excerpt is too thin to summarize, say so in one sentence. Do not speculate."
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
        return "".join(b.get("text", "") for b in data.get("content", []) if b.get("type") == "text").strip()
    except Exception as err:  # a failed summary should not stop the run
        print(f"AI summary failed: {err}")
        return ""


def summarize(link, title, brief):
    """Reuse a cached summary, or create one if the key is set and the per-run cap allows."""
    global new_summaries
    if link in CACHE:
        return CACHE[link]
    if not API_KEY or not brief or new_summaries >= MAX_NEW_SUMMARIES:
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
            return None"""GLOBAL SITREP fetcher.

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
import urllib.request
import xml.etree.ElementTree as ET
from datetime import datetime, timezone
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
MAX_NEW_SUMMARIES = 40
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
        f"Excerpt: {brief}\n\n"
        "Write a two-sentence factual summary using only the headline and excerpt. "
        "If the excerpt is too thin to summarize, say so in one sentence. Do not speculate."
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
        return "".join(b.get("text", "") for b in data.get("content", []) if b.get("type") == "text").strip()
    except Exception as err:  # a failed summary should not stop the run
        print(f"AI summary failed: {err}")
        return ""


def summarize(link, title, brief):
    """Reuse a cached summary, or create one if the key is set and the per-run cap allows."""
    global new_summaries
    if link in CACHE:
        return CACHE[link]
    if not API_KEY or not brief or new_summaries >= MAX_NEW_SUMMARIES:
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
            when = parse_time(e.get("pubDate") or e.get("updated") or e.get("published"))
            when = when or datetime.now(timezone.utc)
            alerts.append({
                "feed": feed_id,
                "title": title,
                "url": link,
                "time": when.isoformat(),
                "brief": brief,
                "ai_summary": summarize(link, title, brief),
                "tags": tags,
                "country": country,
                "region": COUNTRY_REGION.get(country, "Global"),
            })

    alerts.sort(key=lambda a: a["time"], reverse=True)
    alerts = alerts[:MAX_ITEMS]
    with open("alerts.json", "w", encoding="utf-8") as f:
        json.dump(alerts, f, indent=1, ensure_ascii=False)
    with_country = sum(1 for a in alerts if a["country"])
    with_ai = sum(1 for a in alerts if a["ai_summary"])
    print(f"wrote {len(alerts)} items, {with_country} with a country, {with_ai} with an AI summary, {new_summaries} new AI summaries")


if __name__ == "__main__":
    main()
