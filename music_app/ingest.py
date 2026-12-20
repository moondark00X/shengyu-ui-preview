import csv
from dataclasses import dataclass
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
import hashlib
import json
from pathlib import Path
import re
from urllib.parse import urlsplit

from sqlalchemy import delete, insert, select, update
from sqlalchemy.orm import Session

from .models import CollectionRun, CommentUser, Playlist, PlaylistSong, Song, SongComment, utcnow
from .preferences import canonical


COUNT_FIELDS = {
    "track_count": ("track_count", "tracks_num", "trackCount"),
    "play_count": ("play_count", "playCount"),
    "subscribed_count": ("subscribed_count", "subscribedCount"),
    "share_count": ("share_count", "shareCount"),
    "comment_count": ("comment_count", "commentCount"),
}
IDENTIFIER = re.compile(r"[a-z0-9][a-z0-9_-]{0,63}", re.ASCII)
COVER_ASSET = re.compile(r"covers/[a-z0-9][a-z0-9_-]{0,90}\.(?:webp|jpg|png)", re.ASCII)
KINDS = {"real", "synthetic"}


def field(data, *keys):
    for key in keys:
        if data.get(key) is not None:
            return data[key]
    return None


def text_value(value, max_length: int) -> str | None:
    if not isinstance(value, str):
        return None
    value = value.replace("\x00", "").strip()
    return value[:max_length] or None


def identifier(value) -> str | None:
    if type(value) not in (int, str):
        return None
    result = str(value).strip().lower()
    return result if IDENTIFIER.fullmatch(result) else None


def count_value(value, max_value: int = 2**63 - 1) -> int | None:
    if type(value) not in (int, float, str):
        return None
    text = str(value).strip().replace(",", "")
    if len(text) > 35:
        return None
    scale = {"万": 10000, "亿": 100000000}.get(text[-1:], 1)
    if scale != 1:
        text = text[:-1].strip()
    try:
        number = Decimal(text) * scale
        if number.is_finite() and 0 <= number <= max_value and number == number.to_integral_value():
            return int(number)
    except (InvalidOperation, OverflowError):
        pass
    return None


def date_value(value) -> datetime | None:
    try:
        if type(value) in (float, int) or (isinstance(value, str) and value.isdigit()):
            stamp = float(value)
            if abs(stamp) >= 10**11:
                stamp /= 1000
            date = datetime.fromtimestamp(stamp, timezone.utc)
        elif isinstance(value, str):
            date = datetime.fromisoformat(value)
        else:
            return None
        if not 1970 <= date.year <= 2100:
            return None
        return date.astimezone(timezone.utc).replace(tzinfo=None) if date.tzinfo else date
    except (ValueError, OverflowError, OSError):
        return None


def https_url(value, limit=500) -> str | None:
    if not isinstance(value, str) or len(value) > limit or any(ord(c) < 32 for c in value):
        return None
    try:
        url = urlsplit(value)
    except ValueError:
        return None
    if url.scheme == "https" and url.hostname and not url.username and not url.password:
        return value
    return None


def clean_tags(value) -> list[str]:
    if isinstance(value, str):
        value = re.split(r"[,，;；|、]", value)
    if not isinstance(value, list):
        return []
    tags = {}
    for raw in value[:40]:
        tag = text_value(raw, 32)
        if tag and "|" not in tag:
            tags.setdefault(canonical(tag), tag)
    return list(tags.values())[:20]


@dataclass
class CleanPlaylist:
    values: dict
    songs: list[dict] | None


