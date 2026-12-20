import hashlib
import json
from pathlib import Path
from uuid import uuid4

import click
from flask import current_app
from sqlalchemy import select

from .db import DatabaseUnavailable, get_db, init_schema
from .demo import seed_demo, synthetic_ratings
from .evaluate import run_evaluation
from .ingest import ingest_dataset, read_dataset
from .models import User, UserRating
from .recommend import CatalogItem
from .services import catalog_items, dataset_kind, ratings_for_catalog


def write_json(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    pending = path.with_name(f".{path.name}.{uuid4().hex}.tmp")
    pending.write_text(json.dumps(data, indent=2, ensure_ascii=False, allow_nan=False) + "\n", encoding="utf-8")
    pending.replace(path)


def report_path(mode, synthetic):
    return Path(current_app.config["EVALUATION_DIR"]) / f"{mode}_{'synthetic' if synthetic else 'real'}.json"

def exclude_test_ratings(db, ratings, path):
    excluded = json.loads(path.read_text(encoding="utf-8"))
    skipped = 0
    for key in excluded.get("accounts", []):
        user = db.scalar(select(User.id).where(User.username_key == key))
        if user in ratings:
            skipped += len(ratings.pop(user))
    for entry in excluded.get("ratings", []):
        user = db.scalar(select(User.id).where(User.username_key == entry["username"]))
        if entry["playlist_id"] not in ratings.get(user, {}):
            continue
        row = db.get(UserRating, (user, entry["playlist_id"]))
        if row.stars == entry["stars"] and row.updated_at.isoformat() == entry["updated_at"]:
            del ratings[user][entry["playlist_id"]]
            if not ratings[user]:
                del ratings[user]
            skipped += 1
    return skipped


def register(app):
    @app.cli.command("init-db")
    def initialize():
        """Create the schema in the configured database."""
        try:
            init_schema()
        except DatabaseUnavailable as error:
            raise click.ClickException(str(error)) from error
        click.echo(f"Schema ready ({current_app.config['MODE']}).")

    @app.cli.command("import-data")
    @click.argument("path", type=click.Path(exists=True, dir_okay=False, path_type=Path))
    @click.option("--kind", type=click.Choice(["real", "synthetic"]), help="Required for CSV.")
    @click.option("--source", help="Required for CSV.")
    def import_data(path, kind, source):
        """Validate and import a JSON or CSV catalog."""
        try:
            dataset = read_dataset(path, kind, source)
            result = ingest_dataset(get_db(), dataset, dataset_kind())
        except (ValueError, OSError) as error:
            raise click.ClickException(str(error)) from error
        result.pop("collection", None)
        click.echo(json.dumps(result, ensure_ascii=False, indent=2))
        if result["status"] == "empty":
            raise click.ClickException("没有有效歌单导入。")
        click.echo("如目录发生变化，旧评价会隐藏。请运行 evaluate --synthetic 更新模拟评价，观测评价需单独重算。")

    @app.cli.command("seed-demo")
    def seed():
        """Populate only the explicit demo database with synthetic data."""
        if current_app.config["MODE"] != "demo":
            raise click.ClickException("seed-demo 仅适用于 MUSIC_APP_MODE=demo。")
        init_schema()
        click.echo(f"Demo initialized; added {seed_demo(get_db())} synthetic rating users.")

    @app.cli.command("collect")
    @click.option("--id", "ids", multiple=True, help="A publicly visible NetEase playlist ID.")
    @click.option("--discovery-file", type=click.Path(exists=True, dir_okay=False, path_type=Path))
    @click.option("--category")
    @click.option("--pages", type=click.IntRange(1, 3), default=1, show_default=True)
    @click.option("--limit", type=click.IntRange(1, 60), default=12, show_default=True)
    @click.option("--comment-songs", type=click.IntRange(0, 8), default=0)
    @click.option("--out", required=True, type=click.Path(dir_okay=False, path_type=Path))
    def collect(ids, discovery_file, category, pages, limit, comment_songs, out):
        """Collect a bounded public NetEase playlist sample."""
        from .collect import CollectionError, PublicCollector

        if out.exists():
            raise click.ClickException("输出文件已存在，请指定新的文件名。")
        if ids and discovery_file:
            raise click.ClickException("请选择 --id 或 --discovery-file 之一。")
        try:
            if discovery_file:
                discovery = json.loads(discovery_file.read_text(encoding="utf-8"))
                candidates = discovery["items"]
            else:
                candidates = {key: category for key in ids}
            if not isinstance(candidates, dict) or any(
                not key.isascii() or not key.isdigit() or len(key) > 64 for key in candidates
            ):
                raise ValueError("歌单 ID 须为数字字符串")
        except (ValueError, KeyError, OSError) as error:
            raise click.ClickException(str(error)) from error
        collector = PublicCollector()
        with collector.session:
            try:
                candidates = candidates or collector.discover(category, pages)
            except CollectionError as error:
                write_json(out, {
                    "schema_version": 1, "dataset_kind": "real", "source": "网易云音乐公开歌单发现页",
                    "playlists": [], "collection": {"requests": collector.events, "errors": [str(error)]},
                })
                raise click.ClickException(str(error)) from error
            dataset = collector.collect(candidates, limit, comment_songs)
        if discovery_file:
            dataset["collection"]["discovery"] = discovery.get("sources", [])
        write_json(out, dataset)
        click.echo(f"Saved {len(dataset['playlists'])} playlists and {len(dataset['comments'])} comments to {out}")
        if not dataset["playlists"]:
            raise click.ClickException("未取得有效歌单，请查看采集日志或导入已采集样例。")

    @app.cli.command("evaluate")
    @click.option("--synthetic", is_flag=True, help="Use deterministic synthetic ratings to verify the pipeline.")
    @click.option("--snapshot", type=click.Path(exists=True, dir_okay=False, path_type=Path), help="Replay a frozen experiment.")
    @click.option("--exclude-test-ratings", "exclude_file", type=click.Path(exists=True, dir_okay=False, path_type=Path),
                  help="Exclude verified test accounts and individual unchanged test ratings from an observed snapshot.")
    @click.option("--seed", type=click.IntRange(0, 2**31 - 1), default=42, show_default=True)
    def evaluate(synthetic, snapshot, exclude_file, seed):
        """Run held-out evaluation and save a versioned result for the dashboard."""
        demo_mode = current_app.config["MODE"] == "demo"
        excluded_count = 0
        if exclude_file and (synthetic or snapshot or demo_mode):
            raise click.ClickException("测试记录排除只用于从数据库创建真实评分快照。")
        if snapshot:
            if synthetic:
                raise click.ClickException("复现实验时沿用快照中的评分类型。")
            try:
                document = json.loads(snapshot.read_text(encoding="utf-8"))
                if document["schema_version"] != 1 or type(document["synthetic"]) is not bool:
                    raise ValueError("无法识别快照版本或评分类型")
                catalog = [CatalogItem(**row) for row in document["catalog"]]
                ratings = {int(user): rows for user, rows in document["ratings"].items()}
                synthetic = document["synthetic"]
                excluded_count = document.get("excluded_test_ratings", 0)
            except (KeyError, TypeError, ValueError, OSError) as error:
                raise click.ClickException("快照文件格式无效。") from error
        else:
            db = get_db()
            catalog = catalog_items(db)
            ratings = synthetic_ratings(catalog) if synthetic else ratings_for_catalog(db, include_demo=demo_mode)
            synthetic = synthetic or demo_mode
            if exclude_file:
                try:
                    excluded_count = exclude_test_ratings(db, ratings, exclude_file)
                except (KeyError, ValueError, OSError, TypeError) as error:
                    raise click.ClickException("无法读取已核对的测试记录排除清单。") from error
        if not catalog:
            raise click.ClickException("请先导入歌单。")
        if demo_mode and not synthetic:
            raise click.ClickException("演示模式请使用模拟评分快照。")
        report = run_evaluation(catalog, ratings, synthetic=synthetic, seed=seed)
        report["excluded_test_ratings"] = excluded_count
        frozen = json.dumps(
            {
                "schema_version": 1,
                "synthetic": synthetic,
                "catalog": [vars(item) for item in catalog],
                "ratings": {str(user): rows for user, rows in ratings.items()},
                **({"excluded_test_ratings": excluded_count} if excluded_count else {}),
            },
            sort_keys=True, ensure_ascii=False, separators=(",", ":"), allow_nan=False,
        ).encode()
        digest = hashlib.sha256(frozen).hexdigest()
        report["snapshot_sha256"] = digest
        path = report_path(current_app.config["MODE"], report["synthetic"])
        snapshot_path = path.parent / "snapshots" / f"{digest}.json"
        snapshot_path.parent.mkdir(parents=True, exist_ok=True)
        if not snapshot_path.exists():
            snapshot_path.write_bytes(frozen)
        report["snapshot"] = snapshot_path.relative_to(path.parent).as_posix()
        write_json(path, report)
        click.echo(
            f"Saved evaluation ({'synthetic' if report['synthetic'] else 'observed'}): "
            f"{report['test_users']} test users, {report['test_count']} test ratings."
        )
