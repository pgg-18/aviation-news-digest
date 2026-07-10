"""
Daily Aviation News Digest
---------------------------
Fetches recent news from a curated list of RSS feeds PLUS the Currents News
API (a genuine independent news aggregator, not a Google-News wrapper),
covering Indian and global aviation, dedupes everything, and emails a
formatted HTML digest to a list of recipients.

Everything used here is free:
  - RSS feeds (no API keys required)
  - Currents API free tier: 1,000 requests/day, no credit card
    (https://currentsapi.services) — OPTIONAL, script works fine without it
  - Gmail SMTP with an app password (no paid email service)
  - Runs on a free GitHub Actions schedule (see .github/workflows/daily_digest.yml)

Required environment variables (set as GitHub Actions secrets):
  RECIPIENT_EMAIL       -> comma-separated list of who receives the digest,
                           e.g. "you@gmail.com, boss@company.com, teammate@company.com"
  SENDER_EMAIL          -> the Gmail address sending it
  SENDER_APP_PASSWORD   -> Gmail App Password (NOT your normal password)

Optional environment variable:
  CURRENTS_API_KEY      -> if set, adds Currents API results on top of RSS

To add someone new: just add their email to the RECIPIENT_EMAIL secret in
GitHub. They don't need a password, a login, or to touch anything — they
just start receiving the email.
"""

import json
import os
import re
import smtplib
import ssl
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText

import feedparser

# Use certifi's CA bundle if available — this avoids "CERTIFICATE_VERIFY_FAILED"
# errors that are common on local machines (especially fresh macOS/Windows Python
# installs) whose system certificate store isn't fully wired up. GitHub Actions
# runners don't need this (their certs are already fine), but it doesn't hurt there.
try:
    import certifi

    SSL_CONTEXT = ssl.create_default_context(cafile=certifi.where())
except ImportError:
    SSL_CONTEXT = ssl.create_default_context()

# ---------------------------------------------------------------------------
# CONFIG — edit this section to customize sources, keywords, or lookback window
# ---------------------------------------------------------------------------

LOOKBACK_HOURS = 24  # only include articles published within this window
MAX_ARTICLES_PER_CATEGORY = 12
REQUEST_TIMEOUT = 15  # seconds, per feed

SOURCES = {
    "Indian Aviation": {
        "rss": [
            "https://economictimes.indiatimes.com/industry/transportation/airlines-/-aviation/rssfeeds/13358103.cms",
            "https://www.livemint.com/rss/companies",
            "https://news.google.com/rss/search?q=(%22Indian+aviation%22+OR+DGCA+OR+%22Air+India%22+OR+IndiGo+OR+%22Indian+airlines%22+OR+%22Indian+airport%22)+when:1d&hl=en-IN&gl=IN&ceid=IN:en",
        ],
        # Boolean query used against the Currents API (only used if CURRENTS_API_KEY is set)
        "query": '"Indian aviation" OR DGCA OR "Air India" OR IndiGo OR "Indian airlines" OR "Indian airport"',
        # Relevance filter — an article's title+summary must contain at least one of these
        # (case-insensitive substring match). This is what keeps a general, unfiltered feed
        # like Livemint's "companies" RSS from leaking in unrelated business news.
        "keywords": [
            "aviation", "airline", "airport", "aircraft", "airliner", "flight",
            "dgca", "air india", "indigo", "spicejet", "vistara", "akasa",
            "civil aviation", "pilot", "cockpit", "runway", "aerospace",
            "mro", "aviation leasing", "aircraft leasing", "aviation financing",
            "evtol", "seaplane", "drone", "air cargo", "aviation turbine fuel",
            "udan", "hmcab", "kinjarapu",
        ],
    },
    "Global Aviation": {
        "rss": [
            "https://simpleflying.com/feed/",
            "https://www.aerotime.aero/feed",
            "https://news.google.com/rss/search?q=(%22global+aviation%22+OR+%22aviation+industry%22+OR+Boeing+OR+Airbus+OR+ICAO+OR+IATA+OR+%22airline+industry%22)+when:1d&hl=en-US&gl=US&ceid=US:en",
        ],
        "query": '"aviation industry" OR Boeing OR Airbus OR ICAO OR IATA OR "airline industry"',
        "keywords": [
            "aviation", "airline", "airport", "aircraft", "airliner", "flight",
            "boeing", "airbus", "icao", "iata", "faa", "easa", "pilot",
            "cockpit", "runway", "aerospace", "jet",
            "mro", "aviation leasing", "aircraft leasing", "aviation financing",
            "evtol", "seaplane", "drone", "air cargo", "aviation turbine fuel",
        ],
    },
}

USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/124.0 Safari/537.36"
)

# Currents API is optional — leave CURRENTS_API_KEY unset to run RSS-only.
CURRENTS_API_KEY = os.environ.get("CURRENTS_API_KEY")
CURRENTS_PAGE_SIZE = 30

# ---------------------------------------------------------------------------
# FETCHING
# ---------------------------------------------------------------------------


def fetch_feed(url):
    """Download and parse a single feed. Returns a feedparser dict, or None on failure."""
    try:
        req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
        with urllib.request.urlopen(req, timeout=REQUEST_TIMEOUT, context=SSL_CONTEXT) as resp:
            raw = resp.read()
        return feedparser.parse(raw)
    except Exception as exc:
        print(f"  [warn] could not fetch {url}: {exc}")
        return None


def get_entry_time(entry):
    """Best-effort published/updated time as a UTC datetime, or None if unknown."""
    for field in ("published_parsed", "updated_parsed"):
        t = entry.get(field)
        if t:
            return datetime(*t[:6], tzinfo=timezone.utc)
    return None


def parse_currents_date(value):
    """Parse the various date formats the Currents API has been seen to return."""
    if not value:
        return None
    for fmt in ("%Y-%m-%d %H:%M:%S %z", "%Y-%m-%dT%H:%M:%SZ", "%Y-%m-%dT%H:%M:%S%z"):
        try:
            dt = datetime.strptime(value, fmt)
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=timezone.utc)
            return dt.astimezone(timezone.utc)
        except ValueError:
            continue
    return None


def fetch_currents_articles(query, cutoff):
    """Query the Currents API (free tier) for a category. Returns [] if no key is set or on failure."""
    if not CURRENTS_API_KEY:
        return []

    params = {
        "query": query,
        "language": "en",
        "start_date": cutoff.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "page_size": CURRENTS_PAGE_SIZE,
        "apiKey": CURRENTS_API_KEY,
    }
    url = "https://api.currentsapi.services/v1/search?" + urllib.parse.urlencode(params)

    try:
        req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
        with urllib.request.urlopen(req, timeout=REQUEST_TIMEOUT, context=SSL_CONTEXT) as resp:
            data = json.loads(resp.read().decode("utf-8"))
    except Exception as exc:
        print(f"  [warn] Currents API query failed ({query[:40]}...): {exc}")
        return []

    articles = []
    for item in data.get("news", []):
        title = (item.get("title") or "").strip()
        link = (item.get("url") or "").strip()
        if not title or not link:
            continue
        domain = urllib.parse.urlparse(link).netloc.replace("www.", "") or "Currents API"
        articles.append(
            {
                "title": title,
                "link": link,
                "source": domain,
                "summary": clean_summary(item.get("description") or ""),
                "time": parse_currents_date(item.get("published")),
            }
        )
    return articles


def clean_summary(html_text, max_chars=220):
    """Strip HTML tags from a feed summary and truncate it."""
    if not html_text:
        return ""
    text = re.sub(r"<[^>]+>", " ", html_text)
    text = re.sub(r"\s+", " ", text).strip()
    if len(text) > max_chars:
        text = text[:max_chars].rsplit(" ", 1)[0] + "…"
    return text


def matches_any_keyword(text, keywords):
    """Case-insensitive substring check — used to filter out unrelated articles
    that slip in from general (non-topic-scoped) RSS feeds."""
    text_lower = text.lower()
    return any(kw in text_lower for kw in keywords)


def collect_articles(feed_urls, currents_query, keywords, cutoff):
    """Fetch RSS feeds + (optionally) the Currents API for a category, then dedup/filter/sort."""
    raw_items = []

    for url in feed_urls:
        parsed = fetch_feed(url)
        if parsed is None or not getattr(parsed, "entries", None):
            continue

        source_name = parsed.feed.get("title", url)

        for entry in parsed.entries:
            title = entry.get("title", "").strip()
            link = entry.get("link", "").strip()
            if not title or not link:
                continue
            raw_items.append(
                {
                    "title": title,
                    "link": link,
                    "source": source_name,
                    "summary": clean_summary(entry.get("summary", "")),
                    "time": get_entry_time(entry),
                }
            )

    raw_items.extend(fetch_currents_articles(currents_query, cutoff))

    # Filter to lookback window + relevance + dedup by title (case-insensitive)
    seen_keys = set()
    articles = []
    for item in raw_items:
        if item["time"] and item["time"] < cutoff:
            continue  # too old, skip
        if not matches_any_keyword(f"{item['title']} {item['summary']}", keywords):
            continue  # doesn't actually look like aviation news, skip
        key = item["title"].lower()
        if key in seen_keys:
            continue
        seen_keys.add(key)
        articles.append(item)

    # newest first (articles with unknown time sort to the end)
    articles.sort(key=lambda a: a["time"] or datetime.min.replace(tzinfo=timezone.utc), reverse=True)
    return articles[:MAX_ARTICLES_PER_CATEGORY]


