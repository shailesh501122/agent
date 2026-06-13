"""Video renderer.

Upgrades vs the old version:
- Word-synced animated captions (ASS, burned in) using edge-tts word timings.
- Background music auto-ducked under the voiceover (sidechain compression).
- Voiceover polished with EQ + compression + loudness normalization (-14 LUFS).
- Ken Burns motion on fallback gradient cards (no more static frames).
- Random start offset into source clips for variety.
- A/V sync fixed: scene video length == padded scene audio length.
"""
import random
import subprocess
import textwrap

from PIL import Image, ImageDraw, ImageFilter, ImageFont

import config
import footage_fetcher
import music_fetcher

W, H = config.VIDEO_WIDTH, config.VIDEO_HEIGHT

# Layout values below were tuned for 1080x1920 — scale them to current res.
SCALE = W / 1080


def s(v):
    return int(v * SCALE)


# Common high-quality x264 settings
X264 = ["-c:v", "libx264", "-crf", config.VIDEO_CRF,
        "-preset", config.VIDEO_PRESET, "-profile:v", "high",
        "-pix_fmt", "yuv420p"]

PALETTES = [
    ((10, 25, 60), (90, 10, 120)),
    ((5, 50, 30), (10, 90, 140)),
    ((60, 10, 10), (120, 60, 5)),
    ((20, 20, 35), (10, 80, 80)),
]

FONT_PATHS = [
    "C:/Windows/Fonts/arialbd.ttf",
    "C:/Windows/Fonts/arial.ttf",
    "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
    "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf",
]


def _font(size):
    for p in FONT_PATHS:
        try:
            return ImageFont.truetype(p, size)
        except OSError:
            continue
    return ImageFont.load_default()


def _gradient(c1, c2):
    img = Image.new("RGB", (W, H))
    for y in range(H):
        t = y / H
        img.paste(
            tuple(int(a + (b - a) * t) for a, b in zip(c1, c2)),
            (0, y, W, y + 1),
        )
    return img


def _fallback_card(text, scene_num, total, palette):
    """Gradient card used when no real footage is available."""
    img = _gradient(*palette)
    draw = ImageDraw.Draw(img)
    for _ in range(40):
        x, y = random.randint(0, W), random.randint(0, H)
        r = random.randint(1, 3)
        draw.ellipse([x, y, x + r, y + r], fill=(255, 255, 255, 30))
    if not config.TEXT_OVERLAY:
        # Clean mode: captions are burned in at the final stage instead.
        return img.filter(ImageFilter.SMOOTH)
    badge_font = _font(s(44))
    draw.text((s(60), s(100)), f"FOOTBALL FACTS  {scene_num}/{total}",
              font=badge_font, fill=(255, 215, 0))
    main_font = _font(s(96))
    lines = textwrap.wrap(text.upper(), width=16)
    line_h = s(120)
    block_h = len(lines) * line_h
    y = (H - block_h) // 2
    for line in lines:
        lw = draw.textlength(line, font=main_font)
        x = (W - lw) // 2
        draw.text((x + s(5), y + s(5)), line, font=main_font, fill=(0, 0, 0))
        draw.text((x, y), line, font=main_font, fill=(255, 255, 255))
        y += line_h
    return img.filter(ImageFilter.SMOOTH)


def _probe_duration(path):
    try:
        out = subprocess.run(
            ["ffprobe", "-v", "error", "-show_entries", "format=duration",
             "-of", "default=noprint_wrappers=1:nokey=1", str(path)],
            capture_output=True, text=True, check=True,
        )
        return float(out.stdout.strip())
    except Exception:
        return None


def _clip_plain(clip_path, duration, workdir, index, sharpen=False, punch_zoom=False):
    """Resize/crop real clip to 9:16, random start offset for variety.

    sharpen   — adds 'sharpen + clarity' (unsharp + saturation) like the CapCut
                highlight workflow, for crisp, punchy footage.
    punch_zoom — slow push-in to approximate following the action.
    """
    out = workdir / f"scene_{index}.mp4"
    ss = []
    src_dur = _probe_duration(clip_path)
    if src_dur and src_dur > duration + 1.5:
        start = random.uniform(0, src_dur - duration - 0.5)
        ss = ["-ss", f"{start:.2f}"]

    vf = (f"scale={W}:{H}:force_original_aspect_ratio=increase:flags=lanczos,"
          f"crop={W}:{H},setsar=1")
    if punch_zoom:
        frames = max(int(duration * config.FPS), 1)
        vf += (f",scale={int(W * 1.4)}:-2,"
               f"zoompan=z='min(1+0.12*on/{frames},1.14)':d={frames}:"
               f"x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)':s={W}x{H}:fps={config.FPS}")
    if sharpen:
        # Crisp + slightly punchier colour — the highlight-reel look.
        vf += ",unsharp=5:5:0.9:5:5:0.0,eq=saturation=1.18:contrast=1.06"

    subprocess.run(
        [
            "ffmpeg", "-y",
            *ss,
            "-i", str(clip_path),
            "-t", str(duration),
            "-vf", vf,
            "-r", str(config.FPS),
            *X264,
            "-an",
            str(out),
        ],
        check=True, capture_output=True,
    )
    return out


