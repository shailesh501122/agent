"""One-off: run a single auto-pilot generation synchronously (foreground).

Used to fire 'Run auto-pilot now' from the server side. Generates a trending
Short, posts it PUBLIC with #Shorts #FIFA, attributed to the admin user.
"""
import uuid
from datetime import datetime

import app
import config
from models import db, User, Video

with app.app.app_context():
    admin = (User.query.filter_by(email=config.ADMIN_EMAIL).first()
             or User.query.order_by(User.id.asc()).first())
    if not admin:
        raise SystemExit("no user to attribute the video to")
    stamp = f"{datetime.now():%Y%m%d_%H%M%S}_u{admin.id}_now{uuid.uuid4().hex[:3]}"
    v = Video(user_id=admin.id, stamp=stamp, status="running", seed_type="scheduled")
    db.session.add(v)
    db.session.commit()
    uid = admin.id

print(f"START {stamp} (user {uid})", flush=True)
job = app._new_job("generate", uid, stamp)
app._job_generate(job, "1080p", None, "trending", True,
                  config.SCHEDULE_PRIVACY, config.SCHEDULE_TITLE_TAGS)
print(f"END status={job['status']} title={job.get('title')!r} "
      f"yt={job.get('youtube_url')}", flush=True)
