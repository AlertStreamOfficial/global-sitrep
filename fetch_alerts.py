"""GLOBAL SITREP fetcher.

Reads each RSS/Atom feed in FEEDS, merges the newest items, and writes alerts.json
next to index.html. Uses only the Python standard library, so there is nothing to install.
Feeds with an empty url are skipped (for example, Google Alerts feeds until you add their URLs).
"""
import json
import urllib.request
import xml.etree.ElementTree as ET
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime

FEEDS = [
    ("bbc-world",   "https://feeds.bbci.co.uk/news/world/rss.xml", ["SURGE", "REGIONAL", "POLITICS"]),
    ("aj-all",      "https://www.aljazeera.com/xml/rss/all.xml", ["SURGE", "CONFLICT", "REGIONAL"]),
    ("reliefweb",   "https://reliefweb.int/updates/rss.xml", ["CONFLICT", "REGIONAL"]),
    ("gdacs",       "https://www.gdacs.org/xml/rss.xml", ["SURGE", "REGIONAL"]),
    ("nws-us",      "https://alerts.weather.gov/cap/us.php?x=0", ["SURGE", "REGIONAL"]),
    ("cisa",        "https://www.cisa.gov/cybersecurity-advisories/all.xml", ["SURGE", "CYBER"]),
    ("thn",         "https://feeds.feedburner.com/TheHackersNews", ["CYBER"]),
    ("bleeping",    "https://www.bleepingcomputer.com/feed/", ["CYBER"]),
    ("ga-terror",   "", ["TERRORISM"]),   # paste your Google Alerts RSS URL here
    ("ga-politics", "", ["POLITICS"]),    # paste your Google Alerts RSS URL here
]

MAX_ITEMS = 300


def fetch(url):
    req = urllib.request.Request(url, headers={"User-Agent": "GLOBAL-SITREP/1.0"})
    with urllib.request.urlopen(req, timeout=30) as resp:
        return resp.read()


def local(tag):
    return tag.split("}")[-1]


def entries(xml_bytes):
    """Return a list of dicts with title, link, and date text, for RSS <item> or Atom <entry>."""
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


def parse_time(text):
    if not text:
        return None
    try:
        when = parsedate_to_datetime(text)          # RSS style dates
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
    for feed_id, url, tags in FEEDS:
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
            when = parse_time(e.get("pubDate") or e.get("updated") or e.get("published"))
            when = when or datetime.now(timezone.utc)
            alerts.append({
                "feed": feed_id,
                "title": title,
                "url": link,
                "time": when.isoformat(),
                "tags": tags,
                "region": "Global",
            })

    alerts.sort(key=lambda a: a["time"], reverse=True)
    with open("alerts.json", "w", encoding="utf-8") as f:
        json.dump(alerts[:MAX_ITEMS], f, indent=1, ensure_ascii=False)
    print(f"wrote {min(len(alerts), MAX_ITEMS)} items")


if __name__ == "__main__":
    main()