def _card_to_clip(card_img, duration, workdir, index):
    """Gradient card -> clip with slow Ken Burns zoom (no static frames)."""
    img_path = workdir / f"scene_{index}.png"
    card_img.save(img_path)
    out = workdir / f"scene_{index}.mp4"
    frames = max(int(duration * config.FPS), 1)
    # Pre-upscale to reduce zoompan jitter, then slow 10% push-in.
    zoom = (
        f"scale={int(W * 1.5)}:-2,"
        f"zoompan=z='min(1+0.10*on/{frames},1.12)':d={frames}:"
        f"x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)':"
        f"s={W}x{H}:fps={config.FPS}"
    )
    try:
        subprocess.run(
            [
                "ffmpeg", "-y", "-i", str(img_path),
                "-vf", zoom, "-frames:v", str(frames),
                *X264, "-an", str(out),
            ],
            check=True, capture_output=True,
        )
        return out
    except subprocess.CalledProcessError:
        # Fallback: static card (old behaviour) if zoompan unavailable.
        subprocess.run(
            [
                "ffmpeg", "-y", "-loop", "1", "-i", str(img_path),
                "-t", str(duration), *X264, "-r", str(config.FPS),
                "-vf", f"scale={W}:{H}:flags=lanczos", "-an", str(out),
            ],
            check=True, capture_output=True,
        )
        return out


# ── Word-synced captions (ASS) ───────────────────────────────────────────────

