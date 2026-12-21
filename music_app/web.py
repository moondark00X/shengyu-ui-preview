from collections import Counter
from dataclasses import asdict
from datetime import timedelta
import json
from math import ceil
from pathlib import Path
from time import monotonic

from flask import Blueprint, abort, current_app, flash, g, jsonify, redirect, render_template, request, session, url_for
from sqlalchemy import func, select

from .auth import login_required
from .cli import report_path
from .db import get_db
from .demo import synthetic_ratings
from .evaluate import EVAL_METHODS, catalog_fingerprint, matching_report
from .ingest import text_value
from .models import CollectionRun, Playlist, PlaylistSong, SearchHistory, SongComment, User, UserProfile, UserRating, utcnow
from .preferences import GENRES, MOODS, SCENES, canonical
from .recommend import CatalogItem, METHODS, RecommendationEngine
from .services import (
    SORTS, catalog_statement, cover_src, dataset_kind, featured_playlist, list_songs,
    comment_examples, log_recommendations, playlist_by_id, playlist_comments, playlist_json, recommendation_page,
    record_search, save_rating, search_catalog,
)


bp = Blueprint("web", __name__)
api = Blueprint("api", __name__, url_prefix="/api")
PLAYABLE_NETEASE = json.loads(Path(__file__).with_name("playable_netease.json").read_text(encoding="utf-8"))
COMMENT_TERMS = (
    "旋律", "钢琴", "好听", "喜欢", "安静", "治愈", "想念", "好美",
    "放松", "温柔", "晚安", "夏天", "循环", "回忆", "感动", "舒服",
)


@bp.app_template_filter("comment_date")
def comment_date(value):
    # 评论入库时统一为 UTC，展示按北京时间换算日期。
    return (value + timedelta(hours=8)).date().isoformat()


@bp.app_template_filter("compact_number")
def compact_number(value):
    if value is None:
        return "—"
    if value >= 100000000:
        return f"{value / 100000000:.1f}".rstrip("0").rstrip(".") + " 亿"
    if value >= 10000:
        return f"{value / 10000:.1f}".rstrip("0").rstrip(".") + " 万"
    return f"{value:,}"


@bp.app_context_processor
def presentation_helpers():
    return {"cover_src": cover_src, "methods": METHODS}


def search_args():
    return (
        request.args.get("q", ""),
        request.args.get("tag", ""),
        request.args.get("sort", "popular"),
        request.args.get("page", default=1, type=int),
        request.args.get("song_page", default=1, type=int),
    )


def available_genres(db):
    # 只提供实际分类或原始标签能匹配的选项，不把标题关键词当作采集标签。
    terms = set()
    for category, tags in db.execute(catalog_statement().with_only_columns(Playlist.category, Playlist.tags)):
        terms.update(canonical(term) for term in (*tags, category) if term)
    return [tag for tag in GENRES if canonical(tag) in terms]


def catalog_context(page):
    filters = available_genres(get_db())
    if page.tag and page.tag not in filters:
        filters.append(page.tag)
    return {"catalog": page, "filters": filters, "sorts": SORTS}


@bp.get("/")
def discover():
    db = get_db()
    page = search_catalog(db, *search_args())
    featured = featured_playlist(db, session.get("featured_playlist_id"),
                                 rotate=not page.q and not page.tag and page.page == 1)
    if featured is not None:
        session["featured_playlist_id"] = featured.id
    return render_template(
        "discover.html", active="discover", title="发现音乐", featured=featured,
        **catalog_context(page),
    )


@api.get("/playlists")
def playlists():
    page = search_catalog(get_db(), *search_args())
    return jsonify(
        items=[playlist_json(item) for item in page.items],
        songs=[{"id": song.id, "name": song.name, "artist": song.artist, "playlist_id": song.playlist_id,
                "url": url_for("web.playlist", item_id=song.playlist_id, _anchor="track-" + song.id)}
               for song in page.songs],
        page=page.page, pages=page.pages, total=page.total,
        song_page=page.song_page, song_pages=page.song_pages, song_total=page.song_total,
        q=page.q, tag=page.tag, sort=page.sort,
        fragment=render_template("fragments/catalog.html", **catalog_context(page)),
    )


