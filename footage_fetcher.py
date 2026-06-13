import json
import os
import random
import subprocess
import sys
import time
import urllib.parse
import urllib.request
from pathlib import Path

import config

# Use the yt-dlp that lives in the same venv as this Python process.
# Falls back to the global yt-dlp if not found in venv.
_YTDLP = str(Path(sys.executable).parent / "yt-dlp")
if not Path(_YTDLP).exists():
    _YTDLP = "yt-dlp"

# FIFA's OFFICIAL channels — clean, relevant, high-quality World Cup content
# (the same clips they post to Instagram). Shorts are already vertical 9:16.
# NOTE: this is FIFA-copyrighted footage; re-uploads may get Content ID claims.
FIFA_CHANNELS = [
    "https://www.youtube.com/@fifa/shorts",
    "https://www.youtube.com/@fifaworldcup/shorts",
    "https://www.youtube.com/@fifa/videos",
    "https://www.youtube.com/@fifaworldcup/videos",
]

# Cache the channel listing so we don't re-scrape it for every scene.
_FIFA_CACHE = {"ts": 0.0, "videos": []}
_FIFA_TTL = 1800  # 30 min

# Clean B-roll terms ONLY. Deliberately NO "reaction" / "podcast" / "review"
# (those return talking-head videos with SUBSCRIBE/LIKE banners burned in) and
# NO "highlights" (broadcaster-owned, copyright strikes). Cinematic, no-text.
SEARCH_SUFFIXES = [
    "soccer slow motion no text",
    "football cinematic b roll",
    "soccer stadium atmosphere 4k",
    "football skills freestyle no commentary",
    "soccer training cinematic",
    "football pitch aerial 4k",
]

# Words that flag junk sources (reactions, podcasts, watermarked compilations).
# If a result's title contains any of these, skip it.
JUNK_TITLE_TERMS = (
    "reaction", "react ", "podcast", "talk", "review", "breakdown", "analysis",
    "tier list", "subscribe", "vlog", "stream", "discussion", "debate",
    "press conference", "interview", "explained", "rant", "tactical",
)

PEXELS_FALLBACK_QUERIES = [
    "soccer fans celebrating", "football stadium crowd", "soccer player",
    "football match", "goalkeeper save", "soccer celebration",
    "football fans flags", "soccer kick",
]

PIXABAY_FALLBACK_QUERIES = [
    "soccer fans", "football stadium", "soccer", "football",
    "soccer player", "football skills", "goalkeeper",
]


def _keywords(text):
    stop = {"the", "a", "an", "and", "or", "in", "on", "at", "to", "for",
            "of", "with", "by", "is", "are", "was", "were", "who", "what",
            "most", "all", "ever", "only", "just", "have", "has", "did",
            "do", "how", "many", "world", "cup", "their", "that", "this",
            "these", "those", "some", "each", "both", "players", "player"}
    words = [w.strip("!?,.:") for w in text.lower().split()]
    return [w for w in words if len(w) > 3 and w not in stop][:3]


# ── FIFA official YouTube channels (primary, clean & relevant) ───────────────

def _fifa_video_list():
    """Recent videos from FIFA's official channels, cached for 30 min."""
    if (time.time() - _FIFA_CACHE["ts"]) < _FIFA_TTL and _FIFA_CACHE["videos"]:
        return _FIFA_CACHE["videos"]

    vids, seen = [], set()
    for url in FIFA_CHANNELS:
        try:
            out = subprocess.run(
                [_YTDLP, "--flat-playlist", "--playlist-end", "25",
                 "--no-warnings", "--print", "%(id)s\t%(title)s",
                 "--extractor-args", "youtube:player_client=tv_embedded", url],
                capture_output=True, text=True, timeout=60,
            )
            for line in out.stdout.splitlines():
                if "\t" not in line:
                    continue
                vid, title = line.split("\t", 1)
                vid = vid.strip()
                if vid and vid not in seen:
                    seen.add(vid)
                    vids.append({"id": vid, "title": title.strip()})
        except Exception:
            continue

    if vids:
        _FIFA_CACHE["ts"] = time.time()
        _FIFA_CACHE["videos"] = vids
    return vids


