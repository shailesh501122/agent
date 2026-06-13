import json
import os
import random
import subprocess
import sys
import urllib.parse
import urllib.request
from pathlib import Path

import config

# Use the yt-dlp that lives in the same venv as this Python process.
# Falls back to the global yt-dlp if not found in venv.
_YTDLP = str(Path(sys.executable).parent / "yt-dlp")
if not Path(_YTDLP).exists():
    _YTDLP = "yt-dlp"

# Royalty-risk-reduced search suffixes — WC 2026 fan/atmosphere/skills
# content, deliberately NOT official broadcast highlights (copyright strikes).
SEARCH_SUFFIXES = [
    "world cup 2026 fans celebration",
    "world cup 2026 fan reaction",
    "world cup 2026 stadium atmosphere",
    "world cup fans crazy reaction",
    "football skills freestyle",
    "soccer freestyle skills",
]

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


def _fetch_dailymotion(scene_text, workdir, index):
    """Search Dailymotion API then download via yt-dlp — no bot detection."""
    kw = _keywords(scene_text)
    base = " ".join(kw[:2]) if kw else "football"
    query = f"{base} world cup 2026 fans"

    videos = _dailymotion_search(query, limit=10)
    if not videos:
        videos = _dailymotion_search("world cup 2026 fans celebration", limit=10)
    if not videos:
        videos = _dailymotion_search("football soccer skills", limit=10)
    if not videos:
        return None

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

    cmd = [
        _YTDLP,
        f"ytsearch3:{query}",
        "--format",
        (f"bestvideo[height<={config.SOURCE_MAX_HEIGHT}][ext=mp4]+bestaudio[ext=m4a]/"
         f"bestvideo[height<={config.SOURCE_MAX_HEIGHT}]+bestaudio/"
         f"best[height<={config.SOURCE_MAX_HEIGHT}]/best"),
        "--format-sort", f"res:{config.SOURCE_MAX_HEIGHT},fps,vbr",
        "--merge-output-format", "mp4",
        "--output", out_tmpl,
        "--no-playlist",
        "--match-filter", "duration > 20 & height >= 720",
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

def fetch_clip(scene_text, workdir, index):
    """Return path to a downloaded video clip, or None to use fallback card."""
    # 0. Reuse already-downloaded footage
    existing = workdir / f"raw_clip_{index}.mp4"
    if existing.exists() and existing.stat().st_size > 10_000:
        return existing

    # 1. Dailymotion via yt-dlp (no bot detection)
    clip = _fetch_dailymotion(scene_text, workdir, index)
    if clip:
        return clip

    # 2. YouTube via yt-dlp with tv_embedded client
    clip = _fetch_ytdlp(scene_text, workdir, index)
    if clip:
        return clip

    # 3. Pixabay (free API, requires PIXABAY_API_KEY)
    clip = _fetch_pixabay(scene_text, workdir, index)
    if clip:
        return clip

    # 4. Pexels royalty-free stock (requires PEXELS_API_KEY)
    clip = _fetch_pexels(scene_text, workdir, index)
    if clip:
        return clip

    return None