# ---------------------------------------------------------------------------
# RECIPIENTS
# ---------------------------------------------------------------------------


def get_recipient_list():
    """Everyone who should get the digest — a simple comma-separated list you manage by hand."""
    raw = os.environ.get("RECIPIENT_EMAIL", "")
    recipients = {addr.strip().lower() for addr in raw.split(",") if addr.strip()}
    return sorted(recipients)


# ---------------------------------------------------------------------------
# EMAIL FORMATTING
# ---------------------------------------------------------------------------


def build_html(digest):
    today = datetime.now(timezone.utc).strftime("%d %B %Y")
    sections_html = ""

    for category, articles in digest.items():
        if not articles:
            continue
        items_html = ""
        for a in articles:
            time_str = a["time"].strftime("%d %b, %H:%M UTC") if a["time"] else ""
            items_html += f"""
            <div style="margin-bottom:16px;padding-bottom:16px;border-bottom:1px solid #e5e5e5;">
              <a href="{a['link']}" style="font-size:16px;font-weight:600;color:#1a1a1a;text-decoration:none;">{a['title']}</a>
              <div style="font-size:12px;color:#888;margin-top:4px;">{a['source']} · {time_str}</div>
              <div style="font-size:14px;color:#444;margin-top:6px;">{a['summary']}</div>
            </div>
            """
        sections_html += f"""
        <h2 style="font-family:Arial,sans-serif;color:#0b3d91;border-bottom:2px solid #0b3d91;padding-bottom:6px;">{category}</h2>
        <div style="font-family:Arial,sans-serif;">{items_html}</div>
        """

    if not sections_html:
        sections_html = "<p style='font-family:Arial,sans-serif;'>No new articles found in the last 24 hours.</p>"

    return f"""
    <html>
      <body style="max-width:680px;margin:auto;padding:20px;">
        <h1 style="font-family:Arial,sans-serif;color:#111;">✈️ Aviation News Digest — {today}</h1>
        {sections_html}
        <p style="font-family:Arial,sans-serif;font-size:12px;color:#999;margin-top:24px;">
          Auto-generated daily from public RSS feeds.
        </p>
      </body>
    </html>
    """


# ---------------------------------------------------------------------------
# EMAIL SENDING
# ---------------------------------------------------------------------------


def send_email(html_body, subject, recipients):
    """Send to everyone in `recipients` via BCC, so subscribers can't see each other's addresses."""
    sender = os.environ["SENDER_EMAIL"]
    app_password = os.environ["SENDER_APP_PASSWORD"]

    msg = MIMEMultipart("alternative")
    msg["Subject"] = subject
    msg["From"] = sender
    msg["To"] = sender  # visible "To" is just the sender; real delivery list is BCC'd below
    msg.attach(MIMEText(html_body, "html"))

    with smtplib.SMTP("smtp.gmail.com", 587) as server:
        server.starttls(context=SSL_CONTEXT)
        server.login(sender, app_password)
        server.sendmail(sender, recipients, msg.as_string())


# ---------------------------------------------------------------------------
# MAIN
# ---------------------------------------------------------------------------


def main():
    cutoff = datetime.now(timezone.utc) - timedelta(hours=LOOKBACK_HOURS)
    digest = {}

    for category, cfg in SOURCES.items():
        print(f"Fetching category: {category}")
        digest[category] = collect_articles(cfg["rss"], cfg["query"], cfg["keywords"], cutoff)
        print(f"  -> {len(digest[category])} articles")

    recipients = get_recipient_list()
    if not recipients:
        print("No recipients found — set RECIPIENT_EMAIL (comma-separated). Aborting.")
        return
    print(f"Sending to {len(recipients)} recipient(s): {', '.join(recipients)}")

    total = sum(len(v) for v in digest.values())
    html = build_html(digest)
    subject = f"✈️ Aviation News Digest — {datetime.now(timezone.utc).strftime('%d %b %Y')} ({total} articles)"

    send_email(html, subject, recipients)
    print(f"Email sent to {len(recipients)} recipient(s) with {total} articles.")


if __name__ == "__main__":
    main()
