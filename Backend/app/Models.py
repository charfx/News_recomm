from datetime import datetime
from sqlalchemy import Column, String, Text, Float, ForeignKey, DateTime, func, Index
from sqlalchemy.orm import Mapped, mapped_column
from .DB import Base
from pgvector.sqlalchemy import Vector   # en haut du fichier
from sqlalchemy import Column, String, Text, Integer, Float, DateTime, ForeignKey, Index, func
from pgvector.sqlalchemy import Vector
from datetime import datetime
from typing import Optional
from sqlalchemy import String, Text, Integer, Float, DateTime, ForeignKey, Index, func
from sqlalchemy.orm import Mapped, mapped_column
from pgvector.sqlalchemy import Vector


class User(Base):
    __tablename__ = "users"
    id: Mapped[int] = mapped_column(primary_key=True)
    email: Mapped[str] = mapped_column(String(255), unique=True)
    password_hash: Mapped[str] = mapped_column(String(255))
    role: Mapped[str] = mapped_column(String(10), default="user")   # user | admin
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

class News(Base):
    __tablename__ = "news"
    id: Mapped[str] = mapped_column(String(20), primary_key=True)   # N55528
    category: Mapped[str] = mapped_column(String(50))
    subcategory: Mapped[str] = mapped_column(String(80))
    title: Mapped[str] = mapped_column(Text)
    abstract: Mapped[str] = mapped_column(Text, default="")
    url: Mapped[str] = mapped_column(Text)
    published_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    embedding = Column(Vector(384), nullable=True)   # dans la classe News

class UserSession(Base):
    __tablename__ = "user_sessions"
    id: Mapped[str] = mapped_column(String(64), primary_key=True)    # uuid
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"))
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    ended_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

class Event(Base):
    __tablename__ = "events"
    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    session_id: Mapped[str] = mapped_column(ForeignKey("user_sessions.id"))
    news_id: Mapped[str] = mapped_column(ForeignKey("news.id"), index=True)
    event_type: Mapped[str] = mapped_column(String(20))    # click, like, share...
    weight: Mapped[float] = mapped_column(Float)
    ts: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

class UserItemScore(Base):
    __tablename__ = "user_item_scores"
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), primary_key=True)
    news_id: Mapped[str] = mapped_column(ForeignKey("news.id"), primary_key=True)
    score: Mapped[float] = mapped_column(Float, default=0)
    last_ts: Mapped[datetime] = mapped_column(DateTime(timezone=True))
class AppSetting(Base):
    __tablename__ = "app_settings"
    key: Mapped[str] = mapped_column(String(50), primary_key=True)
    value: Mapped[str] = mapped_column(Text)    




class Video(Base):
    __tablename__ = "videos"

    id:            Mapped[str] = mapped_column(String(20), primary_key=True)   # ID YouTube
    title:         Mapped[str] = mapped_column(Text)
    description:   Mapped[Optional[str]] = mapped_column(Text)
    tags:          Mapped[Optional[str]] = mapped_column(Text)
    category:      Mapped[Optional[str]] = mapped_column(String(50), index=True)
    duration_s:    Mapped[int] = mapped_column(Integer)
    thumbnail_url: Mapped[Optional[str]] = mapped_column(Text)
    embed_url:     Mapped[str] = mapped_column(Text)
    published_at:  Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), index=True)
    embedding = mapped_column(Vector(384), nullable=True)


class VideoEvent(Base):
    __tablename__ = "video_events"

    id:            Mapped[int] = mapped_column(primary_key=True)
    user_id:       Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    session_id:    Mapped[Optional[str]] = mapped_column(String(64))
    video_id:      Mapped[str] = mapped_column(ForeignKey("videos.id"), index=True)
    event_type:    Mapped[str] = mapped_column(String(30))
    position_s:    Mapped[Optional[float]] = mapped_column(Float)
    from_s:        Mapped[Optional[float]] = mapped_column(Float)
    to_s:          Mapped[Optional[float]] = mapped_column(Float)
    watch_seconds: Mapped[Optional[float]] = mapped_column(Float)
    ts:            Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), index=True)

    __table_args__ = (Index("ix_video_events_user_video", "user_id", "video_id"),)