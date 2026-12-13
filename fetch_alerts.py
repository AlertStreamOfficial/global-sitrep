"""GLOBAL SITREP fetcher.

Reads each RSS/Atom feed in FEEDS, works out which country each item is about,
and writes alerts.json next to index.html. Uses only the Python standard library.
Feeds with an empty url are skipped (for example, Google Alerts feeds until you add their URLs).
"""
import json
import re
import urllib.request
import xml.etree.ElementTree as ET
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime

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
    ("ga-terror",   "", ["TERRORISM"], None),    # paste your Google Alerts RSS URL here
    ("ga-politics", "", ["POLITICS"], None),     # paste your Google Alerts RSS URL here
]

MAX_ITEMS = 300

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
            title, link = e.get("title"), e.get("link")
            if not title or not link or link in seen:
                continue
            seen.add(link)
            # Look in the headline first, then the summary text.
            summary = strip_html(e.get("description") or e.get("summary") or e.get("content"))
            country = find_country(title) or find_country(summary) or default_country
            when = parse_time(e.get("pubDate") or e.get("updated") or e.get("published"))
            when = when or datetime.now(timezone.utc)
            alerts.append({
                "feed": feed_id,
                "title": title,
                "url": link,
                "time": when.isoformat(),
                "tags": tags,
                "country": country,
                "region": COUNTRY_REGION.get(country, "Global"),
            })

    alerts.sort(key=lambda a: a["time"], reverse=True)
    alerts = alerts[:MAX_ITEMS]
    with open("alerts.json", "w", encoding="utf-8") as f:
        json.dump(alerts, f, indent=1, ensure_ascii=False)
    with_country = sum(1 for a in alerts if a["country"])
    print(f"wrote {len(alerts)} items, {with_country} with a country")


if __name__ == "__main__":
    main()
