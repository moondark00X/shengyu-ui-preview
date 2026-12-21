from collections import defaultdict
from dataclasses import dataclass
from math import ceil
import re
from random import choice
from uuid import uuid4

from flask import current_app, url_for
from sqlalchemy import and_, case, func, or_, select

from .exclusions import is_test_rating
from .models import (
    Playlist, PlaylistSong, RatingEvent, RecommendationLog, SearchHistory, Song, SongComment,
    User, UserProfile, UserRating, utc_text, utcnow,
)
from .preferences import canonical, questionnaire_tokens
from .recommend import CatalogItem, RecommendationEngine, VERSION


PAGE_SIZE = 12
SORTS = {"popular": "按热度", "recent": "最新创建", "size": "按曲目数"}


def dataset_kind():
    return "synthetic" if current_app.config["MODE"] == "demo" else "real"


def catalog_statement():
    return select(Playlist).where(Playlist.dataset_kind == dataset_kind())


def playlist_by_id(db, item_id):
    return db.scalar(catalog_statement().where(Playlist.id == item_id))


def catalog_items(db):
    return [CatalogItem.from_playlist(row) for row in db.scalars(catalog_statement().order_by(Playlist.id))]


def cover_src(item):
    if item.cover_asset:
        return url_for("static", filename=item.cover_asset)
    return item.cover_url


def playlist_json(item):
    return {
        "id": item.id, "name": item.name, "tags": item.tags, "category": item.category,
        "creator": item.creator, "cover_url": cover_src(item), "play_count": item.play_count,
        "track_count": item.track_count, "subscribed_count": item.subscribed_count,
        "url": url_for("web.playlist", item_id=item.id),
    }


@dataclass
class CatalogPage:
    items: list
    q: str
    tag: str
    sort: str
    page: int
    pages: int
    total: int
    songs: list
    song_page: int
    song_pages: int
    song_total: int


def search_catalog(db, q="", tag="", sort="popular", page=1, song_page=1):
    q, tag = q.strip()[:120], tag.strip()[:32]
    sort = sort if sort in SORTS else "popular"
    stmt = catalog_statement()
    words = canonical(q).split()
    if tag:
        stmt = stmt.where(Playlist.tag_index.contains(f"|{canonical(tag)}|", autoescape=True))
    songs, song_total, song_pages = [], 0, 1
    if words:
        # 所有关键词必须来自同一首歌或同一份歌单的元数据。
        track_match = and_(*(
            or_(func.lower(Song.name).contains(word, autoescape=True),
                func.lower(Song.artist).contains(word, autoescape=True))
            for word in words
        ))
        playlist_match = and_(*(Playlist.search_text.contains(word, autoescape=True) for word in words))
        matching_playlists = select(PlaylistSong.playlist_id).join(Song, Song.id == PlaylistSong.song_id).where(track_match)
        stmt = stmt.where(or_(playlist_match, Playlist.id.in_(matching_playlists)))

        track_stmt = (
            select(Song.id, Song.name, Song.artist, func.min(Playlist.id).label("playlist_id"))
            .select_from(Song).join(PlaylistSong, PlaylistSong.song_id == Song.id)
            .join(Playlist, Playlist.id == PlaylistSong.playlist_id)
            .where(Playlist.dataset_kind == dataset_kind(), track_match)
        )
        if tag:
            track_stmt = track_stmt.where(Playlist.tag_index.contains(f"|{canonical(tag)}|", autoescape=True))
        track_stmt = track_stmt.group_by(Song.id, Song.name, Song.artist)
        song_total = db.scalar(select(func.count()).select_from(track_stmt.subquery())) or 0
        song_pages = max(1, ceil(song_total / PAGE_SIZE))
        song_page = min(song_pages, max(1, song_page))
        exact_match = case((or_(func.lower(Song.name) == canonical(q), func.lower(Song.artist) == canonical(q)), 0), else_=1)
        songs = db.execute(track_stmt.order_by(exact_match, Song.name, Song.artist, Song.id)
                           .offset((song_page - 1) * PAGE_SIZE).limit(PAGE_SIZE)).all()
    else:
        song_page = 1
    total = db.scalar(select(func.count()).select_from(stmt.subquery())) or 0
    pages = max(1, ceil(total / PAGE_SIZE))
    page = min(pages, max(1, page))
    column = {"popular": Playlist.play_count, "recent": Playlist.published_at, "size": Playlist.track_count}[sort]
    rows = db.scalars(
        stmt.order_by(column.desc(), Playlist.id).offset((page - 1) * PAGE_SIZE).limit(PAGE_SIZE),
    ).all()
    return CatalogPage(rows, q, tag, sort, page, pages, total, songs, song_page, song_pages, song_total)


def featured_playlist(db, previous_id=None, rotate=True):
    candidates = db.scalars(catalog_statement().order_by(Playlist.id)).all()
    if not candidates:
        return None
    previous = next((item for item in candidates if item.id == previous_id), None)
    if previous is not None and not rotate:
        return previous
    # 优先使用已存储的本地封面，避免首页首次访问额外等待第三方图片。
    pool = [item for item in candidates if item.cover_asset] or candidates
    return choice([item for item in pool if item.id != previous_id] or pool)


def list_songs(db, playlist_id):
    rows = db.execute(
        select(Song.id, Song.name, Song.artist, PlaylistSong.position)
        .join(PlaylistSong, PlaylistSong.song_id == Song.id)
        .where(PlaylistSong.playlist_id == playlist_id)
        .order_by(PlaylistSong.position),
    ).all()
    return [(row, row.position) for row in rows]


MUSIC_WORDS = re.compile(r"旋律|前奏|副歌|配乐|歌词|曲子|耳机|循环|钢琴|吉他|音色|节奏|编曲|听|歌|唱|音乐")


