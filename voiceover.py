"""Voiceover generation with natural delivery and word-level timings.

- Per-scene rate/pitch variation so narration doesn't sound flat/robotic.
- Captures word boundary timestamps from edge-tts (used for synced captions).
- Pads each scene with a short silence so video scene length == audio length
  (fixes the progressive audio/video drift the old pipeline had).
"""
import asyncio
import json
import random
import subprocess

import edge_tts

import config


def get_duration(path):
    out = subprocess.run(
        [
            "ffprobe", "-v", "error",
            "-show_entries", "format=duration",
            "-of", "default=noprint_wrappers=1:nokey=1",
            str(path),
        ],
        capture_output=True, text=True, check=True,
    )
    return float(out.stdout.strip())


def _variation(scene_index):
    """Small deterministic per-scene rate/pitch changes = human-like variety."""
    rng = random.Random(scene_index * 9973 + 7)
    try:
        base_rate = int(config.TTS_RATE.replace("%", "").replace("+", ""))
    except ValueError:
        base_rate = 3
    rate = base_rate + rng.choice([-1, 0, 1, 2])
    if scene_index == 0:
        rate += 2  # hook scene: a touch more energy
    pitch = rng.choice([-2, 0, 2, 3])
    rate_s = f"+{rate}%" if rate >= 0 else f"{rate}%"
    pitch_s = f"+{pitch}Hz" if pitch >= 0 else f"{pitch}Hz"
    return rate_s, pitch_s


async def _synth_stream(text, path, rate, pitch):
    """Synthesize speech AND capture word boundary timings (seconds)."""
    tts = edge_tts.Communicate(text, config.TTS_VOICE, rate=rate, pitch=pitch)
    words = []
    with open(path, "wb") as f:
        async for chunk in tts.stream():
            if chunk["type"] == "audio":
                f.write(chunk["data"])
            elif chunk["type"] == "WordBoundary":
                start = chunk["offset"] / 1e7
                dur = chunk["duration"] / 1e7
                words.append(
                    {"word": chunk["text"], "start": round(start, 3),
                     "end": round(start + dur, 3)}
                )
    return words


async def _synth(text, path):
    """Backwards-compatible plain synth (no timings, no padding)."""
    tts = edge_tts.Communicate(text, config.TTS_VOICE, rate=config.TTS_RATE)
    await tts.save(str(path))


def synth_scene(text, workdir, index):
    """Generate one scene's voiceover.

    Writes:
      scene_{i}.raw.mp3   - raw TTS output
      scene_{i}.mp3       - padded + format-normalized (used in the video)
      scene_{i}.words.json- word timings for caption sync
    Returns {"path", "duration", "words"}.
    """
    raw = workdir / f"scene_{index}.raw.mp3"
    final = workdir / f"scene_{index}.mp3"

    rate, pitch = _variation(index)
    words = asyncio.run(_synth_stream(text, raw, rate, pitch))

    # Pad with a short breath of silence and normalize sample format so all
    # scenes concat cleanly and video stays in sync with audio.
    subprocess.run(
        [
            "ffmpeg", "-y", "-i", str(raw),
            "-af", f"apad=pad_dur={config.SCENE_GAP}",
            "-ar", "44100", "-ac", "2", "-b:a", "192k",
            str(final),
        ],
        check=True, capture_output=True,
    )

    (workdir / f"scene_{index}.words.json").write_text(
        json.dumps(words), encoding="utf-8"
    )
    return {"path": final, "duration": get_duration(final), "words": words}


def generate_voiceovers(script, workdir):
    return [
        synth_scene(scene["narration"], workdir, i)
        for i, scene in enumerate(script["scenes"])
    ]
