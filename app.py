"""Shorts Studio — multi-tenant SaaS for automated football Shorts.

Production:  gunicorn -w 1 --threads 8 -b 0.0.0.0:5000 app:app
Local dev:   python app.py
"""
import importlib
import json
import os
import threading
import time
import uuid
from datetime import datetime
from functools import wraps
from pathlib import Path

from flask import (Flask, jsonify, request, send_from_directory,
                   render_template, redirect, url_for, abort)
from flask_login import (LoginManager, login_user, logout_user, login_required,
                         current_user)

import config
from models import db, User, Video

# ── App / extensions ─────────────────────────────────────────────────────────

app = Flask(__name__)
app.config["SECRET_KEY"] = os.getenv("SECRET_KEY", "dev-change-me-in-prod")

# PostgreSQL in prod (DATABASE_URL), SQLite fallback for local dev.
_db_url = os.getenv("DATABASE_URL", "sqlite:///shorts.db")
if _db_url.startswith("postgres://"):          # Heroku/Render style → SQLAlchemy
    _db_url = _db_url.replace("postgres://", "postgresql://", 1)
app.config["SQLALCHEMY_DATABASE_URI"] = _db_url
app.config["SQLALCHEMY_TRACK_MODIFICATIONS"] = False
app.config["SQLALCHEMY_ENGINE_OPTIONS"] = {"pool_pre_ping": True, "pool_recycle": 280}

db.init_app(app)

login_manager = LoginManager(app)
login_manager.login_view = "login_page"

JOBS = {}          # job_id -> {..., user_id, stamp}
JOBS_LOCK = threading.Lock()


@login_manager.user_loader
def load_user(uid):
    return db.session.get(User, int(uid))


@login_manager.unauthorized_handler
def _unauthorized():
    # API calls get 401 JSON; page navigation gets redirected to login.
    if request.path.startswith("/api/") or request.path.startswith("/media/"):
        return jsonify({"error": "auth required"}), 401
    return redirect(url_for("login_page"))


def _ensure_admin():
    """Promote the configured admin email to admin with unlimited credits."""
    if not config.ADMIN_EMAIL:
        return
    u = User.query.filter_by(email=config.ADMIN_EMAIL).first()
    if u and (not u.is_admin or u.credits < 1_000_000):
        u.is_admin = True
        u.credits = 1_000_000
        db.session.commit()


def _cleanup_orphans():
    """In-memory jobs die on restart — mark any leftover 'running' rows errored."""
    orphans = Video.query.filter_by(status="running").all()
    for v in orphans:
        v.status = "error"
    if orphans:
        db.session.commit()


with app.app_context():
    db.create_all()
    _ensure_admin()
    _cleanup_orphans()


# ── helpers ──────────────────────────────────────────────────────────────────

def _apply_quality(preset):
    os.environ["QUALITY_PRESET"] = preset
    importlib.reload(config)
    import video_renderer
    importlib.reload(video_renderer)


def _new_job(kind, user_id, stamp):
    job = {"id": uuid.uuid4().hex[:8], "kind": kind, "status": "running",
           "log": [], "video": stamp, "started": datetime.now().strftime("%H:%M:%S"),
           "progress": 0, "step": "Starting...", "user_id": user_id, "stamp": stamp,
           "title": None, "has_video": False, "size_mb": 0, "youtube_url": None,
           "seed_type": None, "scenes": 0, "deleted": False}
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
    _sync_video_from_job(job)


def _sync_video_from_job(job):
    """Persist job state into the user's Video row (runs in any thread)."""
    try:
        with app.app_context():
            v = Video.query.filter_by(stamp=job["stamp"],
                                      user_id=job["user_id"]).first()
            if not v:
                return
            v.status = job["status"]
            if job.get("title"):
                v.title = job["title"]
            if job.get("seed_type"):
                v.seed_type = job["seed_type"]
            if job.get("scenes"):
                v.scenes = job["scenes"]
            v.has_video = job.get("has_video", False)
            v.size_mb = job.get("size_mb", 0)
            v.youtube_url = job.get("youtube_url")
            v.deleted = job.get("deleted", False)
            db.session.commit()
    except Exception:
        pass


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
        out.append({"path": p, "duration": voiceover.get_duration(p), "words": words})
    return out