def normalize_playlist(row, kind: str) -> CleanPlaylist:
    if not isinstance(row, dict):
        raise ValueError("歌单记录应为对象")
    playlist_id = identifier(field(row, "id", "playlist_id"))
    name = text_value(field(row, "name", "title"), 250)
    if not playlist_id or not name:
        raise ValueError("缺少有效歌单 ID 或名称")
    if (kind == "synthetic") != playlist_id.startswith("demo-"):
        raise ValueError("演示数据 ID 与数据类型不一致")

    tags = clean_tags(row.get("tags"))
    category = text_value(field(row, "category", "type"), 50)
    creator_value = row.get("creator")
    if isinstance(creator_value, dict):
        creator_value = creator_value.get("nickname")
    creator = text_value(creator_value, 120)
    category = category or (tags[0] if tags else None)
    cover_asset = text_value(row.get("cover_asset"), 150)
    if not cover_asset or not COVER_ASSET.fullmatch(cover_asset):
        cover_asset = None

    values = {
        "id": playlist_id,
        "name": name,
        "category": category,
        "tags": tags,
        "tag_index": "|" + "|".join(sorted({canonical(tag) for tag in (*tags, category) if tag})) + "|",
        "search_text": canonical(" ".join([name, category or "", creator or "", *tags])),
        "description": text_value(row.get("description"), 4000) or "",
        "creator": creator,
        "cover_url": https_url(field(row, "cover_url", "coverImgUrl"), 1000),
        "cover_asset": cover_asset,
        "source_url": https_url(row.get("source_url")),
        "dataset_kind": kind,
        "published_at": date_value(field(row, "published_at", "create_time", "createTime")),
    }
    for key, aliases in COUNT_FIELDS.items():
        values[key] = count_value(field(row, *aliases), 2**31 - 1 if key == "track_count" else 2**63 - 1)

    raw_songs = field(row, "songs", "trackIds", "tracks")
    songs = None
    if isinstance(raw_songs, list):
        unique = {}
        for song in raw_songs[:3000]:
            song = song if isinstance(song, dict) else {"id": song}
            song_id = identifier(song.get("id"))
            if song_id and ((kind == "synthetic") == song_id.startswith("demo-")):
                unique.setdefault(song_id, {
                    "id": song_id,
                    "name": text_value(song.get("name"), 250),
                    "artist": text_value(song.get("artist"), 250),
                })
        songs = list(unique.values())
        if values["track_count"] is None:
            values["track_count"] = len(songs)
    return CleanPlaylist(values, songs)


def merge_playlist(item, clean, row):
    """增量导入只覆盖提交的字段。空列表或显式 null 可清空可选字段。"""
    aliases = {
        **COUNT_FIELDS, "category": ("category", "type"),
        "cover_url": ("cover_url", "coverImgUrl"),
        "published_at": ("published_at", "create_time", "createTime"),
    }
    for key in ("tags", "creator", "description", "cover_asset", "source_url", *aliases):
        if key == "track_count" and clean.songs is not None:
            continue
        if not any(field_name in row for field_name in aliases.get(key, (key,))):
            clean.values[key] = getattr(item, key)
    values = clean.values
    if any(k in row for k in ("category", "type")) and "tags" not in row:
        values["category"] = text_value(field(row, "category", "type"), 50)
    terms = [*values["tags"], values["category"]]
    values["tag_index"] = "|" + "|".join(sorted({canonical(tag) for tag in terms if tag})) + "|"
    values["search_text"] = canonical(" ".join([values["name"], values["category"] or "", values["creator"] or "", *values["tags"]]))


def read_dataset(path: Path, csv_kind=None, csv_source=None) -> dict:
    if path.stat().st_size > 20 * 1024 * 1024:
        raise ValueError("导入文件超过 20 MiB，请分批导入")
    if path.suffix.lower() == ".csv":
        if not csv_kind or not csv_source:
            raise ValueError("CSV 导入需要显式指定数据类型和来源")
        with path.open(encoding="utf-8-sig", newline="") as file:
            return {
                "schema_version": 1, "dataset_kind": csv_kind, "source": csv_source,
                "playlists": list(csv.DictReader(file)),
            }
    with path.open(encoding="utf-8-sig") as file:
        return json.load(file)


