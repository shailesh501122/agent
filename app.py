"""Football Shorts Agent — Web UI.

Run:  python app.py   then open http://localhost:5000
"""
import importlib
import json
import os
import threading
import uuid
from datetime import datetime
from pathlib import Path

from flask import Flask, jsonify, request, send_from_directory, render_template

import config

app = Flask(__name__)

JOBS = {}          # job_id -> {id, kind, status, log[], video?}
JOBS_LOCK = threading.Lock()


# ── helpers ──────────────────────────────────────────────────────────────────

def _apply_quality(preset):
    """Switch 4k/1080p at runtime by reloading config-dependent modules."""
    os.environ["QUALITY_PRESET"] = preset
    importlib.reload(config)
    import video_renderer
    importlib.reload(video_renderer)


def _new_job(kind):
    job = {"id": uuid.uuid4().hex[:8], "kind": kind, "status": "running",
           "log": [], "video": None, "started": datetime.now().strftime("%H:%M:%S"),
           "progress": 0, "step": "Starting..."}
    with JOBS_LOCK:
        JOBS[job["id"]] = job
    return job


def _log(job, msg):
    job["log"].append(msg)


def _progress(job, pct, step):
    job["progress"] = pct
    job["step"] = step


def _finish(job, ok=True, msg=None):
    job["status"] = "done" if ok else "error"
    job["progress"] = 100 if ok else job["progress"]
    job["step"] = "Complete" if ok else "Failed"
    if msg:
        job["log"].append(msg)


def _scene_audio_from_dir(workdir, script):
    import voiceover
    out = []
    for i in range(len(script["scenes"])):
        p = workdir / f"scene_{i}.mp3"
        wj = workdir / f"scene_{i}.words.json"
        words = []
        if wj.exists():
            try:
                words = json.loads(wj.read_text(encoding="utf-8"))
            except Exception:
                pass
        out.append({"path": p, "duration": voiceover.get_duration(p),
                    "words": words})
    return out


# ── background jobs ──────────────────────────────────────────────────────────

def _job_generate(job, quality, topic, mode="auto", auto_upload=None):
    try:
        _apply_quality(quality)
        import data_fetcher, script_generator, voiceover, video_renderer

        stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        workdir = config.OUTPUT_DIR / stamp
        workdir.mkdir(parents=True)
        job["video"] = stamp

        if mode == "highlight":
            _progress(job, 5, "Picking trending player for highlight reel...")
            _log(job, "1/4 Building player highlight reel...")
            seed = data_fetcher.fetch_highlight_seed(player=topic or None)
            _log(job, f"    player: {seed.get('player')}")
        elif topic:
            _progress(job, 5, "Using your custom topic...")
            _log(job, "1/4 Getting content seed...")
            seed = {"type": "custom",
                    "instruction": f"Create a YouTube Short about: {topic}",
                    "data": {"topic": topic}}
        elif mode == "trending":
            _progress(job, 5, "Fetching LIVE trending topics (Google News/Trends)...")
            _log(job, "1/4 Fetching LIVE trending topics...")
            seed = data_fetcher.get_content_seed(mode="trending")
            if seed.get("type") == "trending_news":
                _log(job, f"    trending: {seed['data'][0]['title']}")
        else:
            _progress(job, 5, "Fetching content seed...")
            _log(job, "1/4 Getting content seed...")
            seed = data_fetcher.get_content_seed(mode="auto")

        _progress(job, 20, "Generating script with AI...")
        _log(job, "2/4 Generating script...")
        script = script_generator.generate_script(seed)
        script["seed_type"] = seed.get("type", "unknown")
        if seed.get("player"):
            script["player"] = seed["player"]
        (workdir / "script.json").write_text(json.dumps(script, indent=2))
        _log(job, f"    title: {script['title']}")

        _progress(job, 40, f"Generating voiceovers for {len(script['scenes'])} scenes...")
        _log(job, "3/4 Generating voiceover...")
        scene_audio = voiceover.generate_voiceovers(script, workdir)
        _log(job, f"    {len(scene_audio)} scenes, "
                  f"{sum(a['duration'] for a in scene_audio):.1f}s")

        _progress(job, 60, f"Rendering {quality} video...")
        _log(job, f"4/4 Rendering {quality} video (this takes a while)...")
        video_renderer.render_video(
            script, scene_audio, workdir, workdir / "short.mp4",
            progress_cb=lambda f, step: _progress(job, 60 + int(f * 37), step),
        )
        # Resolve auto-upload: explicit request value wins, else server default.
        do_upload = config.AUTO_UPLOAD if auto_upload is None else auto_upload

        if do_upload:
            _progress(job, 96, "Uploading to YouTube...")
            _log(job, "5/5 Auto-uploading to YouTube...")
            try:
                import youtube_uploader
                vid = youtube_uploader.upload_to_youtube(workdir / "short.mp4", script)
            except Exception as up_err:
                vid = None
                _log(job, f"    upload failed: {up_err}")
                _finish(job, True, f"Video ready, but upload failed: {up_err}")
            else:
                if vid:
                    _log(job, f"    https://youtube.com/shorts/{vid}")
                    # Auto-delete from server ONLY after a confirmed upload.
                    if config.AUTO_DELETE:
                        _progress(job, 99, "Cleaning up server storage...")
                        try:
                            import shutil
                            shutil.rmtree(workdir)
                            job["video"] = None  # no local copy to open
                            _log(job, "    deleted from server (uploaded OK)")
                            _finish(job, True, f"Uploaded & cleaned up: "
                                               f"youtube.com/shorts/{vid}")
                        except Exception as del_err:
                            _log(job, f"    cleanup failed: {del_err}")
                            _finish(job, True, f"Uploaded: youtube.com/shorts/{vid} "
                                               f"(cleanup failed: {del_err})")
                    else:
                        _finish(job, True, f"Done — uploaded: youtube.com/shorts/{vid} "
                                           f"(privacy: {config.YOUTUBE_PRIVACY}).")
                else:
                    _finish(job, True, "Video ready — upload skipped (YouTube "
                                       "auth/credentials missing; see logs).")
        else:
            _progress(job, 98, "Finalizing...")
            _finish(job, True, "Done — video ready.")
    except Exception as e:
        _finish(job, False, f"Error: {e}")


