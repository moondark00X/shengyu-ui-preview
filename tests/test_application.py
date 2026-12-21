import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from sqlalchemy import func, select
from sqlalchemy.engine import URL

from music_app import create_app
from music_app.cli import exclude_test_ratings
from music_app.db import get_db, init_schema
from music_app.ingest import ingest_dataset, read_dataset
from music_app.models import Playlist, RatingEvent, RecommendationLog, SearchHistory, User, UserRating
from music_app.services import ratings_for_catalog


def catalog():
    return {
        "schema_version": 1, "dataset_kind": "real", "source": "独立测试夹具",
        "playlists": [
            {"id": str(i), "name": f"测试歌单 {i} 🎵", "tags": ["民谣" if i < 8 else "爵士"],
             "play_count": 100 + i, "songs": [{"id": 101, "name": "测试曲目"}]}
            for i in range(1, 15)
        ],
    }


class ApplicationTests(unittest.TestCase):
    def setUp(self):
        self.temp = TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        root = Path(self.temp.name)
        self.app = create_app({
            "TESTING": True, "MODE": "preview", "SECRET_KEY": "test-only-secret",
            "DATABASE_URL": URL.create("sqlite+pysqlite", database=str(root / "test.sqlite3")),
            "EVALUATION_DIR": root / "evaluation",
        })
        self.addCleanup(self.app.extensions["music_engine"].dispose)
        with self.app.app_context():
            init_schema()
            ingest_dataset(get_db(), catalog(), "real")
        self.client = self.app.test_client()

    def token(self):
        with self.client.session_transaction() as session:
            return session["csrf"]

    def register(self, name="course_user"):
        self.client.get("/auth/register")
        return self.client.post("/auth/register", data={
            "csrf_token": self.token(), "username": name, "password": "example-test-2026",
        }, follow_redirects=True)

    def put_json(self, url, payload):
        return self.client.put(url, json=payload, headers={"X-CSRF-Token": self.token()})

    def test_import_idempotence_pagination_and_escaped_search(self):
        with self.app.app_context():
            data = catalog()
            data["playlists"] += [data["playlists"][0], {"id": "bad"}]
            result = ingest_dataset(get_db(), data, "real")
            self.assertEqual((result["added"], result["updated"], result["duplicates"], result["invalid"]), (0, 14, 1, 1))
            self.assertEqual(get_db().scalar(select(func.count()).select_from(Playlist)), 14)
        self.assertEqual(self.client.get("/health").json["database"], "ready")
        self.assertEqual(self.client.get("/api/playlists?page=2").json["total"], 14)
        self.assertEqual(len(self.client.get("/api/playlists?page=2").json["items"]), 2)
        self.assertEqual(self.client.get("/api/playlists?q=%25").json["total"], 0)
        self.assertEqual(self.client.get("/api/playlists?tag=爵士").json["total"], 7)
        self.assertEqual(self.client.get("/playlists/not-found").status_code, 404)

    def test_song_artist_search_deduplicates_and_preserves_playlist_filters(self):
        data = catalog()
        shared = {"id": "track-test", "name": "Lemon", "artist": "米津玄師"}
        unique = [{"id": f"artist-song-{index}", "name": f"曲目 {index:02d}", "artist": "共同歌手"}
                  for index in range(13)]
        data["playlists"][0]["songs"] += [shared, *unique]
        data["playlists"][7]["songs"] += [shared]
        data["playlists"][1]["songs"] += [{"id": "other-track", "name": "Lemon", "artist": "其他歌手"}]
        with self.app.app_context():
            ingest_dataset(get_db(), data, "real")
        response = self.client.get("/api/playlists", query_string={"q": "lemon 米津玄師"}).json
        self.assertEqual((response["song_total"], response["total"]), (1, 2))
        self.assertEqual(response["songs"][0]["id"], "track-test")
        self.assertIn("#track-track-test", response["songs"][0]["url"])
        self.assertIn('id="track-track-test"', self.client.get("/playlists/1").get_data(as_text=True))
        response = self.client.get("/api/playlists", query_string={"q": "米津玄師", "tag": "爵士"}).json
        self.assertEqual((response["song_total"], response["total"]), (1, 1))
        self.assertEqual(response["songs"][0]["playlist_id"], "8")
        first = self.client.get("/api/playlists", query_string={"q": "共同歌手"}).json
        second = self.client.get("/api/playlists", query_string={"q": "共同歌手", "song_page": 2}).json
        self.assertEqual((first["song_total"], len(first["songs"]), len(second["songs"])), (13, 12, 1))
        self.assertEqual(first["total"], 1)
        self.assertEqual(second["song_page"], 2)

    def test_home_feature_changes_on_return_and_is_kept_across_pages(self):
        self.client.get("/")
        with self.client.session_transaction() as state:
            first = state["featured_playlist_id"]
        page = self.client.get("/?page=2")
        self.assertIn('data-discovery-hero  aria-labelledby=', page.get_data(as_text=True))
        with self.client.session_transaction() as state:
            self.assertEqual(state["featured_playlist_id"], first)
        self.client.get("/")
        with self.client.session_transaction() as state:
            self.assertNotEqual(state["featured_playlist_id"], first)

    def test_account_preferences_ratings_and_feedback(self):
        self.assertEqual(self.register().status_code, 200)
        csrf = self.token()
        with self.app.app_context():
            user = get_db().scalar(select(User))
            self.assertNotEqual(user.password_hash, "example-test-2026")
            user_id = user.id
        self.assertEqual(self.client.put("/api/ratings/1", json={"stars": 4}).status_code, 403)
        self.assertEqual(self.put_json("/api/ratings/1", {"stars": 0}).status_code, 400)
        self.assertEqual(self.put_json("/api/profile", {"tags": ["民谣"]}).status_code, 200)
        self.assertEqual(self.put_json("/api/ratings/1", {"stars": 5}).json["stars"], 5)
        self.assertFalse(self.put_json("/api/ratings/1", {"stars": 5}).json["changed"])
        self.assertEqual(self.put_json("/api/ratings/1", {"stars": 3}).json["stars"], 3)
        with self.app.app_context():
            self.assertEqual(get_db().get(UserRating, (user_id, "1")).stars, 3)
            self.assertEqual(get_db().scalar(select(func.count()).select_from(RatingEvent)), 2)
        ranked = self.client.get("/api/recommendations").json["results"]
        self.assertNotIn("1", [row["item_id"] for row in ranked])
        self.assertIn("民谣", ranked[0]["reason"])
        self.assertEqual(self.client.get("/my-ratings").status_code, 200)
        self.assertEqual(self.client.get("/analytics").status_code, 200)
        self.assertEqual(self.client.post("/auth/logout", data={"csrf_token": csrf}).status_code, 303)
        self.assertEqual(self.client.get("/my-ratings").status_code, 302)

    def test_search_history_is_explicit_and_separate_by_user(self):
        self.register()
        self.client.get("/api/playlists?q=测试")
        with self.app.app_context():
            self.assertEqual(get_db().scalar(select(func.count()).select_from(SearchHistory)), 0)
        saved = self.client.post("/api/search-history", json={"q": "测试"}, headers={"X-CSRF-Token": self.token()})
        self.assertEqual(saved.status_code, 204)
        chart = next(row for row in self.client.get("/api/analytics/summary").json["charts"] if row["key"] == "search")
        self.assertEqual(chart["rows"], [["测试", 1]])
        self.client.post("/auth/logout", data={"csrf_token": self.token()})
        self.register("another_user")
        chart = next(row for row in self.client.get("/api/analytics/summary").json["charts"] if row["key"] == "search")
        self.assertEqual(chart["rows"], [])

    def test_long_search_is_rejected_without_creating_a_record(self):
        self.register()
        response = self.client.post(
            "/api/search-history", json={"q": "长" * 121}, headers={"X-CSRF-Token": self.token()},
        )
        self.assertEqual(response.status_code, 400)
        with self.app.app_context():
            self.assertEqual(get_db().scalar(select(func.count()).select_from(SearchHistory)), 0)

    def test_login_throttle_applies_across_sessions_and_recovers(self):
        self.register()
        self.client.post("/auth/logout", data={"csrf_token": self.token()})
        self.client.get("/auth/login")
        denied = {"csrf_token": self.token(), "username": "COURSE_USER", "password": "wrong-test-password"}
        with patch("music_app.login_limit.time", return_value=620):
            for _ in range(5):
                self.assertEqual(self.client.post("/auth/login", data=denied).status_code, 400)
            with self.app.test_client() as client:
                client.get("/auth/login")
                with client.session_transaction() as session:
                    denied["csrf_token"] = session["csrf"]
                response = client.post("/auth/login", data=denied)
                self.assertEqual(response.status_code, 429)
                self.assertEqual(response.headers["Retry-After"], "280")
        with patch("music_app.login_limit.time", return_value=920):
            self.assertEqual(self.client.post("/auth/login", data={
                "csrf_token": self.token(), "username": "course_user", "password": "example-test-2026",
            }).status_code, 303)

    def test_comment_sample_and_favicon(self):
        self.assertEqual(self.client.get("/api/analytics/summary").json["comment_sample_count"], 0)
        data = catalog()
        data["comments"] = [{"id": "test-comment", "song_id": "101", "body": "适合晚上听"}]
        with self.app.app_context():
            ingest_dataset(get_db(), data, "real")
        self.assertEqual(self.client.get("/api/analytics/summary").json["comment_sample_count"], 1)
        self.assertIn("最近 1 条", self.client.get("/analytics").get_data(as_text=True))
        response = self.client.get("/favicon.ico")
        try:
            self.assertEqual(response.status_code, 200)
        finally:
            response.close()

    def test_complete_tracklist_and_scoped_public_comments(self):
        data = catalog()
        data["playlists"][0].update(trackCount=44, songs=[
            {"id": str(i), "name": f"歌曲{i}"} for i in range(201, 245)
        ])
        data["comments"] = [{
            "id": "end", "song_id": "244", "body": "晚安 <b>喜欢</b>", "liked_count": 0,
            "published_at": "2026-11-01T20:00:00Z", "author_key": "a" * 64,
        }]
        with self.app.app_context():
            ingest_dataset(get_db(), data, "real")
        songs = self.client.get("/api/playlists/1").json["songs"]
        self.assertEqual([song["id"] for song in songs], [str(i) for i in range(201, 245)])
        page = self.client.get("/playlists/1").get_data(as_text=True)
        self.assertEqual(page.count('class="track-position"'), 44)
        for value in ("共 44 首", "歌曲244", "晚安 &lt;b&gt;喜欢&lt;/b&gt;", "1 首有短评", "2026-11-02"):
            self.assertIn(value, page)
        self.assertNotIn("0 人赞过", page)
        self.assertNotIn("a" * 64, page)
        self.assertNotIn('class="song-discussion"', self.client.get("/playlists/2").get_data(as_text=True))
        self.assertIn("/playlists/1#comments-244", self.client.get("/analytics").get_data(as_text=True))

    def test_comment_batch_is_idempotent_and_scoped_to_catalog(self):
        record = {"id": "unique", "song_id": "101", "body": "第一次听到这首歌", "user_id": "42"}
        data = dict(catalog(), playlists=[], comments=[
            record, dict(record), dict(record, id="other", song_id="888"), {}, None,
        ])
        with self.app.app_context():
            report = ingest_dataset(get_db(), data, "real")
            self.assertEqual((report["comments"], report["invalid_comments"], report["duplicate_comments"]), (2, 2, 1))
            data["comments"] = [dict(record, body="二次更新")]
            ingest_dataset(get_db(), data, "real")
        summary = self.client.get("/api/analytics/summary").json
        self.assertEqual((summary["song_count"], summary["comment_song_count"], summary["comment_count"]), (1, 1, 1))
        for path in ("/playlists/1", "/playlists/2"):
            page = self.client.get(path).get_data(as_text=True)
            self.assertIn("二次更新", page)
            self.assertNotIn("第一次听到", page)

    def test_warm_playlist_never_reuses_rating_or_session(self):
        cache = self.app.extensions["playlist_cache"]
        cache.ttl = 300
        warm = self.client.head("/api/playlists/1")
        self.assertEqual(warm.headers["X-Catalog-Cache"], "miss")
        self.assertNotIn("Set-Cookie", warm.headers)
        self.register()
        self.put_json("/api/ratings/1", {"stars": 4})
        page = self.client.get("/playlists/1")
        self.assertEqual(page.headers["X-Catalog-Cache"], "hit")
        self.assertEqual(page.headers["Cache-Control"], "no-store")
        self.assertIn("render;dur=", page.headers["Server-Timing"])
        self.assertIn(b'data-confirmed="4"', page.data)
        self.put_json("/api/ratings/1", {"stars": 2})
        self.assertIn(b'data-confirmed="2"', self.client.get("/playlists/1").data)
        other = self.app.test_client()
        self.assertNotIn(b"data-confirmed", other.get("/playlists/1").data)
        self.assertNotIn(self.token().encode(), other.get("/playlists/1").data)
        self.client = other
        self.register("second_listener")
        self.assertIn(b'data-confirmed=""', self.client.get("/playlists/1").data)
        with patch("music_app.performance.monotonic", return_value=10**12):
            self.assertEqual(self.client.get("/playlists/1").headers["X-Catalog-Cache"], "miss")

    def test_lazy_comments_are_scoped_and_have_html_fallback(self):
        data = catalog()
        data["playlists"][1]["songs"] = [{"id": "202", "name": "另一曲"}]
        data["comments"] = [
            {"id": "one", "song_id": "101", "body": "旋律好听真动人", "liked_count": 8},
            {"id": "two", "song_id": "101", "body": "余下的<文本>"},
        ]
        with self.app.app_context():
            ingest_dataset(get_db(), data, "real")
        self.assertNotIn("余下的", self.client.get("/playlists/1").get_data(as_text=True))
        for url in ("/api/playlists/1/comments/101", "/playlists/1?comments=101"):
            html = self.client.get(url).get_data(as_text=True)
            self.assertIn("余下的&lt;文本&gt;", html)
            self.assertEqual(html.count('class="song-comment"'), 2)
        self.assertEqual(self.client.get("/api/playlists/2/comments/101").status_code, 404)

    def test_collaborative_demo_uses_snapshot_and_makes_no_writes(self):
        self.assertNotIn("/recommendations/demo", self.client.get("/recommendations").get_data(as_text=True))
        with self.app.app_context():
            path = Path(__file__).resolve().parents[1] / "data" / "netease_final.json"
            ingest_dataset(get_db(), read_dataset(path), "real")
        for method, explanation in (
            ("user_cf", "用户协同依据"),
            ("item_cf", "歌单协同依据"),
            ("hybrid", "歌单协同依据"),
        ):
            response = self.client.get("/recommendations/demo", query_string={"method": method})
            self.assertEqual(response.status_code, 200)
            page = response.get_data(as_text=True)
            self.assertIn("模拟演示", page)
            self.assertEqual(page.count('class="recommendation-row"'), 10)
            self.assertIn(explanation, page)
            if method == "hybrid":
                self.assertIn("用户协同依据", page)
        with self.app.app_context():
            for model in (User, UserRating, RecommendationLog):
                self.assertEqual(get_db().scalar(select(func.count()).select_from(model)), 0)

    def test_evaluation_excludes_verified_test_rating_only_in_snapshot(self):
        self.register()
        self.put_json("/api/ratings/1", {"stars": 5})
        self.put_json("/api/ratings/2", {"stars": 4})
        with self.app.app_context():
            user_id = get_db().scalar(select(User.id))
            stamp = get_db().get(UserRating, (user_id, "1")).updated_at.isoformat()
        exclusions = Path(self.temp.name) / "verified-ratings.json"
        exclusions.write_text(json.dumps({"ratings": [
            {"username": "course_user", "playlist_id": "1", "stars": 5, "updated_at": stamp},
            {"username": "course_user", "playlist_id": "2", "stars": 5, "updated_at": stamp},
        ]}), encoding="utf-8")
        with self.app.app_context():
            db = get_db()
            ratings = ratings_for_catalog(db)
            self.assertEqual(exclude_test_ratings(db, ratings, exclusions), 1)
            self.assertEqual(ratings, {user_id: {"2": 4}})
            self.assertEqual(db.scalar(select(func.count()).select_from(UserRating)), 2)

    def test_missing_mysql_is_reported_without_using_preview(self):
        app = create_app({"TESTING": True, "MODE": "mysql", "DATABASE_URL": None, "SECRET_KEY": "test"})
        with app.test_client() as client:
            self.assertEqual(client.get("/health").status_code, 503)
            self.assertEqual(client.get("/health").json["database"], "unconfigured")
            self.assertEqual(client.get("/").status_code, 503)
            result = client.get("/api/analytics/summary")
            self.assertEqual(result.status_code, 503)
            self.assertIn("error", result.json)
