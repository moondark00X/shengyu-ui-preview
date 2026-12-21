"""Create a bounded, auditable public catalog snapshot for final acceptance."""

import argparse
from datetime import datetime, timezone
import json
from pathlib import Path
import sys

if not __package__:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from music_app.collect import BASE, CollectionError, PublicCollector
from music_app.ingest import identifier, read_dataset, text_value


def missing_displayed_tracks(playlists, limit=30):
    known = {
        str(song["id"]) for item in playlists for song in item["songs"]
        if song.get("name") and song.get("artist")
    }
    return list(dict.fromkeys(
        str(song["id"]) for item in playlists for song in item["songs"][:limit]
        if str(song["id"]) not in known
    ))


def enrich(collector, playlists, *, all_tracks=False):
    limit = None if all_tracks else 30
    missing = missing_displayed_tracks(playlists, limit)
    metadata = {str(song["id"]): {k: song[k] for k in ("name", "artist")}
                for item in playlists for song in item["songs"]
                if song.get("name") and song.get("artist")}
    known = len(metadata)
    for offset in range(0, len(missing), 35):
        batch = missing[offset:offset + 35]
        payload = collector.get_json(BASE + "/api/song/detail/", {"ids": json.dumps(batch)})
        for item in payload.get("songs", []):
            if not isinstance(item, dict) or identifier(item.get("id")) not in batch:
                continue
            artists = item.get("artists", item.get("ar", []))
            name = text_value(item.get("name"), 250)
            artist = text_value(" / ".join(row["name"] for row in artists or []
                                           if isinstance(row, dict) and isinstance(row.get("name"), str)), 250)
            metadata[str(item["id"])] = {"name": name, "artist": artist}
    for item in playlists:
        for song in item["songs"]:
            for key, value in metadata.get(str(song["id"]), {}).items():
                if value and not song.get(key):
                    song[key] = value
    return {"per_playlist_limit": limit, "missing_ids_before": len(missing),
            "missing_ids_after": len(missing_displayed_tracks(playlists, limit)),
            "confirmed_metadata_ids": len(metadata) - known}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", required=True, type=Path)
    parser.add_argument("--input", type=Path)
    parser.add_argument("--candidate", action="append", default=[], type=int)
    parser.add_argument("--category", default="流行")
    parser.add_argument("--candidate-source", help="手选候选的实际发现页或来源")
    parser.add_argument("--all-tracks", action="store_true", help="补全全部曲目，默认仅前 30 首")
    parser.add_argument("--cover-folder", type=Path)
    parser.add_argument("--expand", type=int, choices=range(0, 13), default=12)
    args = parser.parse_args()
    root = Path(__file__).resolve().parents[1]
    source_file = args.input or root / "data" / "netease_final.json"
    if args.out.exists():
        parser.error("输出文件已存在，请指定新文件。")
    data = read_dataset(source_file)
    prior = data.get("collection", {})
    collector = PublicCollector()
    collector.session.max_redirects = 2
    failures = []
    extra = {"playlists": [], "comments": []}
    initial = data["playlists"]
    try:
        quality = enrich(collector, initial, all_tracks=args.all_tracks)
        if args.cover_folder:
            for row in initial:
                if not row.get("cover_asset"):
                    collector.cover(row, args.cover_folder)
    except CollectionError as error:
        failures.append({"phase": "metadata", "error": str(error), "stopped": error.stop})
        quality = {}
    if args.expand and not failures:
        existing = {item["id"] for item in initial}
        try:
            found = {str(item): args.category for item in args.candidate} or collector.discover(category=args.category, pages=1)
            candidates = {key: category for key, category in found.items() if key not in existing}
            extra = collector.collect(candidates, args.expand, comment_songs=8, cover_folder=args.cover_folder)
            if extra["playlists"] and not extra["collection"]["stopped"]:
                quality["expansion"] = enrich(collector, extra["playlists"], all_tracks=args.all_tracks)
        except CollectionError as error:
            failures.append({"phase": "expansion", "error": str(error), "stopped": error.stop})
    comments = {str(row["id"]): row for row in [*data["comments"], *extra["comments"]] if row.get("id")}
    data.update(
        source="网易云音乐公开歌单、曲目详情与歌曲评论",
        collected_at=datetime.now(timezone.utc).isoformat(),
        playlists=[*initial, *extra["playlists"]],
        comments=list(comments.values()),
        collection={"source_snapshot": source_file.name, "metadata": quality,
                    "prior_metadata": prior.get("metadata"),
                    "candidate_source": (args.candidate_source or "手动指定候选") if args.candidate else prior.get("candidate_source"),
                    "added_playlists": len(extra["playlists"]),
                    "discovery_errors": failures + extra.get("collection", {}).get("errors", []),
                    "requests": prior.get("requests", []) + collector.events},
    )
    with args.out.open("x", encoding="utf-8", newline="\n") as output:
        json.dump(data, output, ensure_ascii=False, indent=2)
        output.write("\n")
    print(json.dumps({"playlists": len(data["playlists"]), "comments": len(data["comments"]),
                      "metadata": quality, "failures": data["collection"]["discovery_errors"]}, ensure_ascii=False))


if __name__ == "__main__":
    main()