def _job_rerender(job, stamp, quality):
    try:
        _apply_quality(quality)
        import video_renderer

        workdir = config.OUTPUT_DIR / stamp
        _progress(job, 10, "Loading scene audio...")
        script = json.loads((workdir / "script.json").read_text())
        _log(job, "Loading scene audio...")
        scene_audio = _scene_audio_from_dir(workdir, script)
        _progress(job, 15, f"Re-rendering at {quality}...")
        _log(job, f"Re-rendering at {quality} (reusing downloaded footage)...")
        video_renderer.render_video(
            script, scene_audio, workdir, workdir / "short.mp4",
            progress_cb=lambda f, step: _progress(job, 15 + int(f * 82), step),
        )
        _progress(job, 98, "Finalizing...")
        job["video"] = stamp
        _finish(job, True, "Re-render complete.")
    except Exception as e:
        _finish(job, False, f"Error: {e}")


def _job_upload(job, stamp):
    try:
        import youtube_uploader
        workdir = config.OUTPUT_DIR / stamp
        script = json.loads((workdir / "script.json").read_text())
        _progress(job, 10, "Preparing upload...")
        _log(job, "Uploading to YouTube...")
        _progress(job, 40, "Uploading to YouTube...")
        youtube_uploader.upload_to_youtube(workdir / "short.mp4", script)
        _progress(job, 98, "Finalizing upload...")
        _finish(job, True, "Uploaded (check YouTube Studio — privacy: "
                           f"{config.YOUTUBE_PRIVACY}).")
    except Exception as e:
        _finish(job, False, f"Error: {e}")


def _spawn(target, *args):
    job = _new_job(target.__name__.replace("_job_", ""))
    threading.Thread(target=target, args=(job, *args), daemon=True).start()
    return job


# ── API ──────────────────────────────────────────────────────────────────────

@app.get("/")
def index():
    return render_template("index.html")


@app.get("/api/videos")
def list_videos():
    items = []
    for d in sorted(config.OUTPUT_DIR.iterdir(), reverse=True):
        if not d.is_dir():
            continue
        script_file = d / "script.json"
        if not script_file.exists():
            continue
        try:
            script = json.loads(script_file.read_text())
        except Exception:
            continue
        mp4 = d / "short.mp4"
        items.append({
            "stamp": d.name,
            "title": script.get("title", d.name),
            "scenes": len(script.get("scenes", [])),
            "has_video": mp4.exists(),
            "size_mb": round(mp4.stat().st_size / 1e6, 1) if mp4.exists() else 0,
            "seed_type": script.get("seed_type", ""),
        })
    return jsonify(items)


@app.get("/api/status")
def status():
    """Data-source health: is live World Cup data available?"""
    return jsonify({
        "live_data": bool(config.FOOTBALL_DATA_API_KEY),
        "competitions": config.COMPETITIONS,
        "captions": config.CAPTIONS,
        "music": config.MUSIC,
        "auto_upload": config.AUTO_UPLOAD,
        "auto_delete": config.AUTO_DELETE,
        "yt_ready": config.YOUTUBE_TOKEN_FILE.exists(),
    })


@app.get("/api/script/<stamp>")
def get_script(stamp):
    workdir = config.OUTPUT_DIR / stamp
    script = json.loads((workdir / "script.json").read_text())
    for i, scene in enumerate(script["scenes"]):
        scene["has_audio"] = (workdir / f"scene_{i}.mp3").exists()
        scene["has_clip"] = (workdir / f"raw_clip_{i}.mp4").exists()
    return jsonify(script)


