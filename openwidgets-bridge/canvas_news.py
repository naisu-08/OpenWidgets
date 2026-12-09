"""Japanese RSS sources with a bounded read, five-minute cache and explicit stale state."""
import html
import http.client
import re
import threading
import time
import urllib.request
import xml.etree.ElementTree as ET


SOURCES = {
    "general": (("NHK", "https://news.web.nhk/n-data/conf/na/rss/cat0.xml"),
                ("はてな", "https://b.hatena.ne.jp/hotentry/general.rss")),
    "tech": (("ITmedia", "https://rss.itmedia.co.jp/rss/2.0/news_bursts.xml"),
             ("はてな IT", "https://b.hatena.ne.jp/hotentry/it.rss")),
}


def plain(value):
    return " ".join(html.unescape(re.sub(r"<[^>]+>", " ", value or "")).split())


def fetch(url):
    req = urllib.request.Request(url, headers={"User-Agent": "OrcaCanvas/0.1 RSS"})
    with urllib.request.urlopen(req, timeout=3) as response:
        raw = response.read(1024 * 1024 + 1)
    if len(raw) > 1024 * 1024:
        raise ValueError("Oversized RSS")
    root = ET.fromstring(raw)
    rows = []
    for item in root.findall(".//{*}item"):
        title = plain(item.findtext("{*}title"))
        if title and title not in {r[0] for r in rows}:
            summary = plain(item.findtext("{*}description"))
            rows.append((title[:350], summary[:500]))
        if len(rows) == 5:
            break
    if len(rows) < 2:
        raise ValueError("Insufficient headlines")
    return rows


class News:
    def __init__(self, loader=fetch, clock=time.monotonic):
        self.loader, self.clock = loader, clock
        self.cache = {}
        self.locks = {category: threading.Lock() for category in SOURCES}

    def get(self, category, fetch=True):
        if not fetch:
            # Never touch the network or wait on a fetch in progress: an expired entry is still useful context.
            entry = self.cache.get(category)
            if entry:
                return entry[1]
            return {"rows": [], "source": "RSS", "status": "offline", "at": time.time()}
        with self.locks[category]:
            now = self.clock()
            entry = self.cache.get(category)
            if entry and entry[0] > now:
                return entry[1]
            for name, url in SOURCES[category]:
                try:
                    rows = self.loader(url)
                except (OSError, ValueError, ET.ParseError, EOFError, http.client.HTTPException):
                    continue
                data = {"rows": rows, "source": name, "status": "live", "at": time.time()}
                self.cache[category] = (now + 300, data)
                return data
            if entry and entry[1]["rows"]:
                data = dict(entry[1], status="stale")
            else:
                data = {"rows": [], "source": "RSS", "status": "offline", "at": time.time()}
            self.cache[category] = (now + 60, data)
            return data
