#!/usr/bin/env python3
"""CROW Ticker lab display: fetches security news feeds and serves the kiosk page.

Standard library only, so it runs on a stock Raspberry Pi OS install.

    python3 cybernews.py              # fetch on a schedule + serve http://127.0.0.1:8080
    python3 cybernews.py --fetch-once # fetch once, write data/news.json, exit
"""

import argparse
import concurrent.futures
import email.utils
import hashlib
import html
import http.server
import json
import logging
import math
import os
import re
import threading
import time
import urllib.request
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent
CONFIG_PATH = ROOT / "config.json"  # replaced by --config in main()
WEB_DIR = ROOT / "web"
DATA_DIR = ROOT / "data"
NEWS_FILE = DATA_DIR / "news.json"

USER_AGENT = (
    "Mozilla/5.0 (X11; Linux aarch64) AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/130.0 Safari/537.36 CROW-Ticker-Display/1.0"
)

NS = {
    "atom": "http://www.w3.org/2005/Atom",
    "media": "http://search.yahoo.com/mrss/",
    "content": "http://purl.org/rss/1.0/modules/content/",
    "dc": "http://purl.org/dc/elements/1.1/",
    "rss1": "http://purl.org/rss/1.0/",
}

# keyword pattern -> (tag label, weight). Weight drives the on-screen priority meter.
TAG_RULES = [
    (r"zero[- ]?day|0[- ]?day", "ZERO-DAY", 5),
    (r"actively exploit|exploited in the wild|exploited in attacks|being exploited|known exploited", "EXPLOITED", 5),
    (r"ransomware", "RANSOMWARE", 4),
    (r"\bbreach|leak(ed|s)?\b|exposed .*data|data theft|stolen data", "BREACH", 3),
    (r"\bRCE\b|remote code execution|code execution", "RCE", 4),
    (r"critical", "CRITICAL", 3),
    (r"\bAPT\b|nation[- ]state|state[- ](sponsored|backed)|espionage|\bchin(a|ese)\b|\brussia|north korea|\biran(ian)?\b", "NATION-STATE", 3),
    (r"malware|trojan|botnet|backdoor|infostealer|stealer|\bRAT\b|loader\b|\bworm", "MALWARE", 2),
    (r"phish|smish|social engineering|scam", "PHISHING", 2),
    (r"supply[- ]chain|malicious (npm|pypi|packages?)|\bnpm\b|\bpypi\b", "SUPPLY-CHAIN", 3),
    (r"\bICS\b|SCADA|\bPLC\b|industrial control|SIMATIC|operational technology", "ICS", 2),
    (r"vulnerab|flaw|\bbug\b|\bCVE-", "VULN", 1),
    (r"\bpatch|security update|\bfix(es|ed)?\b", "PATCH", 1),
    (r"\bAI\b|LLM|GPT|machine learning|deepfake|jailbreak", "AI", 1),
    (r"arrest|charged|sentenc|extradit|indict|takedown|seiz", "LAW-ENFORCEMENT", 1),
    (r"crypto(currency)?\b|bitcoin|blockchain|wallet|defi", "CRYPTO", 1),
    (r"\bDDoS\b", "DDOS", 2),
]
TAG_RULES = [(re.compile(p, re.I), label, w) for p, label, w in TAG_RULES]
CVE_RE = re.compile(r"CVE-\d{4}-\d{4,7}", re.I)

BOILERPLATE = [
    re.compile(r"^\s*View CSAF\s+Summary\s*", re.I),
    re.compile(r"^\s*\[This is a Guest Diary[^\]]*\]\s*", re.I),
    re.compile(r"The post .{0,300}? appeared first on .{0,100}?\.?\s*$", re.I | re.S),
    re.compile(r"\s*(\[\s*(\.\.\.|…)\s*\]|Continue reading.*|Read more.*|Read More.*)$", re.S),
]

log = logging.getLogger("cybernews")


# ---------------------------------------------------------------- config


def load_config(path):
    with open(path, encoding="utf-8") as f:
        cfg = json.load(f)
    cfg.setdefault("server", {}).setdefault("host", "127.0.0.1")
    cfg["server"].setdefault("port", 8080)
    cfg.setdefault("fetch", {})
    cfg["fetch"].setdefault("interval_minutes", 60)
    cfg["fetch"].setdefault("timeout_seconds", 20)
    cfg["fetch"].setdefault("max_age_hours", 72)
    cfg["fetch"].setdefault("max_articles", 60)
    cfg["fetch"].setdefault("max_per_source", 10)
    cfg.setdefault("kev", {}).setdefault("enabled", True)
    cfg["kev"].setdefault("count", 8)
    cfg.setdefault("display", {})
    return cfg