@api.post("/search-history")
@login_required
def search_history():
    data = json_body()
    if isinstance(data.get("q"), str) and len(data["q"].strip()) > 120:
        return jsonify(error="搜索关键词最多 120 个字符。"), 400
    keyword = text_value(data.get("q"), 120)
    if keyword:
        db = get_db()
        tag = text_value(data.get("tag"), 32) or ""
        page = search_catalog(db, keyword, tag)
        record_search(db, g.user.id, keyword, page.total)
    return "", 204


def get_playlist(db, item_id):
    item = playlist_by_id(db, item_id)
    if item is None:
        abort(404)
    return item


def public_playlist(item_id):
    # 缓存 SQL 结果行，不跨请求保留 Session、用户身份、评分或 CSRF。
    def load():
        db = get_db()
        catalog = select(Playlist.__table__).where(Playlist.dataset_kind == dataset_kind())
        item = db.execute(catalog.where(Playlist.id == item_id)).first()
        if not item:
            abort(404)
        related = db.execute(
            catalog.where(Playlist.id != item.id, Playlist.category == item.category)
            .order_by(Playlist.play_count.desc(), Playlist.id).limit(3)
        ).all() if item.category else []
        return item, list_songs(db, item.id), related, playlist_comments(db, item.id)

    started = monotonic()
    result, g.cache_hit = current_app.extensions["playlist_cache"].read((dataset_kind(), item_id), load)
    g.catalog_ms = (monotonic() - started) * 1000
    return result


@bp.get("/playlists/<item_id>")
def playlist(item_id):
    item, songs, related, comments = public_playlist(item_id)
    playable = {
        song.id: PLAYABLE_NETEASE[song.id] for song, _ in songs if song.id in PLAYABLE_NETEASE
    } if item.source_url and item.source_url.startswith("https://music.163.com/") else {}
    started = monotonic()
    html = render_template(
        "playlist.html", active="playlist", title=item.name, item=item, rating=g.get("rating"), songs=songs, related=related,
        discussions=comments, expanded=request.args.get("comments"), playable=playable,
    )
    g.render_ms = (monotonic() - started) * 1000
    return html


@api.get("/playlists/<item_id>")
def playlist_info(item_id):
    item, songs, _, _ = public_playlist(item_id)
    if request.method == "HEAD":
        return "", 200
    return jsonify(
        **playlist_json(item), description=item.description, source_url=item.source_url,
        songs=[{"id": row.id, "name": row.name, "artist": row.artist} for row, _ in songs],
    )


@api.get("/playlists/<item_id>/comments/<song_id>")
def song_comments(item_id, song_id):
    rows = public_playlist(item_id)[3].get(song_id)
    if not rows:
        abort(404)
    return render_template("fragments/comments.html", rows=rows)


@bp.post("/playlists/<item_id>/rating")
@login_required
def rating_form(item_id):
    db = get_db()
    get_playlist(db, item_id)
    try:
        save_rating(db, g.user.id, item_id, request.form.get("stars", type=int))
    except ValueError as error:
        flash(str(error), "error")
    else:
        flash("评分已保存。", "success")
    target = url_for("web.my_ratings") if request.form.get("return_to") == "ratings" else url_for("web.playlist", item_id=item_id)
    return redirect(target, 303)


@api.put("/ratings/<item_id>")
@login_required
def rating_api(item_id):
    db = get_db()
    get_playlist(db, item_id)
    try:
        result = save_rating(db, g.user.id, item_id, json_body().get("stars"))
    except ValueError as error:
        return jsonify(error=str(error)), 400
    return jsonify(result)


