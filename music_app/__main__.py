import argparse
import json
import os
from pathlib import Path
import subprocess
import time

from sqlalchemy import func, select
from sqlalchemy.exc import SQLAlchemyError

from . import create_app
from .cli import report_path
from .db import DatabaseUnavailable, database_status, get_db, init_schema, portable_config
from .demo import seed_demo
from .evaluate import catalog_fingerprint, matching_report
from .ingest import ingest_dataset, normalize_playlist, read_dataset
from .models import PlaylistSong, Song, SongComment
from .services import catalog_items, catalog_statement


PROJECT = Path(__file__).resolve().parent.parent
FINAL_DATASET = PROJECT / "data" / "netease_final.json"


def portable_mysql():
    url, private = portable_config()
    if url is None:
        raise RuntimeError("请设置 MUSIC_DATABASE_URL 指向 MySQL，或用 --mode preview 预览真实样例。")
    return url, private


def start_portable_mysql(private):
    if os.name != "nt":
        raise RuntimeError("便携 MySQL 仅在已初始化的 Windows 环境可启动。")
    location = Path((private / "run-location.txt").read_text(encoding="utf-8").strip())
    if not location.is_dir() or not location.samefile(private):
        raise RuntimeError("便携 MySQL 的本机路径已变动，请设置可用的 MUSIC_DATABASE_URL。")
    binaries = sorted(location.glob("mysql-*-winx64/bin/mysqld.exe"))
    if len(binaries) != 1:
        raise RuntimeError("找不到本项目初始化的 MySQL 二进制。")
    with (private / "startup.txt").open("ab") as output:
        return subprocess.Popen(
            [str(binaries[0]), "--defaults-file=" + str(location / "my.ini"), "--console"],
            cwd=location,
            stdin=subprocess.DEVNULL, stdout=output, stderr=subprocess.STDOUT,
            creationflags=subprocess.CREATE_NO_WINDOW | subprocess.CREATE_NEW_PROCESS_GROUP,
        )


def bundled_upgrade(db, rows, sample_path):
    """只识别未经自定义的旧样例，绝不按歌单数单独判断。"""
    if not rows:
        return read_dataset(sample_path)
    if sample_path != FINAL_DATASET or len(rows) not in (35, 47):
        return None
    complete = False
    if len(rows) == 47:
        count = db.scalar(select(func.count()).select_from(SongComment))
        complete = not db.scalar(select(Song.id).where(
                (Song.name.is_(None)) | (Song.artist.is_(None))).limit(1))
        if count != 66 and complete:
            return None
    for filename in ("netease_sample.json", "netease_acceptance.json", "netease_final.json"):
        path = sample_path.with_name(filename)
        if not path.is_file():
            continue
        data = read_dataset(path)
        if len(data["playlists"]) != len(rows):
            continue
        clean = {p.values["id"]: p for p in (normalize_playlist(raw, "real") for raw in data["playlists"])}
        if set(rows) != set(clean):
            continue
        # MySQL DATETIME(0) 将采集时间舍入整秒，SQLite 保留微秒。
        def same_value(key, column, value):
            stored = getattr(rows[key], column)
            if column == "published_at" and stored and value and db.get_bind().dialect.name == "mysql":
                return abs((stored - value).total_seconds()) <= 0.5
            return stored == value

        if any(not same_value(key, column, value) for key, item in clean.items()
               for column, value in item.values.items() if column not in ("search_text", "tag_index", "cover_asset")):
            continue
        if any(row.cover_asset != clean[key].values["cover_asset"] and
               not (len(rows) == 47 and row.cover_asset is None) for key, row in rows.items()):
            continue
        actual = list(db.execute(select(PlaylistSong.playlist_id, PlaylistSong.song_id)
                      .order_by(PlaylistSong.playlist_id, PlaylistSong.position)))
        expected = [(key, song["id"]) for key in sorted(clean) for song in clean[key].songs or []]
        bodies = dict(db.execute(select(SongComment.id, SongComment.body)).all())
        if actual != expected:
            continue
        if complete and filename == "netease_final.json":
            # 扩充评论前的完整曲库。仅允许追加评论，保留歌曲资料和用户改动。
            if len(bodies) == 66 and len(data["comments"]) > 66 and bodies == {
                    str(c["id"]): c["body"] for c in data["comments"][:66]}:
                return {**data, "playlists": [], "comments": data["comments"][66:]}
        if not complete and bodies == {str(c["id"]): c["body"] for c in data["comments"]}:
            return read_dataset(sample_path)
    return None


def bootstrap(app, private, sample_path=FINAL_DATASET):
    with app.app_context():
        try:
            init_schema()
        except SQLAlchemyError:
            if private is None:
                raise
            process = start_portable_mysql(private)
            for _ in range(26):
                if process.poll() is not None:
                    raise RuntimeError("便携 MySQL 启动失败，请查看 .local/mysql/startup.txt。")
                try:
                    init_schema()
                    break
                except SQLAlchemyError:
                    time.sleep(0.4)
            else:
                raise RuntimeError("便携 MySQL 未就绪，请查看 .local/mysql/startup.txt。")
        ok, _ = database_status()
        if not ok:
            raise RuntimeError("数据库连接或表结构不可用。")
        db = get_db()
        mode = app.config["MODE"]
        if mode == "demo":
            seed_demo(db)
        elif sample_path.is_file():
            rows = {row.id: row for row in db.scalars(catalog_statement())}
            upgrade = bundled_upgrade(db, rows, sample_path)
            if upgrade:
                result = ingest_dataset(db, upgrade, "real")
                print(f"已导入 {result['added']} 份歌单与 {result['comments']} 条评论。", flush=True)
        catalog = catalog_items(db)
        try:
            old = json.loads(report_path(mode, True).read_bytes())
        except (OSError, ValueError):
            old = None
        generate_example = len(catalog) >= 10 and not matching_report(old, catalog_fingerprint(catalog))

    if generate_example:
        result = app.test_cli_runner().invoke(args=["evaluate", "--synthetic"])
        if result.exit_code:
            raise RuntimeError("模拟评价初始化失败，可在启动后手动运行 evaluate --synthetic。")


def main():
    parser = argparse.ArgumentParser(description="启动声屿歌单推荐系统")
    parser.add_argument("--mode", choices=("mysql", "preview", "demo"), default=os.environ.get("MUSIC_APP_MODE", "mysql"))
    parser.add_argument("--port", type=int, default=8000)
    parser.add_argument("--no-bootstrap", action="store_true", help="使用已初始化的数据库")
    args = parser.parse_args()
    if not 1024 <= args.port <= 65535:
        parser.error("端口须在 1024–65535。")

    private = None
    url = os.environ.get("MUSIC_DATABASE_URL")
    try:
        if args.mode == "mysql" and not url:
            url, private = portable_mysql()
        elif args.mode != "mysql":
            url = None
        app = create_app({"MODE": args.mode, "DATABASE_URL": url})
        if not args.no_bootstrap:
            bootstrap(app, private)
    except (RuntimeError, DatabaseUnavailable, SQLAlchemyError, OSError, ValueError, KeyError) as error:
        if isinstance(error, (SQLAlchemyError, ValueError, KeyError)):
            parser.exit(1, f"启动失败（{type(error).__name__}），请检查数据库配置和依赖。\n")
        parser.exit(1, f"启动失败：{error}\n")
    print(f"声屿（{args.mode}）已准备就绪：http://127.0.0.1:{args.port}", flush=True)
    app.run(host="127.0.0.1", port=args.port, debug=False, use_reloader=False)


if __name__ == "__main__":
    main()