# ---------------------------------------------------------------- helpers


def http_get(url, timeout):
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT, "Accept": "*/*"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.read(8 * 1024 * 1024)  # hard cap: 8 MB per feed


def clean_text(raw):
    """Feed HTML -> plain text. The display only ever renders text, never HTML."""
    if not raw:
        return ""
    text = repair_entities(raw)
    text = re.sub(r"<(script|style)\b.*?</\1>", " ", text, flags=re.I | re.S)
    text = re.sub(r"<br\s*/?>|</p>", " ", text, flags=re.I)
    text = re.sub(r"<[^>]+>", " ", text)
    text = repair_entities(html.unescape(text))
    for pat in BOILERPLATE:
        text = pat.sub("", text)
    text = re.sub(r"\s+", " ", text).strip()
    return text


MANGLED_ENTITY = re.compile(r"(?:&#;x26;#;x[0-9a-f]{2};)+", re.I)
TITLE_DATE_SUFFIX = re.compile(r",?\s*\((Mon|Tue|Wed|Thu|Fri|Sat|Sun), \w{3} \d+\w*\)\s*$")


def repair_entities(text):
    """SANS double-escapes UTF-8 bytes as '&#;x26;#;xe2;...'; turn them back into characters."""
    def fix(m):
        raw = bytes(int(h, 16) for h in re.findall(r";#;x([0-9a-f]{2});", m.group(0), re.I))
        return raw.decode("utf-8", "replace")
    return MANGLED_ENTITY.sub(fix, text)


def clean_title(raw):
    title = clean_text(raw)
    title = TITLE_DATE_SUFFIX.sub("", title)
    return re.sub(r"\s+https?://\S+", "", title).strip()


def truncate(text, limit):
    if len(text) <= limit:
        return text
    cut = text[:limit]
    # Prefer ending on a sentence, else on a word.
    end = max(cut.rfind(". "), cut.rfind("! "), cut.rfind("? "))
    if end > limit * 0.55:
        return cut[: end + 1]
    return cut[: cut.rfind(" ")].rstrip(",;:-– ") + "…"


def safe_url(url):
    url = (url or "").strip()
    return url if re.match(r"^https?://[^\s\"'<>]+$", url) else ""


def parse_date(value):
    if not value:
        return None
    value = value.strip()
    try:
        dt = email.utils.parsedate_to_datetime(value)
    except (TypeError, ValueError):
        try:
            dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError:
            return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def first_img_src(raw):
    m = re.search(r"<img[^>]+src=[\"']([^\"']+)", raw or "", re.I)
    return m.group(1) if m else ""


def tag_article(title, summary):
    text = f"{title} {summary}"
    tags, score = [], 0
    for rx, label, weight in TAG_RULES:
        if rx.search(text):
            tags.append(label)
            score += weight
    cves = sorted({c.upper() for c in CVE_RE.findall(text)})
    if score >= 9:
        priority = "CRITICAL"
    elif score >= 6:
        priority = "HIGH"
    elif score >= 3:
        priority = "ELEVATED"
    else:
        priority = "GUARDED"
    # Most significant tags first, keep the card readable.
    return tags[:4], cves[:3], priority, score


# Words ignored entirely when comparing titles.
GENERIC_WORDS = {
    "the", "a", "an", "of", "to", "in", "on", "for", "and", "with", "by", "as", "is", "at", "new",
    "from", "how", "its", "after", "over", "into", "that", "this", "your", "are", "has", "have",
    "could", "can", "may", "says", "say", "let", "lets", "more", "than", "about", "via", "including",
    "their", "they", "it", "be", "been", "were", "was", "will", "who", "what", "why", "or", "not",
    "but", "up", "out", "all", "now",
}
# Security vocabulary every headline shares; never enough on its own to call two stories the same.
COMMON_SECURITY_WORDS = {
    "vuln", "patch", "critical", "rce", "attack", "attacker", "exploit", "exploited", "ransomware",
    "breach", "malware", "data", "security", "cyber", "cyberattack", "threat", "warn", "flaw", "zero",
    "day", "code", "execution", "remote", "user", "report", "researcher", "million", "nearly", "across",
    "core", "product", "group", "gang", "hit", "target", "use", "used", "impact", "firm", "company",
    "risk", "network", "access", "server", "system", "exposed", "expose", "alert", "issue", "tool",
    "known", "catalog", "link", "linked",
}
SYNONYMS = {
    "flaw": "vuln", "bug": "vuln", "vulnerability": "vuln", "fix": "patch", "update": "patch",
    "patched": "patch", "fixed": "patch", "release": "patch", "hacker": "attacker", "hack": "attack",
    "one": "1", "two": "2", "three": "3", "four": "4", "five": "5", "six": "6", "seven": "7",
    "eight": "8", "nine": "9", "ten": "10",
}


