import os
from pathlib import Path

BASE_DIR = Path(__file__).parent
OUTPUT_DIR = BASE_DIR / "output"
ASSETS_DIR = BASE_DIR / "assets"
OUTPUT_DIR.mkdir(exist_ok=True)
ASSETS_DIR.mkdir(exist_ok=True)

OPENAI_API_KEY = os.getenv("OPENAI_API_KEY", "")
OPENROUTER_API_KEY = os.getenv("OPENROUTER_API_KEY", "")
FOOTBALL_DATA_API_KEY = os.getenv("FOOTBALL_DATA_API_KEY", "")
PEXELS_API_KEY = os.getenv("PEXELS_API_KEY", "")
PIXABAY_API_KEY = os.getenv("PIXABAY_API_KEY", "")

# Account with this email is auto-granted admin (unlimited credits).
ADMIN_EMAIL = os.getenv("ADMIN_EMAIL", "admin@gmail.com").strip().lower()

# Auto-pilot scheduler: every N hours, generate a trending Short and post it
# PUBLIC to YouTube (attributed to the admin account). Title gets these tags.
SCHEDULER_ENABLED = os.getenv("SCHEDULER_ENABLED", "0") == "1"
SCHEDULE_INTERVAL_HOURS = float(os.getenv("SCHEDULE_INTERVAL_HOURS", "1"))
SCHEDULE_PRIVACY = os.getenv("SCHEDULE_PRIVACY", "public")
SCHEDULE_TITLE_TAGS = os.getenv("SCHEDULE_TITLE_TAGS", "#Shorts #FIFA").split()

# 4K vertical (Shorts). Set QUALITY_PRESET to "1080p" for faster renders.
QUALITY_PRESET = os.getenv("QUALITY_PRESET", "4k")

if QUALITY_PRESET == "4k":
    VIDEO_WIDTH = 2160
    VIDEO_HEIGHT = 3840
else:
    VIDEO_WIDTH = 1080
    VIDEO_HEIGHT = 1920

FPS = 60

# Encoding quality (lower CRF = better quality, bigger file)
VIDEO_CRF = os.getenv("VIDEO_CRF", "17")
VIDEO_PRESET = os.getenv("VIDEO_PRESET", "medium")  # "slow" = best, much slower
AUDIO_BITRATE = "256k"

# Max source footage height to download (4K)
SOURCE_MAX_HEIGHT = 2160

# Legacy full-text overlay (off) — replaced by word-synced captions below.
TEXT_OVERLAY = os.getenv("TEXT_OVERLAY", "0") == "1"

# Word-synced animated captions burned onto the video (modern Shorts style)
CAPTIONS = os.getenv("CAPTIONS", "1") == "1"

# Background music: auto-downloaded copyright-safe NCS tracks (credited in
# description), ducked under the voiceover. Drop your own MP3s in assets/music.
MUSIC = os.getenv("MUSIC", "1") == "1"
MUSIC_VOLUME = float(os.getenv("MUSIC_VOLUME", "0.20"))

# Silence appended to each scene's audio (keeps video/audio in sync and
# gives a natural breath between scenes)
SCENE_GAP = 0.45

# Most natural/engaging US-English neural voice in edge-tts.
# Alternatives: en-US-BrianMultilingualNeural, en-US-AvaMultilingualNeural (female)
TTS_VOICE = "en-US-AndrewMultilingualNeural"
TTS_RATE = "+3%"

# football-data.org competitions to scan for latest results
# World Cup 2026 mode: only WC matches drive content
COMPETITIONS = os.getenv("COMPETITIONS", "WC")

YOUTUBE_CLIENT_SECRETS = BASE_DIR / "client_secrets.json"
YOUTUBE_TOKEN_FILE = BASE_DIR / "token.json"
YOUTUBE_CATEGORY_ID = "17"
YOUTUBE_PRIVACY = os.getenv("YOUTUBE_PRIVACY", "private")

# Auto-pipeline: upload each finished video to YouTube, then (optionally) delete
# its workdir from this server to save disk. AUTO_DELETE only ever runs AFTER a
# confirmed successful upload — an un-uploaded video is never deleted.
AUTO_UPLOAD = os.getenv("AUTO_UPLOAD", "0") == "1"
AUTO_DELETE = os.getenv("AUTO_DELETE", "0") == "1"

# Fallback topics if no fresh WC match data — still framed around WC 2026
TOPICS = [
    "World Cup 2026: first ever 48-team World Cup — what changed",
    "World Cup 2026 host cities and stadiums across USA, Mexico, Canada",
    "Records that could be broken at World Cup 2026",
    "Biggest World Cup group-stage upsets of all time",
    "World Cup penalty shootout records heading into 2026",
    "Fastest goals in World Cup history",
    "Youngest players to score at a World Cup",
    "World Cup hat-trick records",
]
