"""Database models for the Shorts Studio SaaS (PostgreSQL via SQLAlchemy)."""
from datetime import datetime

from flask_login import UserMixin
from flask_sqlalchemy import SQLAlchemy
from werkzeug.security import check_password_hash, generate_password_hash

db = SQLAlchemy()


class User(UserMixin, db.Model):
    __tablename__ = "users"

    id = db.Column(db.Integer, primary_key=True)
    email = db.Column(db.String(255), unique=True, nullable=False, index=True)
    name = db.Column(db.String(120))
    password_hash = db.Column(db.String(255), nullable=False)
    plan = db.Column(db.String(32), default="free", nullable=False)
    credits = db.Column(db.Integer, default=10, nullable=False)  # free-tier videos
    is_admin = db.Column(db.Boolean, default=False, nullable=False)
    created_at = db.Column(db.DateTime, default=datetime.utcnow, nullable=False)

    videos = db.relationship("Video", backref="user", lazy="dynamic",
                             cascade="all, delete-orphan")

    def set_password(self, password):
        self.password_hash = generate_password_hash(password)

    def check_password(self, password):
        return check_password_hash(self.password_hash, password)

    def to_dict(self):
        return {
            "id": self.id, "email": self.email, "name": self.name or self.email,
            "plan": self.plan, "credits": self.credits, "is_admin": self.is_admin,
        }


class Video(db.Model):
    __tablename__ = "videos"

    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=False, index=True)
    stamp = db.Column(db.String(40), nullable=False, index=True)   # output dir name
    title = db.Column(db.String(255))
    seed_type = db.Column(db.String(40))
    scenes = db.Column(db.Integer, default=0)
    status = db.Column(db.String(20), default="running")   # running|done|error
    has_video = db.Column(db.Boolean, default=False)
    size_mb = db.Column(db.Float, default=0.0)
    youtube_url = db.Column(db.String(255))
    deleted = db.Column(db.Boolean, default=False)          # uploaded & cleaned up
    created_at = db.Column(db.DateTime, default=datetime.utcnow, nullable=False, index=True)

    def to_dict(self):
        return {
            "id": self.id, "stamp": self.stamp,
            "title": self.title or self.stamp,
            "seed_type": self.seed_type, "scenes": self.scenes,
            "status": self.status, "has_video": self.has_video,
            "size_mb": self.size_mb, "youtube_url": self.youtube_url,
            "deleted": self.deleted,
            "created_at": self.created_at.isoformat() if self.created_at else None,
        }