def ingest_dataset(db: Session, dataset: dict, expected_kind: str, run_kind="import") -> dict:
    if not isinstance(dataset, dict) or dataset.get("schema_version") != 1:
        raise ValueError("需要 schema_version 为 1 的数据文件")
    kind = dataset.get("dataset_kind")
    if kind not in KINDS or kind != expected_kind:
        raise ValueError("数据文件类型与当前运行模式不匹配")
    source = text_value(dataset.get("source"), 500)
    playlists = dataset.get("playlists")
    comments = dataset.get("comments", [])
    if not source or not isinstance(playlists, list) or not isinstance(comments, list):
        raise ValueError("数据文件必须有来源、歌单列表和有效的评论列表")
    if len(playlists) > 10000 or len(comments) > 30000:
        raise ValueError("本批记录过多，请拆分文件")

    now = utcnow()
    run = CollectionRun(source=source, kind=run_kind, status="running", report={}, created_at=now)
    db.add(run)
    db.flush()
    report = {
        "batch_id": run.id, "source": source, "dataset_kind": kind,
        "seen": len(playlists), "added": 0, "updated": 0, "duplicates": 0, "invalid": 0,
        "comments": 0, "invalid_comments": 0, "missing": {key: 0 for key in (*COUNT_FIELDS, "cover", "tags")},
        "errors": [],
    }
    if isinstance(dataset.get("collection"), dict):
        report["collection"] = dataset["collection"]
    seen = set()
    for number, row in enumerate(playlists, 1):
        try:
            clean = normalize_playlist(row, kind)
        except ValueError as error:
            report["invalid"] += 1
            if len(report["errors"]) < 12:
                report["errors"].append({"row": number, "message": str(error)})
            continue
        item_id = clean.values["id"]
        if item_id in seen:
            report["duplicates"] += 1
            continue
        seen.add(item_id)
        item = db.get(Playlist, item_id)
        if item is not None:
            merge_playlist(item, clean, row)
        for key in COUNT_FIELDS:
            report["missing"][key] += clean.values[key] is None
        report["missing"]["cover"] += not (clean.values["cover_asset"] or clean.values["cover_url"])
        report["missing"]["tags"] += not clean.values["tags"]
        if item is None:
            item = Playlist(**clean.values)
            db.add(item)
            report["added"] += 1
        else:
            for key, value in clean.values.items():
                setattr(item, key, value)
            report["updated"] += 1
        item.collection_id = run.id
        item.updated_at = now
        if clean.songs is not None:
            db.flush()
            db.execute(delete(PlaylistSong).where(PlaylistSong.playlist_id == item_id))
            upsert_songs(db, clean.songs)
            db.flush()
            db.add_all(
                PlaylistSong(playlist_id=item_id, song_id=song["id"], position=position)
                for position, song in enumerate(clean.songs, 1)
            )

    added, invalid = ingest_comments(db, comments, kind, run.id, now)
    report["comments"] = added
    report["invalid_comments"] = invalid
    report["duplicate_comments"] = len(comments) - invalid - added

    run.status = "complete" if seen or added else "empty"
    report["status"] = run.status
    run.report = report
    db.commit()
    return report


def upsert_songs(db, rows):
    if not rows:
        return
    ids = [row["id"] for row in rows]
    songs = {song.id: song for song in db.scalars(select(Song).where(Song.id.in_(ids)))}
    for values in rows:
        song = songs.get(values["id"])
        if song is None:
            db.add(Song(**values))
        else:
            if values.get("name"):
                song.name = values["name"]
            if values.get("artist"):
                song.artist = values["artist"]


def anonymous_author(raw_id):
    raw_id = identifier(raw_id)
    return hashlib.sha256(("netease-comment:" + raw_id).encode()).hexdigest() if raw_id else None


def normalize_comment(row, kind):
    if not isinstance(row, dict):
        return None
    comment_id = identifier(field(row, "id", "commentId"))
    song_id = identifier(field(row, "song_id", "songId"))
    body = text_value(field(row, "body", "content"), 800)
    if not (comment_id and song_id and body) or ((kind == "synthetic") != song_id.startswith("demo-")):
        return None
    author_key = row.get("author_key")
    if not isinstance(author_key, str) or not re.fullmatch("[0-9a-f]{64}", author_key):
        author_key = anonymous_author(row.get("user_id"))
    return {
        "id": comment_id, "song_id": song_id, "author_key": author_key, "body": body,
        "liked_count": count_value(field(row, "liked_count", "likedCount")),
        "published_at": date_value(field(row, "published_at", "time")),
    }


def ingest_comments(db, rows, kind, run_id, now):
    """批量查重后先保存引用对象，再写评论，避免逐条网络往返。"""
    records, invalid = {}, 0
    for row in rows:
        values = normalize_comment(row, kind)
        if values is None:
            invalid += 1
            continue
        records[values["id"]] = {**values, "collection_id": run_id}
    if not records:
        return 0, invalid

    def existing(column, keys):
        keys = list(keys)
        result = set()
        for start in range(0, len(keys), 800):
            result.update(db.scalars(select(column).where(column.in_(keys[start:start + 800]))))
        return result

    song_ids = {row["song_id"] for row in records.values()}
    authors = {row["author_key"] for row in records.values() if row["author_key"]}
    missing = song_ids - existing(Song.id, song_ids)
    if missing:
        db.execute(insert(Song), [{"id": key} for key in missing])
    known = existing(CommentUser.source_key, authors)
    if authors - known:
        db.execute(insert(CommentUser), [
            {"source_key": key, "first_seen": now, "last_seen": now} for key in authors - known
        ])
    if known:
        db.execute(update(CommentUser), [{"source_key": key, "last_seen": now} for key in known])
    old_ids = existing(SongComment.id, records)
    if records.keys() - old_ids:
        db.execute(insert(SongComment), [row for key, row in records.items() if key not in old_ids],
                   execution_options={"render_nulls": True})
    if old_ids:
        db.execute(update(SongComment), [records[key] for key in old_ids])
    return len(records), invalid