def _owned_video_or_404(stamp):
    v = Video.query.filter_by(stamp=stamp, user_id=current_user.id).first()
    if not v:
        abort(404)
    return v


# ── background jobs ──────────────────────────────────────────────────────────

def _ensure_title_tags(title, tags):
    """Append hashtags to a title if not already present (within 100 chars)."""
    out = title.rstrip()
    for tag in tags:
        if tag.lower() not in out.lower():
            candidate = f"{out} {tag}"
            if len(candidate) <= 100:
                out = candidate
    return out


def _job_generate(job, quality, topic, mode="auto", auto_upload=None,
                  privacy=None, title_tags=None):
    try:
        _apply_quality(quality)
        import data_fetcher, script_generator, voiceover, video_renderer

        workdir = config.OUTPUT_DIR / job["stamp"]
        workdir.mkdir(parents=True, exist_ok=True)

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
        if title_tags:
            script["title"] = _ensure_title_tags(script["title"], title_tags)
        (workdir / "script.json").write_text(json.dumps(script, indent=2))
        job["title"] = script["title"]
        job["seed_type"] = script["seed_type"]
        job["scenes"] = len(script["scenes"])
        _sync_video_from_job(job)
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
        mp4 = workdir / "short.mp4"
        if mp4.exists():
            job["has_video"] = True
            job["size_mb"] = round(mp4.stat().st_size / 1e6, 1)

        do_upload = config.AUTO_UPLOAD if auto_upload is None else auto_upload
        if do_upload:
            _progress(job, 96, "Uploading to YouTube...")
            _log(job, "5/5 Auto-uploading to YouTube...")
            try:
                import youtube_uploader
                vid = youtube_uploader.upload_to_youtube(workdir / "short.mp4", script,
                                                         privacy=privacy)
            except Exception as up_err:
                _log(job, f"    upload failed: {up_err}")
                _finish(job, True, f"Video ready, but upload failed: {up_err}")
            else:
                if vid:
                    job["youtube_url"] = f"https://youtube.com/shorts/{vid}"
                    _log(job, f"    {job['youtube_url']}")
                    if config.AUTO_DELETE:
                        _progress(job, 99, "Cleaning up server storage...")
                        try:
                            import shutil
                            shutil.rmtree(workdir)
                            job["has_video"] = False
                            job["deleted"] = True
                            _log(job, "    deleted from server (uploaded OK)")
                            _finish(job, True, f"Uploaded & cleaned up: {job['youtube_url']}")
                        except Exception as del_err:
                            _log(job, f"    cleanup failed: {del_err}")
                            _finish(job, True, f"Uploaded: {job['youtube_url']}")
                    else:
                        _finish(job, True, f"Done — uploaded: {job['youtube_url']}")
                else:
                    _finish(job, True, "Video ready — upload skipped (YouTube auth missing).")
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
        job["title"] = script.get("title")
        scene_audio = _scene_audio_from_dir(workdir, script)
        _progress(job, 15, f"Re-rendering at {quality}...")
        _log(job, f"Re-rendering at {quality} (reusing footage)...")
        video_renderer.render_video(
            script, scene_audio, workdir, workdir / "short.mp4",
            progress_cb=lambda f, step: _progress(job, 15 + int(f * 82), step),
        )
        mp4 = workdir / "short.mp4"
        if mp4.exists():
            job["has_video"] = True
            job["size_mb"] = round(mp4.stat().st_size / 1e6, 1)
        _progress(job, 98, "Finalizing...")
        _finish(job, True, "Re-render complete.")
    except Exception as e:
        _finish(job, False, f"Error: {e}")


