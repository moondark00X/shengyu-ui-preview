from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from pathlib import Path
import re
import time
from urllib.parse import parse_qs, urlencode, urlsplit, urlunsplit

from bs4 import BeautifulSoup
import requests

from .ingest import anonymous_author, identifier, text_value


BASE = "https://music.163.com"
DISCOVER = BASE + "/discover/playlist/"
DETAIL = BASE + "/api/v6/playlist/detail"
COMMENTS = BASE + "/api/v1/resource/comments/R_SO_4_"


class CollectionError(RuntimeError):
    def __init__(self, message, stop=False):
        super().__init__(message)
        self.stop = stop


def retry_after(response):
    value = response.headers.get("Retry-After")
    if not value:
        return 5.0
    try:
        if value.isdigit():
            return float(value)
        return max(0.0, (parsedate_to_datetime(value) - datetime.now(timezone.utc)).total_seconds())
    except (TypeError, ValueError, OverflowError):
        return 5.0


class PublicCollector:
    def __init__(self, session=None, interval=2.0):
        self.session = session or requests.Session()
        self.interval = max(interval, 2.0)
        self.last_request = None
        self.events = []

    def _wait(self):
        if self.last_request is not None:
            time.sleep(max(0.0, self.interval - (time.monotonic() - self.last_request)))
        self.last_request = time.monotonic()

    def fetch(self, url, params=None):
        rate_limited = False
        failures = 0
        while True:
            self._wait()
            try:
                response = self.session.get(url, params=params, timeout=(5, 12))
            except requests.exceptions.SSLError as error:
                self.events.append({"url": url, "outcome": "tls_error"})
                raise CollectionError("TLS 校验失败，停止采集", stop=True) from error
            except requests.RequestException as error:
                failures += 1
                self.events.append({"url": url, "outcome": type(error).__name__})
                if failures >= 3:
                    raise CollectionError("网络请求重试后仍失败", stop=True) from error
                continue
            status = response.status_code
            self.events.append({"url": response.url, "status": status})
            target = urlsplit(response.url)
            if target.hostname != "music.163.com" or re.search(r"login|captcha|verify", target.path, re.I):
                raise CollectionError("页面转入验证或登录流程，停止采集", stop=True)
            if status in (401, 403):
                raise CollectionError(f"访问受限（HTTP {status}），停止采集", stop=True)
            if status == 429:
                delay = retry_after(response)
                if rate_limited or delay > 60:
                    raise CollectionError("达到请求频率限制，本批结束", stop=True)
                rate_limited = True
                time.sleep(max(self.interval, delay))
                continue
            if status >= 500:
                failures += 1
                if failures < 3:
                    continue
                raise CollectionError(f"服务器重试后仍返回 HTTP {status}", stop=True)
            if status != 200:
                raise CollectionError(f"HTTP {status}")
            return response

    def get_json(self, url, params=None):
        response = self.fetch(url, params)
        try:
            payload = response.json()
        except ValueError as error:
            self.events.append({"url": response.url, "outcome": "invalid_json"})
            raise CollectionError("接口未返回有效 JSON，本批结束", stop=True) from error
        if not isinstance(payload, dict) or payload.get("code") != 200:
            code = payload.get("code") if isinstance(payload, dict) else None
            if code in (301, 401, 403, 429, -460):
                raise CollectionError("接口要求访问验证或限制频率，本批结束", stop=True)
            raise CollectionError("接口未返回可用数据")
        return payload

    def discover(self, category=None, pages=1):
        found = {}
        for page in range(pages):
            params = {"limit": 35, "offset": 35 * page}
            if category:
                params["cat"] = category
            response = self.fetch(DISCOVER, params)
            soup = BeautifulSoup(response.content, "html.parser")
            for link in soup.select('#m-pl-container a[href*="playlist?id="]'):
                value = parse_qs(urlsplit(link.get("href", "")).query).get("id", [None])[0]
                if value and value.isascii() and value.isdigit():
                    found.setdefault(value, category)
            if not found:
                break
        if not found:
            raise CollectionError("初始 HTML 没有歌单链接。请使用浏览器可见的公开歌单 ID 或样例导入。")
        return found

    def playlist(self, playlist_id, category=None):
        payload = self.get_json(DETAIL, {"id": playlist_id})
        playlist = payload.get("playlist")
        if not isinstance(playlist, dict) or identifier(playlist.get("id")) != playlist_id:
            raise CollectionError("歌单详情的 ID 与请求不匹配")
        named_tracks = {}
        for song in playlist.get("tracks") or []:
            if not isinstance(song, dict):
                continue
            song_id = identifier(song.get("id"))
            artists = " / ".join(
                a["name"] for a in song.get("ar", [])
                if isinstance(a, dict) and isinstance(a.get("name"), str)
            )
            if song_id:
                named_tracks[song_id] = {"id": song_id, "name": song.get("name"), "artist": artists}
        songs = []
        for track in playlist.get("trackIds") or []:
            song_id = identifier(track.get("id")) if isinstance(track, dict) else None
            if song_id:
                songs.append(named_tracks.get(song_id, {"id": song_id}))
        cover = text_value(playlist.get("coverImgUrl"), 1000)
        if cover and cover.startswith("http://"):
            cover = "https://" + cover[7:]
        record = {
            key: playlist[key] for key in (
                "name", "tags", "description", "createTime", "trackCount", "playCount",
                "subscribedCount", "shareCount", "commentCount",
            ) if key in playlist
        }
        creator = playlist.get("creator")
        record.update(
            id=playlist_id, category=category, cover_url=cover,
            creator=creator.get("nickname") if isinstance(creator, dict) else None,
            source_url=BASE + "/playlist?id=" + playlist_id,
            songs=songs or list(named_tracks.values()),
        )
        return record

    def comments(self, song_id, limit=6):
        payload = self.get_json(COMMENTS + song_id, {"limit": limit, "offset": 0})
        records = []
        for row in (payload.get("comments") or [])[:limit]:
            if not isinstance(row, dict):
                continue
            author = row.get("user")
            records.append({
                "id": identifier(row.get("commentId")), "song_id": song_id,
                "author_key": anonymous_author(author.get("userId")) if isinstance(author, dict) else None,
                "body": text_value(row.get("content"), 800), "liked_count": row.get("likedCount"),
                "published_at": row.get("time"),
            })
        return records

    def cover(self, row, folder: Path):
        url = row.get("cover_url")
        if not url:
            return
        parts = urlsplit(url)
        if parts.scheme != "https" or not (parts.hostname or "").endswith(".music.126.net"):
            return
        sized = urlunsplit(parts._replace(query=urlencode({"param": "520y520"})))
        self._wait()
        with self.session.get(sized, timeout=(5, 10), allow_redirects=False, stream=True) as response:
            mime = response.headers.get("Content-Type", "").split(";")[0]
            self.events.append({"url": sized, "status": response.status_code, "kind": "cover"})
            if response.status_code in (401, 403, 429):
                raise CollectionError(f"封面资源受限（HTTP {response.status_code}），停止下载封面", stop=True)
            if response.status_code != 200 or not mime.startswith("image/"):
                return
            data = response.raw.read(550001, decode_content=True)
        if not data or len(data) > 550000:
            return
        if data.startswith(b"\xff\xd8\xff"):
            suffix = "jpg"
        elif data.startswith(b"\x89PNG\r\n\x1a\n"):
            suffix = "png"
        elif data.startswith(b"RIFF") and data[8:12] == b"WEBP":
            suffix = "webp"
        else:
            return
        folder.mkdir(parents=True, exist_ok=True)
        name = row["id"] + "." + suffix
        (folder / name).write_bytes(data)
        row["cover_asset"] = "covers/" + name
        row["cover_source_url"] = sized

    def collect(self, candidates, limit, comment_songs=0, cover_folder=None):
        playlists, comments, failures = [], [], []
        stopped = False
        for playlist_id, category in list(candidates.items())[:limit]:
            try:
                playlists.append(self.playlist(playlist_id, category))
            except CollectionError as error:
                failures.append({"playlist_id": playlist_id, "message": str(error)})
                if error.stop:
                    stopped = True
                    break
        if not stopped and comment_songs:
            sample = dict.fromkeys(p["songs"][0]["id"] for p in playlists if p["songs"])
            for song_id in list(sample)[:comment_songs]:
                try:
                    comments.extend(self.comments(song_id))
                except CollectionError as error:
                    failures.append({"song_id": song_id, "message": str(error)})
                    if error.stop:
                        stopped = True
                        break
        if not stopped and cover_folder is not None:
            for playlist in playlists:
                try:
                    self.cover(playlist, cover_folder)
                except (requests.RequestException, CollectionError) as error:
                    failures.append({"cover": playlist["id"], "message": type(error).__name__})
                    break
        return {
            "schema_version": 1, "dataset_kind": "real",
            "source": "网易云音乐公开歌单发现页、歌单详情与歌曲评论",
            "collected_at": datetime.now(timezone.utc).isoformat(),
            "playlists": playlists, "comments": comments,
            "collection": {"requests": self.events, "errors": failures, "stopped": stopped},
        }
