import time
import feedparser
import requests

FEEDS = {
    "Hacker News": "https://hnrss.org/frontpage",
    "arXiv cs.AI": "https://export.arxiv.org/rss/cs.AI",
    "arXiv cs.LG": "https://export.arxiv.org/rss/cs.LG",
    "TechCrunch AI": "https://techcrunch.com/category/artificial-intelligence/feed/",
    "MIT Technology Review": "https://www.technologyreview.com/feed/",
}
HEADERS = {"User-Agent": "WebSat/1.0 (personal project; contact: akuruloagoziem2006@gmail.com)"}

def _get(url, attempts=2):
    last_error = None
    for _ in range(attempts):
        try:
            r = requests.get(url, headers=HEADERS, timeout=15)
            r.raise_for_status()
            return feedparser.parse(r.content), None
        except Exception as e:
            last_error = str(e)[:300]
            time.sleep(3)
    return None, last_error

def run_pass(limit=10):
    """Visit every source once. Returns one report per source."""
    reports = []
    for name, url in FEEDS.items():
        started = time.monotonic()
        feed, error = _get(url)
        ms = int((time.monotonic() - started) * 1000)
        if feed is None:
            reports.append({"source": name, "status": "failed", "items": [], "ms": ms, "note": error or ""})
            continue
        items = [
            (e.get("title", "").strip(), e.get("link", ""))
            for e in feed.entries[:limit]
            if e.get("title")
        ]
        reports.append({"source": name, "status": "ok" if items else "empty", "items": items, "ms": ms, "note": ""})
    return reports

def fetch_headlines(limit=10):
    items = []
    for report in run_pass(limit):
        items.extend(report["items"])
    return items
