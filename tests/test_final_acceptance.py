"""期末目录、历史升级、只读模拟与跨账号推荐边界。"""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from sqlalchemy import func, select
from sqlalchemy.engine import URL

from music_app import create_app
from music_app.__main__ import bootstrap, FINAL_DATASET
from music_app.cli import report_path
from music_app.db import get_db, init_schema
from music_app.exclusions import build_exclusions
from music_app.ingest import ingest_dataset, read_dataset
from music_app.models import Playlist, PlaylistSong, Song, SongComment, User, UserRating, SearchHistory
from music_app.services import ratings_for_catalog, recommendation_page, save_rating
from music_app.web import analytics_data, available_genres


class Acceptance(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.app = self.make_app("preview")
        self.client = self.app.test_client()

    def make_app(self, mode):
        app = create_app({
            "MODE": mode, "TESTING": True, "SECRET_KEY": "isolated-unit-test",
            "DATABASE_URL": URL.create("sqlite+pysqlite", database=str(self.root / (mode + ".sqlite3"))),
            "EVALUATION_DIR": self.root / "eval",
        })
        self.addCleanup(app.extensions["music_engine"].dispose)
        return app

    def assert_final(self):
        with self.app.app_context():
            db = get_db()
            self.assertEqual([db.scalar(select(func.count()).select_from(model))
                              for model in (Playlist, PlaylistSong, Song, SongComment)],
                             [47, 2804, 2703, len(read_dataset(FINAL_DATASET)["comments"])])
            self.assertFalse(db.scalar(select(Song.id).where((Song.name.is_(None)) | (Song.artist.is_(None)))))
            for row in db.scalars(select(Playlist)):
                self.assertTrue((Path(self.app.static_folder) / row.cover_asset).is_file())
            report = analytics_data(db, None, "preview")["evaluation"]
            self.assertEqual(report["item_count"], 47)
            self.assertEqual(report["test_count"], 120)
            self.assertEqual(round(report["ranking"]["hybrid"]["ndcg"], 4), 0.1722)
            self.assertNotIn("独立", available_genres(db))
            self.assertIn("轻音乐", available_genres(db))

    def test_empty_and_repeat(self):
        bootstrap(self.app, None)
        self.assert_final()
        with self.app.app_context():
            result = ingest_dataset(get_db(), read_dataset(FINAL_DATASET), "real")
            self.assertEqual((result["added"], result["updated"]), (0, 47))
        bootstrap(self.app, None)
        self.assert_final()
        for method in ("user_cf", "item_cf", "hybrid"):
            text = self.client.get("/recommendations/demo?method=" + method).get_data(as_text=True)
            self.assertEqual(text.count('class="recommendation-row"'), 10)
            self.assertIn("47 份歌单", text)
            if method == "hybrid":
                self.assertEqual(text.count("用户协同依据"), 10)
                self.assertEqual(text.count("歌单协同依据"), 10)

    def test_upgrade_preserves_ratings_and_replaces_stale_result(self):
        legacy = FINAL_DATASET.with_name("netease_sample.json")
        target = FINAL_DATASET
        if not legacy.exists():
            # 提交包只含期末目录，按原有的 35 份歌单和 18 条评论构造隔离升级用例。
            target = self.root / FINAL_DATASET.name
            target.write_bytes(FINAL_DATASET.read_bytes())
            legacy = self.root / legacy.name
            doc = read_dataset(target)
            doc["playlists"] = doc["playlists"][:35]
            doc["comments"] = doc["comments"][:18]
            legacy.write_text(json.dumps(doc, ensure_ascii=False), encoding="utf8")
            self.enterContext(patch("music_app.__main__.FINAL_DATASET", target))
        bootstrap(self.app, None, legacy)
        with self.app.app_context():
            db = get_db()
            self.assertEqual(json.loads(report_path("preview", True).read_bytes())["item_count"], 35)
            db.add(User(id=55, username_key="legacy", display_name="旧账号", password_hash="fixture"))
            db.commit()
            key = db.scalar(select(Playlist.id))
            save_rating(db, 55, key, 5)
        bootstrap(self.app, None, target)
        self.assert_final()
        with self.app.app_context():
            self.assertEqual(get_db().get(UserRating, (55, key)).stars, 5)

    def test_upgrade_adds_only_short_reviews_on_old_complete_catalog(self):
        data = read_dataset(FINAL_DATASET)
        original_count = len(data["comments"])
        self.assertGreater(original_count, 66)
        data["comments"] = data["comments"][:66]
        with self.app.app_context():
            db = get_db()
            init_schema()
            ingest_dataset(db, data, "real")
            first = db.scalar(select(Playlist).order_by(Playlist.id))
            batch = first.collection_id
            song = db.scalar(select(Song).order_by(Song.id))
            song.name = "保留本地修订曲名"
            db.commit()
        bootstrap(self.app, None)
        with self.app.app_context():
            db = get_db()
            self.assertEqual(db.scalar(select(func.count()).select_from(SongComment)), original_count)
            self.assertEqual(db.scalar(select(Playlist.collection_id).order_by(Playlist.id)), batch)
            self.assertEqual(db.scalar(select(Song.name).order_by(Song.id)), "保留本地修订曲名")

    def test_partial_import_preserves_absent_and_invalidates_report(self):
        bootstrap(self.app, None)
        with self.app.app_context():
            db = get_db()
            item = next(x for x in db.scalars(select(Playlist)) if x.tags)
            prev = (item.tags, item.category, item.cover_asset, item.creator, item.track_count)
            row = {"id": item.id, "name": "修订标题", "playCount": 12}
            data = dict(schema_version=1, source="fixture", dataset_kind="real", playlists=[row])
            ingest_dataset(db, data, "real")
            self.assertEqual(prev, (item.tags, item.category, item.cover_asset, item.creator, item.track_count))
            self.assertIn("修订标题", item.search_text)
            self.assertIn(prev[0][0].casefold(), item.tag_index)
            summary = analytics_data(db, None, "preview")
            self.assertIsNone(summary["evaluation"])
            self.assertTrue(summary["evaluation_stale"])
            row.update(tags=[], category=None)
            ingest_dataset(db, data, "real")
            self.assertEqual((item.tags, item.category, item.tag_index), ([], None, "||"))
        bootstrap(self.app, None)
        with self.app.app_context():
            db = get_db()
            self.assertTrue(db.scalar(select(Playlist.id).where(Playlist.name == "修订标题")))
            self.assertIsNotNone(analytics_data(db, None, "preview")["evaluation"])

    def test_synthetic_demo_has_candidates(self):
        app = self.make_app("demo")
        bootstrap(app, None)
        for method in ("user_cf", "item_cf", "hybrid"):
            page = app.test_client().get("/recommendations/demo?method=" + method).get_data(as_text=True)
            self.assertIn("24 份歌单", page)
            self.assertEqual(page.count('class="recommendation-row"'), 10)

    def test_no_match_search_and_exclusions(self):
        with self.app.app_context():
            init_schema()
            db = get_db()
            ingest_dataset(db, read_dataset(FINAL_DATASET), "real")
            db.add_all(User(id=n, username_key=f"test{n}", display_name="临时", password_hash="fixture")
                       for n in (1, 2))
            db.commit()
            before = recommendation_page(db, 1, "content")[0]
            db.add(SearchHistory(user_id=1, keyword="民谣", result_count=0))
            db.commit()
            self.assertEqual(before, recommendation_page(db, 1, "content")[0])
            db.add(SearchHistory(user_id=1, keyword="民谣", result_count=4))
            db.commit()
            self.assertNotEqual(before, recommendation_page(db, 1, "content")[0])
            key = db.scalar(select(Playlist.id))
            save_rating(db, 1, key, 3)
            stamp = db.get(UserRating, (1, key)).updated_at.isoformat()
            self.app.config["TEST_EXCLUSIONS"] = build_exclusions(
                {"ratings": [dict(username="test1", playlist_id=key, stars=3, updated_at=stamp)]}, "isolated")
            self.assertEqual(ratings_for_catalog(db, viewer=2), {})
            self.assertEqual(ratings_for_catalog(db, viewer=1)[1][key], 3)
            self.assertEqual(ratings_for_catalog(db)[1][key], 3)
            save_rating(db, 1, key, 5)
            self.assertEqual(ratings_for_catalog(db, viewer=2)[1][key], 5)