@bp.get("/my-ratings")
@login_required
def my_ratings():
    db = get_db()
    stmt = (
        select(UserRating, Playlist).join(Playlist, Playlist.id == UserRating.playlist_id)
        .where(UserRating.user_id == g.user.id, Playlist.dataset_kind == dataset_kind())
    )
    total = db.scalar(select(func.count()).select_from(stmt.subquery())) or 0
    pages = max(1, ceil(total / 20))
    page = min(pages, max(1, request.args.get("page", default=1, type=int)))
    ratings = db.execute(
        stmt.order_by(UserRating.updated_at.desc(), Playlist.id).offset(20 * (page - 1)).limit(20)
    ).all()
    return render_template("ratings.html", active="ratings", title="我的评分", ratings=ratings, total=total, page=page, pages=pages)


def json_body():
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        abort(400)
    return data


def profile_values(profile, user):
    return {
        "display_name": user.display_name,
        "tags": profile.tags if profile else [],
        "scene": profile.scene if profile else "",
        "mood": profile.mood if profile else "",
    }


def validate_profile(data, user):
    raw_tags = data.get("tags", [])
    scene, mood = data.get("scene") or "", data.get("mood") or ""
    name = data.get("display_name", user.display_name)
    errors = {}
    if not isinstance(raw_tags, list) or any(not isinstance(tag, str) or tag not in GENRES for tag in raw_tags):
        errors["tags"] = "请选择列表中的音乐类型。"
        raw_tags = []
    tags = list(dict.fromkeys(raw_tags))
    if len(tags) > 8:
        errors["tags"] = "最多选择 8 种音乐类型。"
    if not isinstance(scene, str) or (scene and scene not in SCENES):
        errors["scene"] = "请选择列表中的聆听场景。"
        scene = ""
    if not isinstance(mood, str) or (mood and mood not in MOODS):
        errors["mood"] = "请选择列表中的心情。"
        mood = ""
    name = name.strip() if isinstance(name, str) else ""
    if not 1 <= len(name) <= 50 or any(ord(c) < 32 for c in name):
        errors["display_name"] = "请输入 1–50 个可显示的字符。"
    return {"display_name": name[:50], "tags": tags, "scene": scene, "mood": mood}, errors


def store_profile(db, user, data):
    profile = db.get(UserProfile, user.id)
    if profile is None:
        profile = UserProfile(user_id=user.id)
        db.add(profile)
    user.display_name = data["display_name"]
    profile.tags = data["tags"]
    profile.scene = data["scene"] or None
    profile.mood = data["mood"] or None
    profile.updated_at = utcnow()
    db.commit()


@bp.route("/preferences", methods=["GET", "POST"])
@login_required
def preferences():
    db = get_db()
    values = profile_values(db.get(UserProfile, g.user.id), g.user)
    errors = {}
    if request.method == "POST":
        values, errors = validate_profile(
            {**request.form, "tags": request.form.getlist("tags")}, g.user,
        )
        if not errors:
            store_profile(db, g.user, values)
            flash("偏好已保存，新的推荐已准备好。", "success")
            return redirect(url_for("web.recommendations"), 303)
    genres = available_genres(db)
    missing = [tag for tag in values["tags"] if tag not in genres]
    return render_template(
        "preferences.html", active="preferences", title="音乐偏好",
        values=values, errors=errors, genres=genres + missing, missing=missing, scenes=SCENES, moods=MOODS,
    ), 400 if errors else 200


@api.route("/profile", methods=["GET", "PUT"])
@login_required
def profile_api():
    db = get_db()
    if request.method == "PUT":
        values, errors = validate_profile(json_body(), g.user)
        if errors:
            return jsonify(errors=errors), 400
        store_profile(db, g.user, values)
        return jsonify(values)
    return jsonify(profile_values(db.get(UserProfile, g.user.id), g.user))


def selected_method():
    method = request.args.get("method", "hybrid")
    if method not in METHODS:
        abort(400)
    return method