def _job_upload(job, stamp):
    try:
        import youtube_uploader
        workdir = config.OUTPUT_DIR / stamp
        script = json.loads((workdir / "script.json").read_text())
        job["title"] = script.get("title")
        _progress(job, 40, "Uploading to YouTube...")
        _log(job, "Uploading to YouTube...")
        vid = youtube_uploader.upload_to_youtube(workdir / "short.mp4", script)
        if vid:
            job["youtube_url"] = f"https://youtube.com/shorts/{vid}"
        _progress(job, 98, "Finalizing upload...")
        _finish(job, True, f"Uploaded: {job.get('youtube_url') or 'check YouTube Studio'}")
    except Exception as e:
        _finish(job, False, f"Error: {e}")


def _spawn(target, user_id, stamp, *args):
    job = _new_job(target.__name__.replace("_job_", ""), user_id, stamp)
    threading.Thread(target=target, args=(job, *args), daemon=True).start()
    return job


# ── Auto-pilot scheduler ─────────────────────────────────────────────────────

_SCHED = {"last_run": None, "next_run": None, "runs": 0, "thread": False}


def _scheduled_generate():
    """Generate one trending Short and auto-post it PUBLIC as the admin user."""
    with app.app_context():
        admin = (User.query.filter_by(email=config.ADMIN_EMAIL).first()
                 or User.query.order_by(User.id.asc()).first())
        if not admin:
            print("[scheduler] no user to attribute videos to; skipping")
            return None
        stamp = (f"{datetime.now().strftime('%Y%m%d_%H%M%S')}"
                 f"_u{admin.id}_sch{uuid.uuid4().hex[:3]}")
        v = Video(user_id=admin.id, stamp=stamp, status="running", seed_type="scheduled")
        db.session.add(v)
        db.session.commit()
        _SCHED["last_run"] = datetime.utcnow().isoformat()
        _SCHED["runs"] += 1
        # mode=trending, auto_upload=True, privacy=public, title #Shorts #FIFA
        job = _spawn(_job_generate, admin.id, stamp, "1080p", None, "trending",
                     True, config.SCHEDULE_PRIVACY, config.SCHEDULE_TITLE_TAGS)
        print(f"[scheduler] started run #{_SCHED['runs']} job {job['id']} ({stamp})",
              flush=True)
        return job["id"]


def _scheduler_loop():
    interval = max(0.05, config.SCHEDULE_INTERVAL_HOURS) * 3600
    while True:
        _SCHED["next_run"] = datetime.utcfromtimestamp(time.time() + interval).isoformat()
        time.sleep(interval)
        try:
            _scheduled_generate()
        except Exception as e:
            print(f"[scheduler] error: {e}")


def _start_scheduler():
    if _SCHED["thread"] or not config.SCHEDULER_ENABLED:
        return
    _SCHED["thread"] = True
    threading.Thread(target=_scheduler_loop, daemon=True).start()
    print(f"[scheduler] enabled — every {config.SCHEDULE_INTERVAL_HOURS}h, "
          f"privacy={config.SCHEDULE_PRIVACY}, tags={config.SCHEDULE_TITLE_TAGS}",
          flush=True)


# ── Auth ─────────────────────────────────────────────────────────────────────

@app.get("/login")
def login_page():
    if current_user.is_authenticated:
        return redirect(url_for("studio"))
    return render_template("login.html")


@app.get("/register")
def register_page():
    if current_user.is_authenticated:
        return redirect(url_for("studio"))
    return render_template("register.html")


@app.post("/api/auth/register")
def api_register():
    data = request.get_json(force=True)
    email = (data.get("email") or "").strip().lower()
    password = data.get("password") or ""
    name = (data.get("name") or "").strip()
    if not email or "@" not in email:
        return jsonify({"error": "Enter a valid email."}), 400
    if len(password) < 6:
        return jsonify({"error": "Password must be at least 6 characters."}), 400
    if User.query.filter_by(email=email).first():
        return jsonify({"error": "An account with this email already exists."}), 409
    user = User(email=email, name=name or email.split("@")[0])
    user.set_password(password)
    # The designated admin email gets admin rights + unlimited credits.
    if config.ADMIN_EMAIL and email == config.ADMIN_EMAIL:
        user.is_admin = True
        user.credits = 1_000_000
    db.session.add(user)
    db.session.commit()
    login_user(user, remember=True)
    return jsonify({"ok": True, "user": user.to_dict()})


