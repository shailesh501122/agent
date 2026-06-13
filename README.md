# Football Shorts Agent ⚽

Fully automated pipeline that generates FIFA World Cup YouTube Shorts:
fetches real football data → writes a script with Claude → AI voiceover →
renders a 9:16 video → uploads to YouTube.

100% original content (stats/facts format) — no copyrighted match footage,
so no Content ID claims or strikes.

## Pipeline

1. **data_fetcher.py** — pulls recent World Cup results from football-data.org
   (free API key), falls back to evergreen topics when no recent matches
2. **script_generator.py** — Claude writes a 5-scene script (hook → facts → CTA)
   with title, description, and tags
3. **voiceover.py** — free Microsoft Edge TTS narration per scene
4. **video_renderer.py** — Pillow scene cards + FFmpeg assembly, synced to audio
5. **youtube_uploader.py** — YouTube Data API v3 upload (private by default for review)

## Setup

```bash
pip install -r requirements.txt
# FFmpeg required: https://ffmpeg.org/download.html (or apt install ffmpeg)

export ANTHROPIC_API_KEY="sk-ant-..."        # required
export FOOTBALL_DATA_API_KEY="..."           # optional, football-data.org free tier
```

### YouTube upload (optional)
1. Google Cloud Console → create project → enable **YouTube Data API v3**
2. Create OAuth client (Desktop app) → download as `client_secrets.json` into project folder
3. First `--upload` run opens a browser to authorize; token is cached in `token.json`

## Usage

### Web UI (recommended)

```bash
python app.py                 # open http://localhost:5000
```

From the dashboard you can: generate shorts (4K or 1080p, custom topic, batch),
watch live job progress, preview videos, edit on-screen text and narration per
scene (voiceover auto-regenerates), reorder/add/delete scenes, swap in new
footage per scene, re-render, download, upload to YouTube, and delete videos.

### CLI

```bash
python main.py                # generate 1 short, no upload (review first)
python main.py --upload       # generate + upload as private
python main.py --count 3      # batch generate 3 shorts
```

Output lands in `output/<timestamp>/short.mp4` along with `script.json`.

## Quality

Default output is **4K vertical (2160×3840) at 60 fps**, CRF 17. Source
footage is fetched at the highest available resolution (up to 4K; sub-720p
sources are rejected). Tune via env vars:

```bash
QUALITY_PRESET=1080p   # faster renders
VIDEO_CRF=15           # higher quality (bigger files)
VIDEO_PRESET=slow      # best compression, much slower encode
```

## Scheduling (full automation)

```bash
# cron: one short daily at 9 AM
0 9 * * * cd /path/to/football-shorts-agent && python main.py --upload
```

Windows: Task Scheduler → run `python main.py --upload` daily.

## Recommendations

- Keep `YOUTUBE_PRIVACY = "private"` in config.py until you've reviewed a few
  outputs, then switch to `"public"`.
- YouTube requires disclosure for synthetic/AI content — tick the
  "altered content" box in Studio settings, and note that monetization
  policies penalize mass-produced low-effort uploads. Adding your own
  voiceover or commentary on top dramatically improves monetization odds.
- Customize `TOPICS` in config.py and the tone rules in
  `script_generator.SYSTEM_PROMPT` to build a channel identity.
- Swap `TTS_VOICE` (run `edge-tts --list-voices`) — e.g. `en-GB-RyanNeural`
  for a British commentary feel, or `hi-IN-MadhurNeural` for Hindi shorts.