def _stem(w):
    if w.endswith("ies") and len(w) > 5:
        w = w[:-3] + "y"
    elif w.endswith("es") and len(w) > 5 and w[-3] in "sxhz":
        w = w[:-2]
    elif w.endswith("s") and len(w) > 3 and not w.endswith("ss"):
        w = w[:-1]
    return SYNONYMS.get(w, w)


def tokens(text):
    return {_stem(w) for w in re.findall(r"[a-z0-9]+", text.lower()) if w not in GENERIC_WORDS and len(w) > 1}


# ---------------------------------------------------------------- parsing


def text_of(el, path):
    found = el.find(path, NS)
    return (found.text or "") if found is not None else ""


def parse_feed(data, source):
    root = ET.fromstring(data)
    items = []
    tag = root.tag.lower()

    if tag.endswith("feed"):  # Atom
        for entry in root.findall("atom:entry", NS):
            link = ""
            image = ""
            for ln in entry.findall("atom:link", NS):
                rel = ln.get("rel", "alternate")
                if rel == "alternate" and not link:
                    link = ln.get("href", "")
                elif rel == "enclosure" and ln.get("type", "").startswith("image"):
                    image = ln.get("href", "")
            content = text_of(entry, "atom:content")
            summary = text_of(entry, "atom:summary") or content
            items.append({
                "title": text_of(entry, "atom:title"),
                "link": link,
                "summary_raw": summary,
                "date": text_of(entry, "atom:published") or text_of(entry, "atom:updated"),
                "image": image or first_img_src(content) or first_img_src(summary),
            })
    else:  # RSS 2.0 / RSS 1.0 (RDF)
        entries = root.findall("./channel/item") or root.findall("rss1:item", NS)
        for it in entries:
            title = text_of(it, "title") or text_of(it, "rss1:title")
            link = text_of(it, "link") or text_of(it, "rss1:link")
            desc = text_of(it, "description") or text_of(it, "rss1:description")
            content = text_of(it, "content:encoded")
            image = ""
            for path in ("media:content", "media:thumbnail", "enclosure"):
                for m in it.findall(path, NS):
                    mtype = m.get("type", "") or m.get("medium", "")
                    if m.get("url") and (path != "enclosure" or mtype.startswith("image")):
                        image = m.get("url")
                        break
                if image:
                    break
            # Some feeds put only a byline/note in <description>; fall back to the full content.
            if len(clean_text(desc)) < 60 and content:
                desc = content
            items.append({
                "title": title,
                "link": link,
                "summary_raw": desc,
                "date": text_of(it, "pubDate") or text_of(it, "dc:date"),
                "image": image or first_img_src(content) or first_img_src(desc),
            })

    excludes = [re.compile(p, re.I) for p in source.get("exclude_titles", [])]
    out = []
    for it in items:
        title = clean_title(it["title"])
        link = safe_url(it["link"])
        if not title or not link or any(rx.search(title) for rx in excludes):
            continue
        prefix = source.get("title_prefix", "")
        skip = source.get("title_prefix_skip")
        if prefix and not (skip and re.search(skip, title)) and not title.lower().startswith(prefix.lower().rstrip(": ")):
            title = prefix + title
        summary = clean_text(it["summary_raw"])
        if summary.lower().startswith(title.lower()):
            summary = summary[len(title):].lstrip(" :.-–")
        summary = truncate(summary, 340)
        tags, cves, priority, score = tag_article(title, summary)
        published = parse_date(it["date"])
        out.append({
            "id": hashlib.sha1(link.encode()).hexdigest()[:12],
            "title": title,
            "summary": summary,
            "link": link,
            "image": re.sub(r"^http://", "https://", safe_url(it["image"])),
            "source": source["name"],
            "source_short": source.get("short", source["name"][:4].upper()),
            "published": published.isoformat() if published else None,
            "tags": tags,
            "cves": cves,
            "priority": priority,
            "score": score,
        })
    return out


def fetch_source(source, timeout):
    data = http_get(source["url"], timeout)
    return parse_feed(data, source)


