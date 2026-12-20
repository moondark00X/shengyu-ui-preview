from datetime import datetime, timezone

from sqlalchemy import (
    BigInteger, Boolean, CheckConstraint, DateTime, Float, ForeignKey, Index,
    Integer, JSON, String, Text,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


def utcnow() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


def utc_text(value: datetime) -> str:
    return value.replace(tzinfo=timezone.utc).isoformat(timespec="seconds")


class Base(DeclarativeBase):
    pass


MYSQL_OPTIONS = {"mysql_engine": "InnoDB", "mysql_charset": "utf8mb4"}


class CollectionRun(Base):
    __tablename__ = "collection_runs"
    __table_args__ = MYSQL_OPTIONS

    id: Mapped[int] = mapped_column(primary_key=True)
    source: Mapped[str] = mapped_column(String(500))
    kind: Mapped[str] = mapped_column(String(24))
    status: Mapped[str] = mapped_column(String(24))
    report: Mapped[dict] = mapped_column(JSON)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class Playlist(Base):
    __tablename__ = "playlists"
    __table_args__ = (
        Index("ix_playlists_kind_plays", "dataset_kind", "play_count"),
        MYSQL_OPTIONS,
    )

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    name: Mapped[str] = mapped_column(String(250))
    category: Mapped[str | None] = mapped_column(String(50))
    tags: Mapped[list] = mapped_column(JSON)
    tag_index: Mapped[str] = mapped_column(Text)
    search_text: Mapped[str] = mapped_column(Text)
    description: Mapped[str] = mapped_column(Text, default="")
    creator: Mapped[str | None] = mapped_column(String(120))
    cover_url: Mapped[str | None] = mapped_column(String(1000))
    cover_asset: Mapped[str | None] = mapped_column(String(150))
    source_url: Mapped[str | None] = mapped_column(String(500))
    dataset_kind: Mapped[str] = mapped_column(String(16))
    track_count: Mapped[int | None] = mapped_column(Integer)
    play_count: Mapped[int | None] = mapped_column(BigInteger)
    subscribed_count: Mapped[int | None] = mapped_column(BigInteger)
    share_count: Mapped[int | None] = mapped_column(BigInteger)
    comment_count: Mapped[int | None] = mapped_column(BigInteger)
    published_at: Mapped[datetime | None] = mapped_column(DateTime)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    collection_id: Mapped[int | None] = mapped_column(ForeignKey("collection_runs.id"))


class Song(Base):
    __tablename__ = "songs"
    __table_args__ = MYSQL_OPTIONS

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    name: Mapped[str | None] = mapped_column(String(250))
    artist: Mapped[str | None] = mapped_column(String(250))


class PlaylistSong(Base):
    __tablename__ = "playlist_song_map"
    __table_args__ = (
        Index("ix_playlist_song_position", "playlist_id", "position"),
        MYSQL_OPTIONS,
    )

    playlist_id: Mapped[str] = mapped_column(
        ForeignKey("playlists.id", ondelete="CASCADE"), primary_key=True,
    )
    song_id: Mapped[str] = mapped_column(ForeignKey("songs.id"), primary_key=True)
    position: Mapped[int] = mapped_column(Integer)


class CommentUser(Base):
    __tablename__ = "comment_users"
    __table_args__ = MYSQL_OPTIONS

    source_key: Mapped[str] = mapped_column(String(64), primary_key=True)
    first_seen: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    last_seen: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class SongComment(Base):
    __tablename__ = "song_comments"
    __table_args__ = (
        Index("ix_comments_song_date", "song_id", "published_at"),
        MYSQL_OPTIONS,
    )

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    song_id: Mapped[str] = mapped_column(ForeignKey("songs.id"))
    author_key: Mapped[str | None] = mapped_column(ForeignKey("comment_users.source_key"))
    body: Mapped[str] = mapped_column(Text)
    liked_count: Mapped[int | None] = mapped_column(BigInteger)
    published_at: Mapped[datetime | None] = mapped_column(DateTime)
    collection_id: Mapped[int] = mapped_column(ForeignKey("collection_runs.id"))


class User(Base):
    __tablename__ = "users"
    __table_args__ = MYSQL_OPTIONS

    id: Mapped[int] = mapped_column(primary_key=True)
    username_key: Mapped[str] = mapped_column(String(80), unique=True)
    display_name: Mapped[str] = mapped_column(String(50))
    password_hash: Mapped[str] = mapped_column(String(255))
    is_demo: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class LoginThrottle(Base):
    __tablename__ = "login_throttle"
    __table_args__ = (Index("ix_login_throttle_window", "window"), MYSQL_OPTIONS)

    key: Mapped[str] = mapped_column(String(64), primary_key=True)
    window: Mapped[int] = mapped_column(BigInteger)
    attempts: Mapped[int] = mapped_column(Integer)


class UserProfile(Base):
    __tablename__ = "user_profiles"
    __table_args__ = MYSQL_OPTIONS

    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), primary_key=True)
    tags: Mapped[list] = mapped_column(JSON)
    scene: Mapped[str | None] = mapped_column(String(32))
    mood: Mapped[str | None] = mapped_column(String(32))
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class UserRating(Base):
    __tablename__ = "user_ratings"
    __table_args__ = (
        CheckConstraint("stars BETWEEN 1 AND 5", name="ck_ratings_stars"),
        Index("ix_ratings_playlist", "playlist_id"),
        MYSQL_OPTIONS,
    )

    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), primary_key=True)
    playlist_id: Mapped[str] = mapped_column(ForeignKey("playlists.id", ondelete="CASCADE"), primary_key=True)
    stars: Mapped[int] = mapped_column(Integer)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class RatingEvent(Base):
    __tablename__ = "rating_events"
    __table_args__ = (
        Index("ix_rating_events_user_date", "user_id", "created_at"),
        MYSQL_OPTIONS,
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    playlist_id: Mapped[str] = mapped_column(ForeignKey("playlists.id", ondelete="CASCADE"))
    previous_stars: Mapped[int | None] = mapped_column(Integer)
    stars: Mapped[int] = mapped_column(Integer)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class SearchHistory(Base):
    __tablename__ = "search_history"
    __table_args__ = (
        Index("ix_search_history_user_date", "user_id", "created_at"),
        MYSQL_OPTIONS,
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    keyword: Mapped[str] = mapped_column(String(120))
    result_count: Mapped[int] = mapped_column(Integer)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class RecommendationLog(Base):
    __tablename__ = "recommendation_log"
    __table_args__ = (
        Index("ix_recommendation_user_date", "user_id", "created_at"),
        MYSQL_OPTIONS,
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    playlist_id: Mapped[str] = mapped_column(ForeignKey("playlists.id", ondelete="CASCADE"))
    batch_id: Mapped[str] = mapped_column(String(32), index=True)
    rank: Mapped[int] = mapped_column(Integer)
    method: Mapped[str] = mapped_column(String(24))
    score: Mapped[float] = mapped_column(Float)
    components: Mapped[dict] = mapped_column(JSON)
    reason: Mapped[str] = mapped_column(String(350))
    algorithm_version: Mapped[str] = mapped_column(String(24))
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