@bp.get("/recommendations")
def recommendations():
    db = get_db()
    method = selected_method()
    user_id = g.user.id if g.user else None
    ranked, context = recommendation_page(db, user_id, method)
    log_recommendations(db, user_id, ranked)
    return render_template(
        "recommendations.html", active="recommendations", title="为你推荐",
        ranked=ranked, method=method, recommendation=context,
    )


@bp.get("/recommendations/demo")
def recommendation_demo():
    method = selected_method()
    rows = {row.id: row for row in get_db().scalars(catalog_statement().order_by(Playlist.id))}
    catalog = [CatalogItem.from_playlist(row) for row in rows.values()]
    path = current_app.config["DEMO_SNAPSHOT"]
    if path:
        try:
            source = json.loads(path.read_bytes())
            if source["synthetic"] is not True or (
                catalog_fingerprint(CatalogItem(**item) for item in source["catalog"]) != catalog_fingerprint(catalog)
            ):
                abort(503)
            ratings = {int(user): scores for user, scores in source["ratings"].items()}
        except (OSError, ValueError, KeyError, TypeError):
            abort(503)
    else:
        ratings = synthetic_ratings(catalog)
    engine = RecommendationEngine(catalog, ratings)
    results = engine.rank(1, method)
    ranked = [(rows[result.item_id], result) for result in results]
    return render_template(
        "recommendations.html", active="recommendations", title="模拟演示", demo=True,
        ranked=ranked, method=method,
        recommendation={"rated_count": len(engine.by_user.get(1, {})), "catalog_size": len(catalog)},
    )


@api.get("/recommendations")
def recommendation_api():
    db = get_db()
    method = selected_method()
    user_id = g.user.id if g.user else None
    ranked, context = recommendation_page(db, user_id, method)
    return jsonify(
        method=method, **context,
        results=[
            {
                **asdict(result), "rank": rank, "playlist": playlist_json(item),
                "fallback": result.method != method,
            }
            for rank, (item, result) in enumerate(ranked, 1)
        ],
        fragment=render_template("fragments/recommendations.html", ranked=ranked, method=method, recommendation=context),
    )


@api.post("/recommendations")
@login_required
def recommendation_refresh():
    db = get_db()
    method = json_body().get("method", "hybrid")
    if not isinstance(method, str) or method not in METHODS:
        abort(400)
    ranked, context = recommendation_page(db, g.user.id, method)
    log_recommendations(db, g.user.id, ranked)
    return jsonify(
        **context, count=len(ranked),
        fragment=render_template("fragments/recommendations.html", ranked=ranked, method=method, recommendation=context),
    )


def evaluation_reports(mode, items):
    fingerprint = catalog_fingerprint(CatalogItem.from_playlist(item) for item in items)
    reports, stale = {}, False
    for synthetic, key in ((False, "FROZEN_OBSERVED_EVALUATION"), (True, "FROZEN_EVALUATION")):
        if current_app.config["HOSTED"]:
            report = current_app.config.get(key)
        else:
            try:
                report = json.loads(report_path(mode, synthetic).read_bytes())
            except (OSError, ValueError):
                continue
        if matching_report(report, fingerprint) and report.get("synthetic") is synthetic:
            reports[synthetic] = report
        elif report is not None:
            stale = True
    real = reports.get(False)
    selected = real if real and real["test_users"] else reports.get(True, real)
    return selected, real, stale


