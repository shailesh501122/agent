"""Real-time trending football topics.

Pulls the freshest, most viral angles straight from the open web — no API
key, all queries fired in parallel so the whole sweep finishes in ~1-2 s:

  * Google News RSS  — targeted per angle (predictions, lineups, injuries,
                       star players, controversies, highlights, records).
  * Google Trends    — realtime *sports* trending stories (what's hot NOW).

The result is a ranked list of fresh headlines the script generator turns
into breaking-news Shorts that feel current instead of evergreen.
"""
import concurrent.futures
import json
import re
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime

UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Safari/537.36"}

# Angle -> Google News query. These are the storylines that actually stop the
# scroll: who's playing, who's hurt, who's in form, what blew up.
TREND_QUERIES = {
    "prediction":  "World Cup 2026 prediction odds favourites",
    "lineup":      "World Cup 2026 starting lineup XI",
    "injury":      "World Cup 2026 injury doubt latest",
    "star":        "World Cup 2026 star player form",
    "controversy": "World Cup 2026 controversy VAR red card",
    "highlight":   "World Cup 2026 highlights result goals",
    "record":      "World Cup 2026 record broken history",
}

# Angles weighted by how reliably they drive watch-time on Shorts.
ANGLE_WEIGHT = {
    "controversy": 5, "injury": 4, "prediction": 4, "star": 3,
    "highlight": 3, "record": 3, "lineup": 2, "trends": 5,
}

# Current star players to detect in trending headlines (highlight reels are
# built around ONE player). Multi-word names matched case-insensitively.
STAR_PLAYERS = [
    "Lionel Messi", "Cristiano Ronaldo", "Kylian Mbappe", "Erling Haaland",
    "Jude Bellingham", "Vinicius Junior", "Vinicius Jr", "Harry Kane",
    "Kevin De Bruyne", "Mohamed Salah", "Neymar", "Lamine Yamal",
    "Pedri", "Rodri", "Bukayo Saka", "Phil Foden", "Florian Wirtz",
    "Christian Pulisic", "Son Heung-min", "Achraf Hakimi", "Rafael Leao",
    "Federico Valverde", "Lautaro Martinez", "Julian Alvarez", "Cole Palmer",
    "Declan Rice", "Antoine Griezmann", "Robert Lewandowski", "Kane",
    "Messi", "Ronaldo", "Mbappe", "Haaland", "Bellingham", "Yamal",
]


def top_trending_player(topics=None):
    """Pick the hottest player mentioned across trending headlines.

    Returns the canonical (full) player name, or None if no star is mentioned.
    """
    if topics is None:
        topics = fetch_trending_topics()
    blob = " ".join(t.get("title", "") for t in topics).lower()

    # Score each star by mentions, weighted toward fresher headlines.
    scores = {}
    for topic in topics:
        title = topic.get("title", "").lower()
        recency = max(1.0, 12.0 - topic.get("hours_ago", 12))
        for name in STAR_PLAYERS:
            # Use the last token (surname) for matching, but keep full name.
            surname = name.split()[-1].lower()
            if len(surname) < 4:
                continue
            if surname in title:
                canonical = _canonical_player(name)
                scores[canonical] = scores.get(canonical, 0) + recency

    if scores:
        return max(scores, key=scores.get)
    return None


# Map short forms to a fuller, more searchable name.
_PLAYER_CANON = {
    "messi": "Lionel Messi", "ronaldo": "Cristiano Ronaldo",
    "mbappe": "Kylian Mbappe", "haaland": "Erling Haaland",
    "bellingham": "Jude Bellingham", "yamal": "Lamine Yamal",
    "kane": "Harry Kane", "neymar": "Neymar", "salah": "Mohamed Salah",
    "vinicius": "Vinicius Junior", "pulisic": "Christian Pulisic",
}


def _canonical_player(name):
    surname = name.split()[-1].lower()
    return _PLAYER_CANON.get(surname, name if " " in name else name)


def _clean_title(title):
    # Google News titles end with " - Source Name"; strip that tail.
    title = re.sub(r"\s+-\s+[^-]+$", "", title).strip()
    return title


def _hours_ago(pubdate):
    try:
        dt = parsedate_to_datetime(pubdate)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return (datetime.now(timezone.utc) - dt).total_seconds() / 3600
    except Exception:
        return 72.0


# ── Google News RSS ──────────────────────────────────────────────────────────

def _news_rss(angle, query, limit=4):
    url = (
        "https://news.google.com/rss/search?q="
        + urllib.parse.quote(query)
        + "&hl=en-US&gl=US&ceid=US:en"
    )
    try:
        req = urllib.request.Request(url, headers=UA)
        with urllib.request.urlopen(req, timeout=8) as resp:
            xml = resp.read().decode("utf-8", "ignore")
        root = ET.fromstring(xml)
    except Exception:
        return []

    out = []
    for item in root.iter("item"):
        title = _clean_title(item.findtext("title") or "")
        if not title or len(title) < 12:
            continue
        hrs = _hours_ago(item.findtext("pubDate") or "")
        out.append({"angle": angle, "title": title, "hours_ago": round(hrs, 1)})
        if len(out) >= limit:
            break
    return out


# ── Google Trends realtime (sports category) ─────────────────────────────────