def fetch_kev(cfg, timeout):
    url = cfg["kev"].get("url", "https://www.cisa.gov/sites/default/files/feeds/known_exploited_vulnerabilities.json")
    data = json.loads(http_get(url, timeout))
    vulns = sorted(data.get("vulnerabilities", []), key=lambda v: (v.get("dateAdded", ""), v.get("cveID", "")), reverse=True)
    out = []
    for v in vulns[: cfg["kev"]["count"]]:
        out.append({
            "cve": v.get("cveID", ""),
            "vendor": v.get("vendorProject", ""),
            "product": v.get("product", ""),
            "name": v.get("vulnerabilityName", ""),
            "added": v.get("dateAdded", ""),
            "due": v.get("dueDate", ""),
            "ransomware": v.get("knownRansomwareCampaignUse", "").lower() == "known",
            "description": truncate(clean_text(v.get("shortDescription", "")), 260),
        })
    return {"total": data.get("count", len(vulns)), "items": out}


# ---------------------------------------------------------------- pipeline


def dedupe(articles):
    """Collapse the same story reported by several outlets; remember who else covered it.

    Two articles are the same story when their titles share a distinctive word (a product,
    vendor or place, not generic words like "critical" or "patch") AND their title+summary
    text overlaps, weighted by how rare each shared word is (IDF). Shared CVE IDs also count.
    """
    for a in articles:
        a["_title"] = tokens(a["title"])
        a["_text"] = tokens(a["title"] + " " + " ".join(a["summary"].split()[:40]))
        a["_key"] = {t for t in a["_title"] if t not in COMMON_SECURITY_WORDS and not t.isdigit()}
    n = max(len(articles), 1)
    df = {}
    for a in articles:
        for t in a["_text"]:
            df[t] = df.get(t, 0) + 1
    idf = {t: math.log(1 + n / c) for t, c in df.items()}

    def weight(toks):
        return sum(idf.get(t, 0) for t in toks)

    def similar(a, b):
        if a["link"] == b["link"]:
            return True
        if a["source"] == b["source"]:  # an outlet doesn't post the same story twice
            return False
        if (a["cves"] and set(a["cves"]) & set(b["cves"])):
            return True
        shared_title = a["_title"] & b["_title"]
        if len(shared_title) >= 2:
            if weight(shared_title) / max(min(weight(a["_title"]), weight(b["_title"])), 1e-9) >= 0.7:
                return True
        if a["_key"] & b["_key"]:
            return weight(a["_text"] & b["_text"]) / max(weight(a["_text"] | b["_text"]), 1e-9) >= 0.10
        return False

    kept = []
    for art in sorted(articles, key=lambda a: a["published"] or "", reverse=True):
        dup = next((k for k in kept if similar(art, k)), None)
        if dup is None:
            art["also"] = []
            kept.append(art)
            continue
        if art["source"] != dup["source"] and art["source"] not in dup["also"]:
            dup["also"].append(art["source"])
        # Borrow an image from another outlet's version if the kept one has none.
        if art["image"] and not dup["image"]:
            dup["image"] = art["image"]
    for a in articles:
        for k in ("_title", "_text", "_key"):
            a.pop(k, None)
    return kept


def interleave(articles, max_total):
    """Round-robin across sources (newest first within each) so one outlet can't dominate a run."""
    by_source = {}
    for a in articles:
        by_source.setdefault(a["source"], []).append(a)
    queues = sorted(by_source.values(), key=lambda q: q[0]["published"] or "", reverse=True)
    out = []
    while queues and len(out) < max_total:
        for q in list(queues):
            out.append(q.pop(0))
            if not q:
                queues.remove(q)
            if len(out) >= max_total:
                break
    return out


