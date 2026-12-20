import unittest
from unittest.mock import Mock, patch

from music_app.collect import CollectionError, PublicCollector
from music_app.ingest import count_value, normalize_playlist
from scripts.collect_comments import missing_songs, select_comments
from scripts.merge_comments import merge


class CleanupTests(unittest.TestCase):
    def test_missing_counts_and_unique_normalized_fields(self):
        cleaned = normalize_playlist({
            "id": 123, "name": " 漫步 🎶 ", "tags": "民谣，民谣；安静", "play_count": "3.4万",
            "commentCount": 0, "shareCount": -1, "cover_url": "javascript:alert(1)",
            "songs": [{"id": 12, "name": "一首歌"}, {"id": 12}, {"id": 13}],
        }, "real")
        self.assertEqual(cleaned.values["id"], "123")
        self.assertEqual(cleaned.values["name"], "漫步 🎶")
        self.assertEqual(cleaned.values["tags"], ["民谣", "安静"])
        self.assertEqual(cleaned.values["play_count"], 34000)
        self.assertEqual(cleaned.values["comment_count"], 0)
        self.assertIsNone(cleaned.values["share_count"])
        self.assertIsNone(cleaned.values["cover_url"])
        self.assertEqual([row["id"] for row in cleaned.songs], ["12", "13"])
        self.assertEqual(cleaned.values["track_count"], 2)
        self.assertIsNone(count_value("NaN"))


class CollectionControlTests(unittest.TestCase):
    def test_rotation_skips_known_and_repeated_tracks(self):
        playlists = [{"songs": [{"id": i} for i in ids]} for ids in (("1", "2", "3"), ("4", "2"), ("5",))]
        self.assertEqual(list(missing_songs(playlists, {"1"})), ["4", "5", "2", "3"])

    def test_comment_selection_and_source_coverage(self):
        def raw(key, body):
            return dict(commentId=key, time=1750000000000, user=dict(userId=key, nickname="私有字段"),
                        content=body, likedCount=key)
        payload = {"hotComments": [raw(1, "太喜欢这段前奏了"), raw(2, "手机13800000000"),
                                   raw(3, "太喜欢这段前奏了"), raw(4, "钢琴和弦好动人")],
                   "comments": [raw(5, "听着很有夏天的感觉"), raw(6, "请关注我的账号")]}
        rows = select_comments("8", payload)
        self.assertEqual([row["id"] for row in rows], ["1", "4", "5"])
        self.assertNotIn("私有字段", str(rows))
        self.assertEqual(len(rows[0]["author_key"]), 64)
        data = dict(collection={}, comments=[], playlists=[{"songs": [{"id": "8"}, {"id": "9"}]}])
        events = [dict(source="https://music.163.com/api/v1/resource/comments/R_SO_4_" + sid + "?limit=12",
                       song_id=sid, comments=entries, total=len(entries), collected_at="2026-12-20")
                  for sid, entries in (("8", rows), ("9", []))]
        result = merge(data, events + events)
        counts = result["collection"]["comment_expansion"]["summary"]
        self.assertEqual((counts["total_comments"], counts["covered_songs"], counts["no_public_comments"]), (3, 1, 1))

    def test_stops_immediately_on_restriction(self):
        session = Mock()
        session.get.return_value = Mock(status_code=403, url="https://music.163.com/playlist")
        with self.assertRaises(CollectionError) as caught:
            PublicCollector(session).fetch("https://music.163.com/playlist")
        self.assertTrue(caught.exception.stop)
        self.assertEqual(session.get.call_count, 1)

    @patch("music_app.collect.time.sleep")
    def test_rate_limit_waits_then_stops(self, wait):
        session = Mock()
        response = Mock(status_code=429, url="https://music.163.com/playlist", headers={"Retry-After": "4"})
        session.get.side_effect = [response, response]
        with self.assertRaises(CollectionError) as caught:
            PublicCollector(session).fetch("https://music.163.com/playlist")
        self.assertTrue(caught.exception.stop)
        self.assertEqual(session.get.call_count, 2)
        wait.assert_any_call(4.0)
