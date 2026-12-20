"""将限速采集日志合入样例副本，去重并附逐曲来源与覆盖统计。"""
import argparse
from collections import Counter
import json
from pathlib import Path
import re

from music_app.collect import COMMENTS
from music_app.ingest import normalize_comment, read_dataset
from scripts.collect_comments import UNSUITABLE


# 仅选取适合公开课堂展示的短评，整条排除，不改写原话。
SKIP = re.compile(
    r"约吗|狗日|狗逼|脑残|智障|草泥|妈逼|傻[比逼屌]|牛[逼比批]|[傻煞]笔|艹|"
    r"操[你他她]|特么|他妈|你妈|尼玛|我操|卧槽|老子|屌|鸡巴|牛逼|"
    r"裸照|意淫|做爱|性爱|性交|色情|援交|约炮|手淫|强暴|胸部|阴茎|高潮|卖淫|乳房|"
    r"自残|割腕|寻死|轻生|不想活|杀了|去死|死全家|"
    r"加[我v微]|企鹅号|私聊|求关注|关注我|点个赞|求赞|打卡|互关|网盘|链接|"
    r"\b(?:fuck\w*|bitch|nigg\w*|pussy|sex|porn|asshole|shit|sb|cnm|nmsl|tmd)\b|"
    r"(?:[零〇一二三四五六七八九幺\d][ .-]*){7}|[\w-]+\.(?:cn|com|net|org)\b|[<>]", re.I)


def usable(body):
    return bool(body) and not UNSUITABLE.search(body) and not SKIP.search(body)


def merge(data, events):
    songs = {s["id"] for p in data["playlists"] for s in p["songs"]}
    original = data["comments"]
    ids = {row["id"] for row in original}
    covered = {row["song_id"] for row in original}
    added = []
    sources = dict(data['collection'].get('comment_expansion', {}).get('songs', {}))
    for event in events:
        key = event["song_id"]
        if key not in songs or not event["source"].startswith(COMMENTS + key + "?"):
            raise ValueError("采集来源和歌曲目录不匹配")
        if key in covered:
            continue
        bodies = set()
        for row in event["comments"]:
            clean = normalize_comment(row, "real")
            if not clean or clean["song_id"] != key or clean["id"] in ids:
                continue
            if not usable(clean["body"]) or clean["body"] in bodies:
                continue
            ids.add(clean["id"])
            bodies.add(clean["body"])
            added.append({**clean, "published_at": row["published_at"]})
            if len(bodies) == 3:
                break
        if bodies:
            covered.add(key)
        previous = sources.get(key)
        sources[key] = {**{k: event[k] for k in ("source", "collected_at", "total")}, "kept": len(bodies)}
        if previous:
            sources[key]["initial"] = previous.get("initial", previous)

    rows = original + added
    counts = Counter(row["song_id"] for row in rows)
    zero = sum(r["total"] == 0 and not r["kept"] for r in sources.values())
    stats = dict(songs=len(songs), tracks=sum(len(p["songs"]) for p in data["playlists"]),
                 playlists=len(data["playlists"]), covered_songs=len(covered),
                 covered_playlists=sum(any(s["id"] in covered for s in p["songs"]) for p in data["playlists"]),
                 total_comments=len(rows), new_comments=len(added),
                 authors=len({r["author_key"] for r in rows if r.get("author_key")}),
                 songs_by_samples=dict(sorted(Counter(counts.values()).items())),
                 no_public_comments=zero, no_selection=sum(not r["kept"] for r in sources.values()) - zero,
                 rechecked=sum("initial" in r for r in sources.values()),
                 pending=len(songs - covered - sources.keys()))
    return {**data, "comments": rows, "collection": {**data["collection"],
            "comment_expansion": {"summary": stats, "songs": sources}}}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--catalog", type=Path, default=Path("data/netease_final.json"))
    parser.add_argument("--log", type=Path, default=Path(".local/song-comments.jsonl"))
    parser.add_argument("--extra", type=Path)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    events = []
    for path in [args.log, args.extra]:
        if path:
            with path.open(encoding="utf8") as log:
                events.extend(json.loads(line) for line in log if line.strip())
    result = merge(read_dataset(args.catalog), events)
    with args.out.open("x", encoding="utf8") as out:
        json.dump(result, out, ensure_ascii=False, indent=2)
    print(result["collection"]["comment_expansion"]["summary"])


if __name__ == "__main__":
    main()