def playlist_comments(db, playlist_id):
    """按歌曲归集公开评论。一次查询整份歌单，不读取评论者标识。"""
    rows = db.execute(
        select(SongComment.song_id, SongComment.body, SongComment.published_at, SongComment.liked_count)
        .join(PlaylistSong, PlaylistSong.song_id == SongComment.song_id)
        .where(PlaylistSong.playlist_id == playlist_id)
        .order_by(PlaylistSong.position, SongComment.liked_count.desc(),
                  SongComment.published_at.desc(), SongComment.id.desc())
    )
    groups = defaultdict(list)
    for row in rows:
        groups[row.song_id].append(row)
    # 首条即折叠时的预览。同等条件下沿用查询中的点赞数、日期和 ID 顺序。
    for entries in groups.values():
        entries.sort(key=lambda row: (not MUSIC_WORDS.search(row.body), not 6 <= len(row.body) <= 60))
    return groups


def comment_examples(db):
    """同一首歌可能收录于多份歌单，给每首歌选一个可访问的详情页。"""
    counts = select(SongComment.song_id, func.count().label("samples")).group_by(SongComment.song_id).subquery()
    return db.execute(
        select(Song.id, Song.name, func.min(PlaylistSong.playlist_id).label("playlist_id"))
        .join(counts, counts.c.song_id == Song.id)
        .join(PlaylistSong, PlaylistSong.song_id == Song.id)
        .join(Playlist, Playlist.id == PlaylistSong.playlist_id)
        .where(Playlist.dataset_kind == dataset_kind())
        .group_by(Song.id, Song.name, counts.c.samples)
        .order_by(counts.c.samples.desc(), Song.name, Song.id).limit(12)
    ).all()


def record_search(db, user_id, keyword, total):
    if keyword.strip():
        db.add(SearchHistory(user_id=user_id, keyword=keyword.strip()[:120], result_count=total))
        db.commit()


def save_rating(db, user_id, item_id, stars):
    if type(stars) is not int or not 1 <= stars <= 5:
        raise ValueError("请选择 1 到 5 星。")
    if db.get_bind().dialect.name == "sqlite":
        connection = db.connection()
        if not connection.connection.driver_connection.in_transaction:
            connection.exec_driver_sql("BEGIN IMMEDIATE")
    else:
        db.execute(select(User.id).where(User.id == user_id).with_for_update()).one()
    rating = db.scalar(
        select(UserRating).where(UserRating.user_id == user_id, UserRating.playlist_id == item_id).with_for_update()
    )
    previous = rating.stars if rating else None
    if previous != stars:
        when = utcnow()
        if rating is None:
            rating = UserRating(user_id=user_id, playlist_id=item_id, stars=stars, updated_at=when)
            db.add(rating)
        else:
            rating.stars, rating.updated_at = stars, when
        db.add(RatingEvent(user_id=user_id, playlist_id=item_id, previous_stars=previous, stars=stars, created_at=when))
    db.commit()
    return {"stars": rating.stars, "saved_at": utc_text(rating.updated_at), "changed": previous != stars}


def ratings_for_catalog(db, include_demo=False, *, viewer=None):
    rules = current_app.config.get('TEST_EXCLUSIONS') if viewer is not None else None
    stmt = (
        select(UserRating.user_id, UserRating.playlist_id, UserRating.stars, UserRating.updated_at, User.username_key)
        .join(Playlist, Playlist.id == UserRating.playlist_id)
        .join(User, User.id == UserRating.user_id)
        .where(Playlist.dataset_kind == dataset_kind())
        .order_by(UserRating.user_id, UserRating.playlist_id)
    )
    if not include_demo:
        stmt = stmt.where(User.is_demo.is_(False))
    ratings = defaultdict(dict)
    for user, playlist_id, stars, updated_at, username in db.execute(stmt):
        # 本人仍能看到自己的所有打分，其他人的推荐不使用已核对的测试记录。
        if user != viewer and is_test_rating(rules, username, playlist_id, stars, updated_at):
            continue
        ratings[user][playlist_id] = stars
    return dict(ratings)


def recommendation_page(db, user_id, method):
    playlists = list(db.scalars(catalog_statement().order_by(Playlist.id)))
    items = {row.id: row for row in playlists}
    ratings = ratings_for_catalog(db, include_demo=dataset_kind() == "synthetic", viewer=user_id) if user_id else {}
    engine = RecommendationEngine((CatalogItem.from_playlist(row) for row in playlists), ratings)
    profile = db.get(UserProfile, user_id) if user_id else None
    tokens = questionnaire_tokens(profile.tags, profile.scene, profile.mood) if profile else ()
    searches = list(db.scalars(
        select(SearchHistory.keyword).where(SearchHistory.user_id == user_id, SearchHistory.result_count > 0)
        .order_by(SearchHistory.created_at.desc(), SearchHistory.id.desc()).limit(20)
    )) if user_id else []
    ranked = engine.rank(user_id, method, tokens, searches)
    count = len(ratings.get(user_id, {}))
    result = [(items[entry.item_id], entry) for entry in ranked]
    return result, {"rated_count": count, "profile": bool(tokens), "version": VERSION}


def log_recommendations(db, user_id, ranked):
    if not user_id or not ranked:
        return None
    batch_id = uuid4().hex
    for rank, (_, entry) in enumerate(ranked, 1):
        db.add(RecommendationLog(
            user_id=user_id, playlist_id=entry.item_id, batch_id=batch_id,
            rank=rank, method=entry.method, score=entry.score,
            components={"scores": entry.components, "weights": entry.weights},
            reason=entry.reason, algorithm_version=VERSION,
        ))
    db.commit()
    return batch_id