def _ass_time(t):
    t = max(t, 0.0)
    h = int(t // 3600)
    m = int(t % 3600 // 60)
    sec = t % 60
    return f"{h}:{m:02d}:{sec:05.2f}"


ASS_HEADER = """[Script Info]
ScriptType: v4.00+
PlayResX: 1080
PlayResY: 1920
WrapStyle: 2
ScaledBorderAndShadow: yes

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Cap,Arial,86,&H00FFFFFF,&H00FFFFFF,&H00000000,&H96000000,-1,0,0,0,100,100,1,0,1,5,2,2,60,60,640,1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""

POP = r"{\fad(40,40)\fscx78\fscy78\t(0,70,\fscx100\fscy100)}"


def _build_captions_ass(scene_audio, path):
    """Group words into 1-3 word chunks synced to the voiceover."""
    events = []
    offset = 0.0
    for audio in scene_audio:
        words = audio.get("words") or []
        chunk = []

        def flush():
            if not chunk:
                return
            start = offset + chunk[0]["start"]
            end = offset + chunk[-1]["end"] + 0.10
            text = " ".join(w["word"] for w in chunk).upper()
            text = (text.replace("{", "").replace("}", "")
                        .replace("\n", " ").strip())
            if text:
                events.append([start, end, text])
            chunk.clear()

        for w in words:
            chunk.append(w)
            span = chunk[-1]["end"] - chunk[0]["start"]
            if len(chunk) >= 3 or span > 1.1:
                flush()
        flush()
        offset += audio["duration"]

    if not events:
        return False

    # Prevent overlapping events
    for i in range(len(events) - 1):
        if events[i][1] > events[i + 1][0]:
            events[i][1] = max(events[i][0] + 0.05, events[i + 1][0] - 0.01)

    lines = [
        f"Dialogue: 0,{_ass_time(st)},{_ass_time(en)},Cap,,0,0,0,,{POP}{tx}"
        for st, en, tx in events
    ]
    path.write_text(ASS_HEADER + "\n".join(lines) + "\n", encoding="utf-8")
    return True


# ── Voiceover/music audio chain ──────────────────────────────────────────────

# EQ + gentle compression: warmer, broadcast-style voice
VO_CHAIN = ("highpass=f=70,"
            "acompressor=threshold=0.125:ratio=3:attack=10:release=180:makeup=1.4")
LOUDNORM = "loudnorm=I=-14:TP=-1.5:LRA=11"


def _final_merge(concat_file, full_audio, music_path, captions, workdir, out_path):
    cmd = ["ffmpeg", "-y",
           "-f", "concat", "-safe", "0", "-i", str(concat_file),
           "-i", str(full_audio)]
    if music_path:
        cmd += ["-stream_loop", "-1", "-i", str(music_path)]

    fc = []
    if captions:
        fc.append("[0:v]subtitles=captions.ass[v]")
    if music_path:
        fc.append(f"[1:a]{VO_CHAIN},asplit=2[vo][sc]")
        fc.append(f"[2:a]volume={config.MUSIC_VOLUME}[mus]")
        fc.append("[mus][sc]sidechaincompress="
                  "threshold=0.02:ratio=12:attack=8:release=350[duck]")
        fc.append("[vo][duck]amix=inputs=2:duration=first:"
                  f"dropout_transition=0:normalize=0,{LOUDNORM}[aout]")
    else:
        fc.append(f"[1:a]{VO_CHAIN},{LOUDNORM}[aout]")

    cmd += ["-filter_complex", ";".join(fc)]
    cmd += ["-map", "[v]" if captions else "0:v", "-map", "[aout]"]
    if captions:
        cmd += [*X264]
    else:
        cmd += ["-c:v", "copy"]
    cmd += ["-c:a", "aac", "-b:a", config.AUDIO_BITRATE,
            "-shortest", "-movflags", "+faststart", str(out_path)]
    # cwd=workdir so 'captions.ass' resolves without Windows path escaping
    subprocess.run(cmd, check=True, capture_output=True, cwd=str(workdir))


def _final_merge_simple(concat_file, full_audio, out_path):
    """Old-style merge — last-resort fallback so a video is always produced."""
    subprocess.run(
        [
            "ffmpeg", "-y",
            "-f", "concat", "-safe", "0", "-i", str(concat_file),
            "-i", str(full_audio),
            "-c:v", "copy",
            "-c:a", "aac", "-b:a", config.AUDIO_BITRATE,
            "-shortest", "-movflags", "+faststart",
            str(out_path),
        ],
        check=True, capture_output=True,
    )


# ── Main entry point ─────────────────────────────────────────────────────────

def render_video(script, scene_audio, workdir, out_path, progress_cb=None):
    """Render the short. progress_cb(frac, step) reports 0.0-1.0 progress."""
    def _p(frac, step):
        if progress_cb:
            progress_cb(min(frac, 1.0), step)

    # Highlight reels: footage focused on one player, sharpened + punch-zoomed.
    highlight = script.get("seed_type") == "player_highlight"
    focus_player = script.get("player") if highlight else None

    palette = random.choice(PALETTES)
    total = len(script["scenes"])
    scene_clips = []
    steps = total + 2  # scenes + audio concat + final merge

    for i, (scene, audio) in enumerate(zip(script["scenes"], scene_audio)):
        # Scene audio is already padded — video matches it exactly (A/V sync).
        duration = audio["duration"]
        _p(i / steps, f"Scene {i + 1}/{total}: fetching footage")
        print(f"         scene {i + 1}/{total}: fetching footage...", end=" ", flush=True)

        clip_path = footage_fetcher.fetch_clip(scene["text"], workdir, i,
                                               focus=focus_player)
        if clip_path:
            _p((i + 0.5) / steps, f"Scene {i + 1}/{total}: encoding")
            print("got clip, encoding...")
            try:
                scene_clips.append(_clip_plain(
                    clip_path, duration, workdir, i,
                    sharpen=highlight, punch_zoom=highlight))
                continue
            except subprocess.CalledProcessError:
                print(f"         scene {i + 1}: processing failed, using fallback card")
        else:
            print("no footage, using fallback card")

        card = _fallback_card(scene["text"], i + 1, total, palette)
        scene_clips.append(_card_to_clip(card, duration, workdir, i))

    # Concatenate scene clips
    concat_file = workdir / "video_concat.txt"
    concat_file.write_text(
        "\n".join(f"file '{p.resolve()}'" for p in scene_clips)
    )

    # Concatenate voiceover audio
    _p(total / steps, "Combining voiceover audio")
    audio_paths = [audio["path"].resolve() for audio in scene_audio]
    audio_list = workdir / "audio_concat.txt"
    audio_list.write_text("\n".join(f"file '{p}'" for p in audio_paths))
    full_audio = workdir / "voiceover_full.mp3"
    subprocess.run(
        ["ffmpeg", "-y", "-f", "concat", "-safe", "0",
         "-i", str(audio_list), "-c", "copy", str(full_audio)],
        check=True, capture_output=True,
    )

    # Captions (word-synced, burned in)
    captions = False
    if config.CAPTIONS:
        captions = _build_captions_ass(scene_audio, workdir / "captions.ass")

    # Background music (auto-downloaded, copyright-safe, credited)
    music_path = None
    if config.MUSIC:
        music_path, credit = music_fetcher.get_music()
        if music_path and credit:
            (workdir / "music_credit.txt").write_text(credit, encoding="utf-8")

    _p((total + 1) / steps, "Final mix: captions + music + voiceover")
    try:
        _final_merge(concat_file, full_audio, music_path, captions,
                     workdir, out_path)
    except subprocess.CalledProcessError as exc:
        err = (exc.stderr or b"").decode(errors="replace")[-500:]
        print(f"[render] enhanced merge failed, falling back to simple merge:\n{err}")
        _final_merge_simple(concat_file, full_audio, out_path)
    return out_path