def _trends_realtime_sports(limit=6):
    url = (
        "https://trends.google.com/trends/api/realtimetrends"
        "?hl=en-US&tz=-330&cat=s&fi=0&fs=0&geo=US&ri=300&rs=20&sort=0"
    )
    try:
        req = urllib.request.Request(url, headers=UA)
        with urllib.request.urlopen(req, timeout=8) as resp:
            raw = resp.read().decode("utf-8", "ignore")
        # Google prefixes the JSON with ")]}'," — strip everything up to first {
        raw = raw[raw.find("{"):]
        data = json.loads(raw)
    except Exception:
        return []

    out = []
    stories = (data.get("storySummaries", {}) or {}).get("trendingStories", [])
    for story in stories:
        title = (story.get("title") or "").strip()
        entities = story.get("entityNames", []) or []
        blob = (title + " " + " ".join(entities)).lower()
        # Keep only football/soccer-relevant stories.
        if not any(k in blob for k in (
            "soccer", "football", "world cup", "fifa", "messi", "ronaldo",
            "mbapp", "premier", "la liga", "uefa", "goal", "vs ", " v ",
        )):
            continue
        if not title:
            continue
        out.append({"angle": "trends", "title": title, "hours_ago": 1.0})
        if len(out) >= limit:
            break
    return out


# ── Public entry point ───────────────────────────────────────────────────────

def fetch_trending_topics(max_items=8):
    """Return freshest football headlines, most viral first. ~1-2 s total."""
    items = []
    with concurrent.futures.ThreadPoolExecutor(max_workers=8) as ex:
        futures = [
            ex.submit(_news_rss, angle, q)
            for angle, q in TREND_QUERIES.items()
        ]
        futures.append(ex.submit(_trends_realtime_sports))
        for fut in concurrent.futures.as_completed(futures, timeout=12):
            try:
                items.extend(fut.result() or [])
            except Exception:
                pass

    # De-dupe near-identical headlines.
    seen, unique = set(), []
    for it in items:
        key = re.sub(r"[^a-z0-9]", "", it["title"].lower())[:60]
        if key in seen:
            continue
        seen.add(key)
        unique.append(it)

    # Rank: viral angle weight + strong recency boost (fresher = higher).
    def score(it):
        recency = max(0.0, 12.0 - it["hours_ago"])      # last 12 h gets a push
        return ANGLE_WEIGHT.get(it["angle"], 1) + recency
    unique.sort(key=score, reverse=True)

    return unique[:max_items]


# ── Google Trends — live trending searches by country ────────────────────────

# Countries offered in the UI dropdown (Google Trends geo codes).
TREND_COUNTRIES = [
    ("US", "United States"), ("GB", "United Kingdom"), ("IN", "India"),
    ("BR", "Brazil"), ("ES", "Spain"), ("FR", "France"), ("DE", "Germany"),
    ("IT", "Italy"), ("AR", "Argentina"), ("MX", "Mexico"), ("PT", "Portugal"),
    ("NL", "Netherlands"), ("SA", "Saudi Arabia"), ("JP", "Japan"),
    ("KR", "South Korea"), ("CA", "Canada"), ("AU", "Australia"),
    ("NG", "Nigeria"), ("ZA", "South Africa"), ("AE", "UAE"),
]

_GT_NS = "{https://trends.google.com/trending/rss}"


def fetch_google_trends(geo="US", limit=20):
    """Live trending searches for a country via Google Trends RSS.

    Returns [{title, traffic, news_title, picture}], freshest/biggest first.
    No API key, ~1 s.
    """
    url = f"https://trends.google.com/trending/rss?geo={urllib.parse.quote(geo)}"
    try:
        req = urllib.request.Request(url, headers=UA)
        with urllib.request.urlopen(req, timeout=10) as resp:
            raw = resp.read().decode("utf-8", "ignore")
        root = ET.fromstring(raw)
    except Exception:
        return []

    _FOOTBALL = (
        "football", "soccer", "fifa", "world cup", "uefa", "premier", "la liga",
        "messi", "ronaldo", "mbapp", "haaland", "neymar", "vs", " v ", "fc ",
        "united", "city", "madrid", "barcelona", "psg", "bayern", "goal",
        "match", "cup", "league", "striker", "midfielder", "transfer",
        "copa", "mundo", "mundial", "seleccion", "selecao", "futbol", "futebol",
        "champions", "tabela", "partido", "jogo",
    )

    out = []
    for item in root.iter("item"):
        title = (item.findtext("title") or "").strip()
        if not title:
            continue
        traffic = (item.findtext(f"{_GT_NS}approx_traffic") or "").strip()
        picture = (item.findtext(f"{_GT_NS}picture") or "").strip()
        # First related news headline gives extra context for the script.
        news_title = ""
        for ni in item.iter(f"{_GT_NS}news_item"):
            nt = ni.findtext(f"{_GT_NS}news_item_title")
            if nt and nt.strip():
                news_title = nt.strip()
                break
        blob = (title + " " + news_title).lower()
        is_football = any(k in blob for k in _FOOTBALL)
        out.append({
            "title": title,
            "traffic": traffic,
            "news_title": news_title,
            "picture": picture,
            "football": is_football,
        })

    # Football-related trends first (most useful here), but keep all of them.
    out.sort(key=lambda r: not r["football"])
    return out[:limit]


if __name__ == "__main__":
    import time
    t0 = time.time()
    for row in fetch_trending_topics():
        print(f"[{row['angle']:<11}] {row['hours_ago']:>4}h  {row['title']}")
    print(f"\nfetched in {time.time() - t0:.1f}s")
    print("\n--- Google Trends (US) ---")
    for r in fetch_google_trends("US", 8):
        print(f"  {r['traffic']:>7}  {r['title']}  ::  {r['news_title'][:50]}")