def run_fetch(cfg):
    fcfg = cfg["fetch"]
    timeout = fcfg["timeout_seconds"]
    sources = [s for s in cfg["sources"] if s.get("enabled", True)]
    cutoff = datetime.now(timezone.utc) - timedelta(hours=fcfg["max_age_hours"])

    previous = {}
    if NEWS_FILE.exists():
        try:
            previous = json.loads(NEWS_FILE.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            previous = {}

    all_articles, status = [], []
    with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
        futures = {pool.submit(fetch_source, s, timeout): s for s in sources}
        kev_future = pool.submit(fetch_kev, cfg, timeout) if cfg["kev"]["enabled"] else None
        for fut, src in futures.items():
            try:
                arts = fut.result()
                fresh = [a for a in arts if not a["published"] or a["published"] >= cutoff.isoformat()]
                fresh.sort(key=lambda a: a["published"] or "", reverse=True)
                fresh = fresh[: src.get("max_items", fcfg["max_per_source"])]
                all_articles.extend(fresh)
                status.append({"name": src["name"], "short": src.get("short", ""), "ok": True, "count": len(fresh)})
                log.info("%-22s %3d items (%d fresh)", src["name"], len(arts), len(fresh))
            except Exception as exc:  # one bad feed must never take the display down
                status.append({"name": src["name"], "short": src.get("short", ""), "ok": False, "count": 0, "error": str(exc)[:120]})
                log.warning("%-22s FAILED: %s", src["name"], exc)

        kev = previous.get("kev")
        if kev_future:
            try:
                kev = kev_future.result()
                log.info("%-22s %d entries in catalog", "CISA KEV", kev["total"])
            except Exception as exc:
                log.warning("CISA KEV FAILED: %s (keeping previous)", exc)

    articles = interleave(dedupe(all_articles), fcfg["max_articles"])

    if not articles and previous.get("articles"):
        log.warning("No articles fetched; keeping previous data so the screen stays useful")
        articles = previous["articles"]

    payload = {
        "generated": datetime.now(timezone.utc).isoformat(),
        "articles": articles,
        "kev": kev,
        "sources": status,
        "display": cfg["display"],
    }
    DATA_DIR.mkdir(exist_ok=True)
    tmp = NEWS_FILE.with_suffix(".tmp")
    tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=1), encoding="utf-8")
    os.replace(tmp, NEWS_FILE)  # atomic: the display never reads a half-written file
    log.info("Wrote %d articles to %s", len(articles), NEWS_FILE)


def fetch_loop(cfg, stop):
    interval = max(5, cfg["fetch"]["interval_minutes"]) * 60
    while not stop.is_set():
        try:
            run_fetch(cfg)
        except Exception:
            log.exception("Fetch cycle crashed")
        stop.wait(interval)


# ---------------------------------------------------------------- server


class Handler(http.server.SimpleHTTPRequestHandler):
    # Fixed types for what web/ serves. Python otherwise asks the Windows registry, which some
    # installed software changes (e.g. .js -> text/plain), and with nosniff the browser then
    # refuses to run the script and the screen stays blank.
    extensions_map = {
        **http.server.SimpleHTTPRequestHandler.extensions_map,
        ".html": "text/html; charset=utf-8",
        ".js": "text/javascript; charset=utf-8",
        ".css": "text/css; charset=utf-8",
        ".json": "application/json",
        ".png": "image/png",
        ".svg": "image/svg+xml",
        ".ico": "image/x-icon",
        ".woff2": "font/woff2",
    }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, directory=str(WEB_DIR), **kwargs)

    def do_GET(self):
        if self.path.split("?")[0] == "/api/news":
            try:
                payload = json.loads(NEWS_FILE.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                payload = {"generated": None, "articles": [], "kev": None, "sources": []}
            # Display settings come straight from config.json on every request, so a title or
            # timing change shows up on the next page load without a restart or re-fetch.
            try:
                payload["display"] = load_config(CONFIG_PATH)["display"]
            except (OSError, ValueError) as exc:
                log.warning("config.json unreadable (%s); using display settings from last fetch", exc)
                payload.setdefault("display", {})
            body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)
            return
        super().do_GET()

    def end_headers(self):
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header(
            "Content-Security-Policy",
            "default-src 'self'; img-src 'self' http: https: data:; style-src 'self'; "
            "script-src 'self'; font-src 'self'; connect-src 'self'",
        )
        super().end_headers()

    def log_message(self, fmt, *args):
        log.debug("http: " + fmt, *args)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--config", default=str(ROOT / "config.json"))
    ap.add_argument("--fetch-once", action="store_true", help="fetch feeds, write data/news.json and exit")
    ap.add_argument("--host", help="override server.host from config")
    ap.add_argument("--port", type=int, help="override server.port from config")
    ap.add_argument("-v", "--verbose", action="store_true")
    args = ap.parse_args()

    logging.basicConfig(
        level=logging.DEBUG if args.verbose else logging.INFO,
        format="%(asctime)s %(levelname)-7s %(message)s",
        datefmt="%H:%M:%S",
    )
    global CONFIG_PATH
    CONFIG_PATH = Path(args.config)
    cfg = load_config(CONFIG_PATH)

    if args.fetch_once:
        run_fetch(cfg)
        return

    stop = threading.Event()
    threading.Thread(target=fetch_loop, args=(cfg, stop), daemon=True).start()

    host = args.host or cfg["server"]["host"]
    port = args.port or cfg["server"]["port"]
    server = http.server.ThreadingHTTPServer((host, port), Handler)
    log.info("Serving display on http://%s:%d", host, port)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        stop.set()
        server.server_close()


if __name__ == "__main__":
    main()