@app.post("/api/script/<stamp>")
def save_script(stamp):
    """Save edited title/scenes; regenerate voiceover for changed narrations."""
    import voiceover
    workdir = config.OUTPUT_DIR / stamp
    old = json.loads((workdir / "script.json").read_text())
    new = request.get_json(force=True)

    script = {k: v for k, v in old.items() if k not in ("scenes", "title")}
    script["title"] = new.get("title", old.get("title"))
    script["scenes"] = [{"text": s["text"], "narration": s["narration"]}
                        for s in new["scenes"]]

    regen = []
    for i, scene in enumerate(script["scenes"]):
        old_narr = old["scenes"][i]["narration"] if i < len(old["scenes"]) else None
        mp3 = workdir / f"scene_{i}.mp3"
        if scene["narration"] != old_narr or not mp3.exists():
            voiceover.synth_scene(scene["narration"], workdir, i)
            regen.append(i)
        old_text = old["scenes"][i]["text"] if i < len(old["scenes"]) else None
        if scene["text"] != old_text:
            # drop cached footage so new keywords fetch fresh clips? keep it —
            # text overlay changes don't require new footage
            pass

    # If scenes were deleted, remove leftover assets
    for i in range(len(script["scenes"]), len(old["scenes"])):
        for f in (workdir / f"scene_{i}.mp3", workdir / f"raw_clip_{i}.mp4",
                  workdir / f"scene_{i}.mp4", workdir / f"overlay_{i}.png",
                  workdir / f"scene_{i}.raw.mp3", workdir / f"scene_{i}.words.json"):
            f.unlink(missing_ok=True)

    (workdir / "script.json").write_text(json.dumps(script, indent=2))
    return jsonify({"ok": True, "voiceover_regenerated": regen})


@app.post("/api/scene/<stamp>/<int:i>/refetch")
def refetch_clip(stamp, i):
    """Delete cached footage for a scene so next render fetches a new clip."""
    workdir = config.OUTPUT_DIR / stamp
    (workdir / f"raw_clip_{i}.mp4").unlink(missing_ok=True)
    return jsonify({"ok": True})


@app.post("/api/generate")
def generate():
    data = request.get_json(force=True)
    quality = data.get("quality", "4k")
    topic = (data.get("topic") or "").strip() or None
    mode = data.get("mode", "auto")
    # None => fall back to server's AUTO_UPLOAD env default.
    auto_upload = data.get("auto_upload", None)
    jobs = [_spawn(_job_generate, quality, topic, mode, auto_upload)
            for _ in range(int(data.get("count", 1)))]
    return jsonify({"jobs": [j["id"] for j in jobs]})


@app.get("/api/trending")
def trending():
    """Live trending football headlines for the UI preview panel."""
    import trends_fetcher
    try:
        return jsonify(trends_fetcher.fetch_trending_topics())
    except Exception as e:
        return jsonify({"error": str(e)}), 500


@app.get("/api/trend-countries")
def trend_countries():
    """Country list for the Google Trends dropdown."""
    import trends_fetcher
    return jsonify([{"code": c, "name": n}
                    for c, n in trends_fetcher.TREND_COUNTRIES])


@app.get("/api/google-trends")
def google_trends():
    """Live Google Trends searches for the selected country."""
    import trends_fetcher
    geo = request.args.get("geo", "US")
    try:
        return jsonify(trends_fetcher.fetch_google_trends(geo))
    except Exception as e:
        return jsonify({"error": str(e)}), 500


@app.post("/api/rerender/<stamp>")
def rerender(stamp):
    quality = request.get_json(force=True).get("quality", "4k")
    job = _spawn(_job_rerender, stamp, quality)
    return jsonify({"job": job["id"]})


@app.post("/api/upload/<stamp>")
def upload(stamp):
    job = _spawn(_job_upload, stamp)
    return jsonify({"job": job["id"]})


@app.delete("/api/video/<stamp>")
def delete_video(stamp):
    import shutil
    target = (config.OUTPUT_DIR / stamp).resolve()
    if target.parent != config.OUTPUT_DIR.resolve() or not target.is_dir():
        return jsonify({"ok": False}), 400
    shutil.rmtree(target)
    return jsonify({"ok": True})


@app.get("/api/jobs")
def jobs():
    with JOBS_LOCK:
        items = sorted(JOBS.values(), key=lambda j: j["started"], reverse=True)
    return jsonify(items[:20])


@app.get("/media/<stamp>/<path:fname>")
def media(stamp, fname):
    return send_from_directory(config.OUTPUT_DIR / stamp, fname)


if __name__ == "__main__":
    print("Football Shorts Agent UI -> http://0.0.0.0:5000")
    app.run(host="0.0.0.0", port=5000, debug=False, threaded=True)
