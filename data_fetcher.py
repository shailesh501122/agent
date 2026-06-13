"""Content seeds: latest real results from all top leagues, ranked by drama."""
import json
import random
import time
import urllib.request
from datetime import date, timedelta

import config

COMP_NAMES = {
    "PL": "Premier League", "CL": "Champions League", "PD": "La Liga",
    "SA": "Serie A", "BL1": "Bundesliga", "FL1": "Ligue 1",
    "WC": "World Cup", "EC": "European Championship",
}
COMP_WEIGHT = {"CL": 3, "WC": 3, "EC": 3, "PL": 2}


def _api_get(url):
    req = urllib.request.Request(
        url, headers={"X-Auth-Token": config.FOOTBALL_DATA_API_KEY}
    )
    with urllib.request.urlopen(req, timeout=15) as resp:
        return json.loads(resp.read().decode())


def _parse_matches(data):
    today = date.today()
    matches = []
    for m in data.get("matches", []):
        status = m.get("status")
        live = status in ("IN_PLAY", "PAUSED")
        if status != "FINISHED" and not live:
            continue
        ft = m.get("score", {}).get("fullTime", {})
        hg, ag = ft.get("home"), ft.get("away")
        if live and (hg is None or ag is None):
            # live matches: use current score
            cur = m.get("score", {})
            hg = (cur.get("fullTime", {}).get("home")
                  or cur.get("halfTime", {}).get("home") or 0)
            ag = (cur.get("fullTime", {}).get("away")
                  or cur.get("halfTime", {}).get("away") or 0)
        if hg is None or ag is None:
            continue
        comp_code = m.get("competition", {}).get("code", "")
        m_date = m.get("utcDate", "")[:10]
        try:
            days_ago = (today - date.fromisoformat(m_date)).days
        except ValueError:
            days_ago = 7
        # Drama score: goals + big-competition weight + close game + recency
        drama = (
            (hg + ag) * 2
            + COMP_WEIGHT.get(comp_code, 1) * 2
            + (2 if abs(hg - ag) <= 1 else 0)
            + max(0, 4 - days_ago)
            + (5 if live else 0)  # live right now = most viral
        )
        matches.append(
            {
                "competition": COMP_NAMES.get(comp_code, comp_code),
                "home": m["homeTeam"]["name"],
                "away": m["awayTeam"]["name"],
                "score": f"{hg}-{ag}",
                "status": "LIVE RIGHT NOW" if live else "finished",
                "date": m_date,
                "stage": m.get("stage", ""),
                "_drama": drama,
            }
        )
    return matches


def fetch_recent_results():
    """Latest finished matches across top leagues, most dramatic first."""
    if not config.FOOTBALL_DATA_API_KEY:
        return None

    matches = []
    for days in (1, 3, 7):
        date_from = (date.today() - timedelta(days=days)).isoformat()
        date_to = date.today().isoformat()

        # Single cross-competition request first
        url = (
            "https://api.football-data.org/v4/matches"
            f"?competitions={config.COMPETITIONS}"
            f"&dateFrom={date_from}&dateTo={date_to}"
        )
        try:
            matches = _parse_matches(_api_get(url))
        except Exception as exc:
            print(f"[data] cross-competition query failed: {exc}")
            # Fallback: per-competition (respect free-tier rate limit)
            matches = []
            for comp in config.COMPETITIONS.split(",")[:4]:
                comp_url = (
                    f"https://api.football-data.org/v4/competitions/{comp}/matches"
                    f"?dateFrom={date_from}&dateTo={date_to}"
                )
                try:
                    matches += _parse_matches(_api_get(comp_url))
                except Exception:
                    pass
                time.sleep(1.5)
        if matches:
            break

    if not matches:
        return None
    matches.sort(key=lambda m: m["_drama"], reverse=True)
    top = matches[:6]
    for m in top:
        m.pop("_drama", None)
    return top


def fetch_trending_seed():
    """Top viral storyline from Google News / Trends, built for a Short."""
    try:
        import trends_fetcher
    except Exception:
        return None
    topics = trends_fetcher.fetch_trending_topics()
    if not topics:
        return None
    return {
        "type": "trending_news",
        "data": topics,
        "instruction": (
            "These are the HOTTEST trending FIFA World Cup 2026 headlines "
            "right now, pulled live from Google News and Google Trends "
            "(predictions, lineups, injuries, star players, controversies, "
            "highlights, records). The 'hours_ago' field shows how fresh each "
            "is — prefer the freshest, most dramatic angle. Build the whole "
            "Short around ONE storyline and present it as breaking news that "
            "JUST dropped — 'this just happened', 'right now', 'minutes ago'. "
            "Open scene 1 with the single most shocking detail so nobody "
            "swipes away. Use ONLY what the headlines state — do NOT invent "
            "scores, goalscorers, minutes, or quotes beyond the headline."
        ),
    }


def fetch_highlight_seed(player=None):
    """Player-focused highlight reel seed. Auto-picks the hottest trending
    player when none is given (falls back to a random current star)."""
    import random as _random
    try:
        import trends_fetcher
    except Exception:
        trends_fetcher = None

    topics = []
    if not player and trends_fetcher:
        topics = trends_fetcher.fetch_trending_topics()
        player = trends_fetcher.top_trending_player(topics)
    if not player and trends_fetcher:
        player = _random.choice(["Lionel Messi", "Cristiano Ronaldo",
                                 "Kylian Mbappe", "Erling Haaland",
                                 "Jude Bellingham", "Lamine Yamal"])
    player = player or "Lionel Messi"

    # Any fresh headline mentioning the player gives the script real context.
    context = [t["title"] for t in topics
               if player.split()[-1].lower() in t.get("title", "").lower()][:4]

    return {
        "type": "player_highlight",
        "player": player,
        "data": {"player": player, "recent_headlines": context},
        "instruction": (
            f"Create a high-energy HIGHLIGHT REEL script about {player} at the "
            "FIFA World Cup 2026. This is NOT a news report — it's a hype montage. "
            "Each scene's on-screen text must be SHORT and punchy (the player's "
            "name, a nickname like 'THE GOAT', a jaw-dropping stat, or a single "
            "hype word like 'UNSTOPPABLE'). The narration is an excited hype-man "
            "voice big-upping the player over fast clips. Keep every spoken line "
            "very short and explosive. Only use well-known facts about the player; "
            f"if recent_headlines are given, weave in what {player} just did. "
            "End on a question to drive comments."
        ),
    }


def get_content_seed(mode="auto"):
    """mode: 'trending' (Google News/Trends first), 'live' (scores first),
    or 'auto' (trending, then scores, then evergreen)."""
    if mode in ("auto", "trending"):
        trending = fetch_trending_seed()
        if trending:
            return trending
        if mode == "trending":
            # Explicit trending request but fetch failed — fall through.
            pass

    results = fetch_recent_results()
    if results:
        return {
            "type": "recent_results",
            "data": results,
            "instruction": (
                "These are REAL FIFA World Cup 2026 matches (some may be "
                "LIVE RIGHT NOW, others just finished). Pick the single most "
                "dramatic result or storyline and build the whole script "
                "around it. Present it as breaking World Cup 2026 coverage — "
                "'just happened', 'right now at the World Cup', 'tonight'. "
                "NEVER invent goalscorers, minutes, or details beyond the "
                "score data given — stick to teams, scores, and stage."
            ),
        }
    topic = random.choice(config.TOPICS)
    return {
        "type": "evergreen_topic",
        "data": topic,
        "instruction": f"Create a script about: {topic}. Use only well-established historical facts.",
    }