@app.post("/api/auth/login")
def api_login():
    data = request.get_json(force=True)
    email = (data.get("email") or "").strip().lower()
    password = data.get("password") or ""
    user = User.query.filter_by(email=email).first()
    if not user or not user.check_password(password):
        return jsonify({"error": "Wrong email or password."}), 401
    login_user(user, remember=True)
    return jsonify({"ok": True, "user": user.to_dict()})


@app.post("/api/auth/logout")
@login_required
def api_logout():
    logout_user()
    return jsonify({"ok": True})


@app.get("/api/me")
@login_required
def api_me():
    return jsonify(current_user.to_dict())


# ── Pages ────────────────────────────────────────────────────────────────────

@app.get("/")
@login_required
def studio():
    return render_template("index.html")


# ── API (all user-scoped) ────────────────────────────────────────────────────

@app.get("/api/videos")
@login_required
def list_videos():
    vids = (Video.query.filter_by(user_id=current_user.id)
            .order_by(Video.created_at.desc()).limit(100).all())
    return jsonify([v.to_dict() for v in vids])


@app.get("/api/status")
@login_required
def status():
    return jsonify({
        "live_data": bool(config.FOOTBALL_DATA_API_KEY),
        "competitions": config.COMPETITIONS,
        "captions": config.CAPTIONS,
        "music": config.MUSIC,
        "auto_upload": config.AUTO_UPLOAD,
        "auto_delete": config.AUTO_DELETE,
        "yt_ready": config.YOUTUBE_TOKEN_FILE.exists(),
        "user": current_user.to_dict(),
        "scheduler": {
            "enabled": config.SCHEDULER_ENABLED,
            "interval_hours": config.SCHEDULE_INTERVAL_HOURS,
            "privacy": config.SCHEDULE_PRIVACY,
            "next_run": _SCHED["next_run"],
            "runs": _SCHED["runs"],
        },
    })


@app.get("/api/script/<stamp>")
@login_required
def get_script(stamp):
    _owned_video_or_404(stamp)
    workdir = config.OUTPUT_DIR / stamp
    script = json.loads((workdir / "script.json").read_text())
    for i, scene in enumerate(script["scenes"]):
        scene["has_audio"] = (workdir / f"scene_{i}.mp3").exists()
        scene["has_clip"] = (workdir / f"raw_clip_{i}.mp4").exists()
    return jsonify(script)


@app.post("/api/script/<stamp>")
@login_required
def save_script(stamp):
    import voiceover
    _owned_video_or_404(stamp)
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

    for i in range(len(script["scenes"]), len(old["scenes"])):
        for f in (workdir / f"scene_{i}.mp3", workdir / f"raw_clip_{i}.mp4",
                  workdir / f"scene_{i}.mp4", workdir / f"overlay_{i}.png",
                  workdir / f"scene_{i}.raw.mp3", workdir / f"scene_{i}.words.json"):
            f.unlink(missing_ok=True)

    (workdir / "script.json").write_text(json.dumps(script, indent=2))
    v = _owned_video_or_404(stamp)
    v.title = script["title"]
    v.scenes = len(script["scenes"])
    db.session.commit()
    return jsonify({"ok": True, "voiceover_regenerated": regen})


@app.post("/api/scene/<stamp>/<int:i>/refetch")
@login_required
def refetch_clip(stamp, i):
    _owned_video_or_404(stamp)
    (config.OUTPUT_DIR / stamp / f"raw_clip_{i}.mp4").unlink(missing_ok=True)
    return jsonify({"ok": True})