def analytics_data(db, user_id, mode):
    items = db.scalars(catalog_statement()).all()
    categories = Counter()
    bins = ["0–25", "26–50", "51–100", "101–200", "201+"]
    size_values = dict.fromkeys(bins, 0)
    for item in items:
        categories.update(sorted(set((*item.tags, item.category)) - {None}))
        if item.track_count is not None:
            index = sum(item.track_count > cutoff for cutoff in (25, 50, 100, 200))
            size_values[bins[index]] += 1
    hot = sorted((item for item in items if item.play_count is not None), key=lambda item: (-item.play_count, item.id))[:8]
    ratings = dict(db.execute(
        select(UserRating.stars, func.count())
        .join(Playlist, Playlist.id == UserRating.playlist_id)
        .join(User, User.id == UserRating.user_id)
        .where(Playlist.dataset_kind == dataset_kind(), User.is_demo.is_(False))
        .group_by(UserRating.stars),
    ).all())
    words = Counter()
    if user_id:
        words.update(canonical(word) for word in db.scalars(
            select(SearchHistory.keyword).where(SearchHistory.user_id == user_id).order_by(SearchHistory.id.desc()).limit(200)
        ))
    report, observed, stale = evaluation_reports(mode, items)
    scores = []
    if report:
        scores = [
            (EVAL_METHODS[method], round(result["ndcg"], 4)) for method, result in report["ranking"].items()
            if method in METHODS and result["ndcg"] is not None
        ]
    # 子查询先按曲目去重，跨歌单出现的同一首歌只统计一次。
    song_ids = select(PlaylistSong.song_id).join(Playlist).where(Playlist.dataset_kind == dataset_kind()).distinct()
    in_catalog = SongComment.song_id.in_(song_ids)
    comment_count, covered_songs = db.execute(
        select(func.count(), func.count(func.distinct(SongComment.song_id))).where(in_catalog)
    ).one()
    song_count = db.scalar(select(func.count()).select_from(song_ids.subquery()))
    comment_terms = Counter()
    sample_count = 0
    for body in db.scalars(select(SongComment.body).where(in_catalog)
                           .order_by(SongComment.published_at.desc(), SongComment.id.desc()).limit(2000)):
        sample_count += 1
        comment_terms.update(term for term in COMMENT_TERMS if term in body)
    latest = db.scalar(select(CollectionRun).where(CollectionRun.status == "complete").order_by(CollectionRun.id.desc()).limit(1))
    return {
        "playlist_count": len(items), "comment_count": comment_count, "rating_count": sum(ratings.values()),
        "comment_terms": comment_terms.most_common(8),
        "comment_sample_count": sample_count,
        "comment_song_count": covered_songs, "song_count": song_count,
        "source": latest.source if latest else None,
        "charts": [
            {"key": "tags", "title": "分类与标签", "unit": "份歌单", "rows": categories.most_common(8), "empty": "导入带标签的歌单后可查看分布。"},
            {"key": "hot", "title": "热门歌单", "unit": "次播放", "rows": [(p.name, p.play_count) for p in hot], "empty": "暂无有播放量记录的歌单。"},
            {"key": "sizes", "title": "曲目数量分布", "unit": "份歌单", "rows": list(size_values.items()) if any(size_values.values()) else [], "empty": "暂无曲目数量记录。"},
            {"key": "stars", "title": "本站评分分布", "unit": "条评分", "rows": [(f"{stars} 星", ratings.get(stars, 0)) for stars in range(1, 6)] if ratings else [], "empty": "评分后这里会显示星级分布。"},
            {"key": "search", "title": "我的搜索热词", "unit": "次搜索", "rows": words.most_common(8), "empty": "登录并提交搜索后，可在这里查看自己的搜索记录。"},
            {"key": "evaluation", "title": "算法排序比较", "unit": "NDCG@10", "rows": scores, "empty": "运行离线评价并取得有效测试结果后，将显示算法比较。"},
        ],
        "evaluation": report,
        "observed_evaluation": observed, "evaluation_stale": stale,
    }


@bp.get("/analytics")
def analytics():
    data = analytics_data(get_db(), g.user.id if g.user else None, current_app.config["MODE"])
    return render_template(
        "analytics.html", title="数据分析", active="analytics", data=data, eval_methods=EVAL_METHODS,
        examples=comment_examples(get_db()) if data["comment_count"] else [],
    )


@api.get("/analytics/summary")
def analytics_api():
    return jsonify(analytics_data(get_db(), g.user.id if g.user else None, current_app.config["MODE"]))
