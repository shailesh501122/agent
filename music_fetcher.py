"""Background music: copyright-safe NCS tracks, auto-downloaded once.

NoCopyrightSounds tracks are free to use in monetized YouTube videos as long
as the track is credited - the credit line is written to music_credit.txt by
the renderer and appended to the YouTube description by the uploader.

You can also drop your own MP3s into assets/music/ - they get picked too.
"""
import json
import random
import subprocess
import sys
from pathlib import Path

import config

MUSIC_DIR = config.ASSETS_DIR / "music"
CREDITS_FILE = MUSIC_DIR / "credits.json"

_YTDLP = str(Path(sys.executable).parent / "yt-dlp")
if not Path(_YTDLP).exists():
    _YTDLP = "yt-dlp"

# Well-known, long-stable NCS releases (id, credit line).
NCS_TRACKS = [
    ("TW9d8vYrVFQ", "Elektronomia - Sky High [NCS Release]"),
    ("K4DyBUG242c", "Cartoon - On & On (feat. Daniel Levi) [NCS Release]"),
    ("3nQNiWdeH2Q", "Janji - Heroes Tonight (feat. Johnning) [NCS Release]"),
    ("p7ZsBPK656s", "Disfigure - Blank [NCS Release]"),
    ("EP625xQIGzs", "Tobu - Hope [NCS Release]"),
    ("AOeY-nDp7hI", "Alan Walker - Spectre [NCS Release]"),
]


def _load_credits():
    if CREDITS_FILE.exists():
        try:
            return json.loads(CREDITS_FILE.read_text(encoding="utf-8"))
        except Exception:
            pass
    return {}


def _save_credit(filename, title):
    credits = _load_credits()
    credits[filename] = title
    CREDITS_FILE.write_text(json.dumps(credits, indent=2), encoding="utf-8")


def _download(track_id, title):
    out = MUSIC_DIR / f"{track_id}.mp3"
    if out.exists():
        return out
    cmd = [
        _YTDLP, f"https://www.youtube.com/watch?v={track_id}",
        "-x", "--audio-format", "mp3", "--audio-quality", "0",
        "-o", str(MUSIC_DIR / f"{track_id}.%(ext)s"),
        "--quiet", "--no-warnings", "--socket-timeout", "20",
    ]
    try:
        subprocess.run(cmd, check=True, capture_output=True, timeout=180)
    except Exception:
        return None
    if out.exists():
        _save_credit(out.name, title)
        return out
    return None


def get_music():
    """Return (path, credit_line) for a random track, or (None, '')."""
    MUSIC_DIR.mkdir(parents=True, exist_ok=True)
    tracks = list(MUSIC_DIR.glob("*.mp3"))
    if not tracks:
        for tid, title in random.sample(NCS_TRACKS, len(NCS_TRACKS))[:3]:
            if _download(tid, title):
                break
        tracks = list(MUSIC_DIR.glob("*.mp3"))
    if not tracks:
        return None, ""
    pick = random.choice(tracks)
    credit = _load_credits().get(pick.name, pick.stem)
    return pick, credit