@app.post("/api/generate")
@login_required
def generate():
    data = request.get_json(force=True)
    count = max(1, min(int(data.get("count", 1)), 5))
    if current_user.credits is not None and not current_user.is_admin:
        if current_user.credits < count:
            return jsonify({"error": f"Not enough credits ({current_user.credits} "
                                     f"left). Upgrade your plan to make more."}), 402

    quality = data.get("quality", "1080p")
    topic = (data.get("topic") or "").strip() or None
    mode = data.get("mode", "auto")
    auto_upload = data.get("auto_upload", None)

    job_ids = []
    for _ in range(count):
        stamp = f"{datetime.now().strftime('%Y%m%d_%H%M%S')}_u{current_user.id}_{uuid.uuid4().hex[:4]}"
        v = Video(user_id=current_user.id, stamp=stamp, status="running")
        db.session.add(v)
        if not current_user.is_admin and current_user.credits is not None:
            current_user.credits = max(0, current_user.credits - 1)
        db.session.commit()
        job = _spawn(_job_generate, current_user.id, stamp, quality, topic, mode, auto_upload)
        job_ids.append(job["id"])
    return jsonify({"jobs": job_ids, "credits": current_user.credits})


@app.get("/api/trending")
@login_required
def trending():
    import trends_fetcher
    try:
        return jsonify(trends_fetcher.fetch_trending_topics())
    except Exception as e:
        return jsonify({"error": str(e)}), 500


@app.get("/api/trend-countries")
@login_required
def trend_countries():
    import trends_fetcher
    return jsonify([{"code": c, "name": n} for c, n in trends_fetcher.TREND_COUNTRIES])


@app.get("/api/google-trends")
@login_required
def google_trends():
    import trends_fetcher
    geo = request.args.get("geo", "US")
    try:
        return jsonify(trends_fetcher.fetch_google_trends(geo))
    except Exception as e:
        return jsonify({"error": str(e)}), 500


@app.post("/api/rerender/<stamp>")
@login_required
def rerender(stamp):
    _owned_video_or_404(stamp)
    quality = request.get_json(force=True).get("quality", "1080p")
    job = _spawn(_job_rerender, current_user.id, stamp, stamp, quality)
    return jsonify({"job": job["id"]})


@app.post("/api/upload/<stamp>")
@login_required
def upload(stamp):
    _owned_video_or_404(stamp)
    job = _spawn(_job_upload, current_user.id, stamp, stamp)
    return jsonify({"job": job["id"]})


@app.delete("/api/video/<stamp>")
@login_required
def delete_video(stamp):
    import shutil
    v = _owned_video_or_404(stamp)
    target = (config.OUTPUT_DIR / stamp).resolve()
    if target.is_dir() and target.parent == config.OUTPUT_DIR.resolve():
        shutil.rmtree(target, ignore_errors=True)
    db.session.delete(v)
    db.session.commit()
    return jsonify({"ok": True})


@app.post("/api/scheduler/run-now")
@login_required
def scheduler_run_now():
    if not current_user.is_admin:
        return jsonify({"error": "admin only"}), 403
    job_id = _scheduled_generate()
    return jsonify({"ok": True, "job": job_id})


@app.get("/api/scheduler")
@login_required
def scheduler_status():
    return jsonify({
        "enabled": config.SCHEDULER_ENABLED,
        "interval_hours": config.SCHEDULE_INTERVAL_HOURS,
        "privacy": config.SCHEDULE_PRIVACY,
        "title_tags": config.SCHEDULE_TITLE_TAGS,
        "last_run": _SCHED["last_run"],
        "next_run": _SCHED["next_run"],
        "runs": _SCHED["runs"],
    })


@app.get("/api/jobs")
@login_required
def jobs():
    with JOBS_LOCK:
        items = [j for j in JOBS.values() if j.get("user_id") == current_user.id]
    items.sort(key=lambda j: j["started"], reverse=True)
    return jsonify(items[:20])


@app.get("/media/<stamp>/<path:fname>")
@login_required
def media(stamp, fname):
    _owned_video_or_404(stamp)
    return send_from_directory(config.OUTPUT_DIR / stamp, fname)


# Start the auto-pilot scheduler on import (works under gunicorn too).
_start_scheduler()


if __name__ == "__main__":
    print("Shorts Studio (dev) -> http://0.0.0.0:5000")
    app.run(host="0.0.0.0", port=5000, debug=False, threaded=True)
