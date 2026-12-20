"""按歌单轮流补采公开短评。串行限速，逐首保存，不使用登录态。"""
import argparse
from datetime import datetime, timezone
import json
from pathlib import Path
import re

from music_app.collect import COMMENTS, CollectionError, PublicCollector
from music_app.ingest import anonymous_author, count_value, date_value, identifier
from music_app.services import MUSIC_WORDS


def missing_songs(playlists, known):
    """优先没有评论的歌单，重复的歌曲只请求一次。"""
    visited = set(known)
    ordered = sorted(playlists, key=lambda p: sum(song["id"] in visited for song in p["songs"]))
    for index in range(max((len(p["songs"]) for p in ordered), default=0)):
        for playlist in ordered:
            if index < len(playlist["songs"]):
                key = playlist["songs"][index]["id"]
                if key not in visited and key.isdecimal():
                    visited.add(key)
                    yield key


UNSUITABLE = re.compile(
    r"@|https?[:：]|www\.|\d(?:[\s.-]*\d){6}|微信|加群|私信|扣扣|[qQ]{2}|联系方式|"
    r"发布了语音|请前往|已删除|分享图片|复制这条|求赞|互赞|赞我|骗赞|点赞|"
    r"手机号|身份证|自杀|去死|跳楼|强奸|约炮|操你|傻逼|他妈的|妈的|滚你|色情|黄网", re.I)


def select_comments(song_id, payload, *, compact=False):
    """优先音乐相关、短小可读的评论，兼顾热门和近期。仅保留去标识字段。"""
    chosen, seen, authors = [], set(), set()
    for field in ("hotComments", "comments"):
        candidates = []
        for raw in payload.get(field) or []:
            if not isinstance(raw, dict) or not isinstance(raw.get("content"), str):
                continue
            body = raw["content"].strip()
            key = identifier(raw.get("commentId"))
            author = raw.get("user") or {}
            token = anonymous_author(author.get("userId")) if isinstance(author, dict) else None
            plain = re.sub(r"\[.*?\]|[\W_]+", "", body)
            if (not key or not date_value(raw.get("time")) or len(body) > 88
                    or UNSUITABLE.search(body) or body.count("\n") > 3):
                continue
            readable = len(plain) >= 5 and len(set(plain)) >= 4
            if not readable and not (compact and len(set(plain)) >= 2 and
                    re.search(r"好听|好美|优美|动听|喜欢|好棒|温柔|太美|感动|经典|治愈|优雅|宁静|悠扬|悦耳|绝美", plain)):
                continue
            candidates.append(dict(id=key, song_id=song_id, author_key=token, body=body,
                                   liked_count=count_value(raw.get("likedCount")), published_at=raw["time"]))
        candidates.sort(key=lambda row: (not MUSIC_WORDS.search(row["body"]), len(row["body"]) > 54))
        for row in candidates:
            if row["body"] in seen or (row["author_key"] and row["author_key"] in authors):
                continue
            chosen.append(row)
            seen.add(row["body"])
            authors.add(row["author_key"])
            if len(chosen) >= (2 if field == "hotComments" else 3):
                break
    return chosen


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--catalog", type=Path, default=Path("data/netease_final.json"))
    parser.add_argument("--log", type=Path, default=Path(".local/song-comments.jsonl"))
    parser.add_argument("--limit", type=int, default=47)
    parser.add_argument("--direct", action="store_true")
    parser.add_argument("--supplement", action="store_true",
                        help="只查初筛未收录、原站有评论的曲目，需传入初筛合并文件和独立日志")
    args = parser.parse_args()
    data = json.loads(args.catalog.read_bytes())
    known = {row["song_id"] for row in data["comments"]}
    args.log.parent.mkdir(parents=True, exist_ok=True)
    if args.log.exists():
        with args.log.open(encoding="utf8") as previous:
            known.update(json.loads(row)["song_id"] for row in previous if row.strip())
    sources = data["collection"].get("comment_expansion", {}).get("songs", {})
    client = PublicCollector()
    if args.direct:
        client.session.trust_env = False
    empty = total = 0
    with args.log.open("a", encoding="utf8") as out:
        keys = missing_songs(data["playlists"], known)
        if args.supplement:
            keys = (key for key in keys if sources.get(key, {}).get("total"))
        for i, key in enumerate(keys, 1):
            if i > args.limit:
                break
            try:
                payload = client.get_json(COMMENTS + key, {"offset": 0, "limit": 30 if args.supplement else 12})
            except CollectionError as error:
                print("结束本批", key, error, flush=True)
                break
            if not isinstance(payload.get("comments"), list):
                print("评论格式变化，本批停止", flush=True)
                break
            rows = select_comments(key, payload, compact=args.supplement)
            record = dict(song_id=key, collected_at=datetime.now(timezone.utc).isoformat(),
                          source=client.events[-1]["url"], total=count_value(payload.get("total")), comments=rows)
            print(json.dumps(record, ensure_ascii=False), file=out, flush=True)
            total += len(rows)
            empty = 0 if rows else empty + 1
            if i % 50 == 0 or i == 1:
                print(i, "songs", total, "comments", flush=True)
            if empty >= 8 and not args.supplement:
                print("连续缺少有效样例，暂停检查", flush=True)
                break


if __name__ == "__main__":
    main()