def _fetch_fifa(scene_text, workdir, index):
    """Download a clean clip from FIFA's official channel, matched to the scene."""
    vids = _fifa_video_list()
    if not vids:
        return None

    kw = _keywords(scene_text)

    def relevance(v):
        t = v["title"].lower()
        return sum(2 for k in kw if k in t) + (1 if "match" in t or "goal" in t else 0)

    ranked = sorted(vids, key=relevance, reverse=True)
    # Top keyword matches first, then mix in fresh ones for variety.
    candidates = ranked[:6] + random.sample(vids, min(6, len(vids)))
    seen_c, ordered = set(), []
    for v in candidates:
        if v["id"] not in seen_c:
            seen_c.add(v["id"])
            ordered.append(v)

    final = workdir / f"raw_clip_{index}.mp4"
    out_tmpl = str(workdir / f"raw_clip_{index}.%(ext)s")

    for v in ordered[:5]:
        url = f"https://www.youtube.com/watch?v={v['id']}"
        cmd = [
            _YTDLP, url,
            "--format",
            (f"bestvideo[height<={config.SOURCE_MAX_HEIGHT}][ext=mp4]+bestaudio[ext=m4a]/"
             f"bestvideo[height<={config.SOURCE_MAX_HEIGHT}]+bestaudio/"
             f"best[height<={config.SOURCE_MAX_HEIGHT}]/best"),
            "--format-sort", f"res:{config.SOURCE_MAX_HEIGHT},fps,vbr",
            "--merge-output-format", "mp4",
            "--output", out_tmpl,
            "--no-playlist",
            "--download-sections", "*2-27",   # skip intro frames, grab 25 s
            "--no-part", "--quiet", "--no-warnings", "--socket-timeout", "20",
            "--extractor-args", "youtube:player_client=tv_embedded",
        ]
        try:
            subprocess.run(cmd, check=True, capture_output=True, timeout=120)
            if final.exists() and final.stat().st_size > 10_000:
                return final
        except Exception:
            continue
    return None


# ── Dailymotion via yt-dlp (free, no bot detection) ─────────────────────────

def _dailymotion_search(query, limit=5):
    """Search Dailymotion API (no auth required) and return list of video IDs."""
    url = (
        "https://api.dailymotion.com/videos"
        f"?search={urllib.parse.quote(query)}&limit={limit}"
        "&fields=id,title,duration&longer_than=15"
    )
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
        with urllib.request.urlopen(req, timeout=10) as resp:
            return json.loads(resp.read().decode()).get("list", [])
    except Exception:
        return []


def _is_junk(title):
    t = (title or "").lower()
    return any(term in t for term in JUNK_TITLE_TERMS)


def _fetch_dailymotion(scene_text, workdir, index):
    """Search Dailymotion API then download via yt-dlp — no bot detection."""
    kw = _keywords(scene_text)
    base = " ".join(kw[:2]) if kw else "football"
    suffix = random.choice(SEARCH_SUFFIXES)
    query = f"{base} {suffix}"

    videos = _dailymotion_search(query, limit=12)
    if not videos:
        videos = _dailymotion_search("soccer cinematic b roll no text", limit=12)
    if not videos:
        videos = _dailymotion_search("football skills freestyle", limit=12)
    if not videos:
        return None

    # Drop reaction/podcast/watermarked junk by title.
    clean = [v for v in videos if not _is_junk(v.get("title"))]
    videos = clean or videos
    random.shuffle(videos)
    final = workdir / f"raw_clip_{index}.mp4"
    out_tmpl = str(workdir / f"raw_clip_{index}.%(ext)s")

    for v in videos[:5]:
        vid_url = f"https://www.dailymotion.com/video/{v['id']}"
        cmd = [
            _YTDLP,
            vid_url,
            "--format",
            (f"bestvideo[height<={config.SOURCE_MAX_HEIGHT}][ext=mp4]+bestaudio/"
             f"bestvideo[height<={config.SOURCE_MAX_HEIGHT}]+bestaudio/"
             f"best[height<={config.SOURCE_MAX_HEIGHT}]/best"),
            "--merge-output-format", "mp4",
            "--output", out_tmpl,
            "--download-sections", "*0-25",
            "--no-part",
            "--quiet",
            "--no-warnings",
            "--socket-timeout", "20",
        ]
        try:
            subprocess.run(cmd, check=True, capture_output=True, timeout=90)
            if final.exists() and final.stat().st_size > 10_000:
                return final
        except Exception:
            continue
    return None


# ── YouTube via yt-dlp (with tv_embedded client to reduce bot detection) ────

def _fetch_ytdlp(scene_text, workdir, index):
    """Search YouTube using tv_embedded client to avoid bot detection."""
    kw = _keywords(scene_text)
    suffix = random.choice(SEARCH_SUFFIXES)
    base = " ".join(kw[:2]) if kw else "football"
    query = f"{base} {suffix}"

    out_tmpl = str(workdir / f"raw_clip_{index}.%(ext)s")
    final = workdir / f"raw_clip_{index}.mp4"

    # Reject reaction/podcast/talking-head junk by title at download time.
    junk_re = "|".join(JUNK_TITLE_TERMS).replace(" ", r"\s")
    match_filter = (f"duration > 20 & duration < 600 & height >= 720 "
                    f"& title !~= '(?i)({junk_re})'")

    cmd = [
        _YTDLP,
        f"ytsearch5:{query}",
        "--format",
        (f"bestvideo[height<={config.SOURCE_MAX_HEIGHT}][ext=mp4]+bestaudio[ext=m4a]/"
         f"bestvideo[height<={config.SOURCE_MAX_HEIGHT}]+bestaudio/"
         f"best[height<={config.SOURCE_MAX_HEIGHT}]/best"),
        "--format-sort", f"res:{config.SOURCE_MAX_HEIGHT},fps,vbr",
        "--merge-output-format", "mp4",
        "--output", out_tmpl,
        "--no-playlist",
        "--match-filter", match_filter,
        "--download-sections", "*0-25",
        "--no-part",
        "--quiet",
        "--no-warnings",
        "--socket-timeout", "20",
        "--extractor-args", "youtube:player_client=tv_embedded",
    ]

    try:
        subprocess.run(cmd, check=True, capture_output=True, timeout=120)
        if final.exists() and final.stat().st_size > 10_000:
            return final
    except Exception:
        pass
    return None


# ── Pixabay (free, no key needed for basic, high quality) ────────────────────

def _fetch_pixabay(scene_text, workdir, index):
    """Fetch from Pixabay video API — free tier, no key required for public search."""
    if not config.PIXABAY_API_KEY:
        return None
    kw = _keywords(scene_text)
    queries = []
    if kw:
        queries.append("+".join(kw[:2]) + "+soccer")
    queries += [random.choice(PIXABAY_FALLBACK_QUERIES)]

    for query in queries:
        url = (
            f"https://pixabay.com/api/videos/"
            f"?key={config.PIXABAY_API_KEY}"
            f"&q={urllib.parse.quote(query)}"
            f"&per_page=10&video_type=film&min_height=720"
        )
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
            with urllib.request.urlopen(req, timeout=15) as resp:
                data = json.loads(resp.read().decode())
            hits = data.get("hits", [])
            if not hits:
                continue
            random.shuffle(hits)
            for hit in hits[:5]:
                videos = hit.get("videos", {})
                # prefer large > medium > small
                for size in ("large", "medium", "small"):
                    v = videos.get(size)
                    if v and v.get("url") and v.get("height", 0) >= 720:
                        clip_path = workdir / f"raw_clip_{index}.mp4"
                        try:
                            req2 = urllib.request.Request(
                                v["url"], headers={"User-Agent": "Mozilla/5.0"}
                            )
                            with urllib.request.urlopen(req2, timeout=60) as r:
                                clip_path.write_bytes(r.read())
                            if clip_path.stat().st_size > 10_000:
                                return clip_path
                        except Exception:
                            continue
        except Exception:
            continue
    return None


# ── Pexels (royalty-free fallback) ───────────────────────────────────────────

def _pexels_search(query):
    url = (
        "https://api.pexels.com/videos/search"
        f"?query={urllib.parse.quote(query)}&per_page=15"
    )
    req = urllib.request.Request(url, headers={"Authorization": config.PEXELS_API_KEY})
    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            return json.loads(resp.read().decode()).get("videos", [])
    except Exception:
        return []


def _best_pexels_file(video):
    files = [f for f in video.get("video_files", [])
             if f.get("file_type") == "video/mp4"]
    if not files:
        return None
    rank = {"uhd": 3, "hd": 2, "sd": 1}
    files.sort(key=lambda f: (rank.get(f.get("quality"), 0),
                              f.get("height") or 0), reverse=True)
    best = files[0]
    if (best.get("height") or 0) < 720:
        return None
    return best["link"]


def _fetch_pexels(scene_text, workdir, index):
    if not config.PEXELS_API_KEY:
        return None
    kw = _keywords(scene_text)
    queries = []
    if kw:
        queries.append(" ".join(kw[:2]) + " soccer")
    queries.append(random.choice(PEXELS_FALLBACK_QUERIES))

    for query in queries:
        videos = _pexels_search(query)
        if not videos:
            continue
        random.shuffle(videos)
        for video in videos[:5]:
            link = _best_pexels_file(video)
            if not link:
                continue
            clip_path = workdir / f"raw_clip_{index}.mp4"
            try:
                urllib.request.urlretrieve(link, str(clip_path))
                return clip_path
            except Exception:
                continue
    return None


# ── Public entry point ────────────────────────────────────────────────────────

def fetch_clip(scene_text, workdir, index, focus=None):
    """Return path to a downloaded video clip, or None to use fallback card.

    `focus` (e.g. a player name) biases every search toward that subject —
    used by Highlight mode to pull footage of one specific star.

    Priority: FIFA official → clean stock → filtered YouTube/Dailymotion.
    """
    # Bias all searches toward the focus subject (player) when set.
    if focus:
        scene_text = f"{focus} {scene_text}"

    # 0. Reuse already-downloaded footage
    existing = workdir / f"raw_clip_{index}.mp4"
    if existing.exists() and existing.stat().st_size > 10_000:
        return existing

    # 1. FIFA OFFICIAL channel — clean, relevant, official World Cup footage
    clip = _fetch_fifa(scene_text, workdir, index)
    if clip:
        return clip

    # 2. Pexels royalty-free stock — clean & professional (requires key)
    clip = _fetch_pexels(scene_text, workdir, index)
    if clip:
        return clip

    # 3. Pixabay royalty-free stock — also clean (requires key)
    clip = _fetch_pixabay(scene_text, workdir, index)
    if clip:
        return clip

    # 4. Dailymotion (last resort, junk-filtered)
    clip = _fetch_dailymotion(scene_text, workdir, index)
    if clip:
        return clip

    # 5. YouTube search (last resort, junk-filtered)
    clip = _fetch_ytdlp(scene_text, workdir, index)
    if clip:
        return clip

    return None
