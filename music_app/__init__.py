import os
from pathlib import Path
import secrets

from flask import Flask, g, jsonify, render_template, request, send_from_directory, session
from sqlalchemy.engine import URL
from sqlalchemy.exc import SQLAlchemyError
from werkzeug.exceptions import HTTPException

from .db import DatabaseUnavailable, close_db, database_status, portable_config, setup_database


def local_secret(instance: Path) -> str:
    path = instance / "secret-key"
    try:
        with path.open("x", encoding="ascii") as file:
            file.write(secrets.token_urlsafe(48))
    except FileExistsError:
        pass
    return path.read_text(encoding="ascii").strip()


def create_app(test_config=None) -> Flask:
    from . import auth, cli, web

    app = Flask(__name__, instance_relative_config=True)
    instance = Path(app.instance_path)
    mode = "preview".casefold()
    app.config.from_mapping(
        MODE=mode,
        HOSTED=False,
        DATABASE_URL=None,
        DATABASE_SSL_CA=None,
        SECRET_KEY=None,
        SESSION_COOKIE_HTTPONLY=True,
        SESSION_COOKIE_SAMESITE="Lax",
        SESSION_COOKIE_SECURE=False,
        MAX_CONTENT_LENGTH=32 * 1024,
        LOGIN_ATTEMPT_LIMIT=5,
        LOGIN_WINDOW_SECONDS=300,
        EVALUATION_DIR=instance / "evaluation",
        DEMO_SNAPSHOT=None,
    )
    if test_config:
        app.config.update(test_config)
    mode = app.config["MODE"]
    if mode not in {"mysql", "demo", "preview"}:
        raise ValueError("MUSIC_APP_MODE 必须是 mysql、demo 或 preview。")
    if app.config["HOSTED"]:
        if mode != "mysql" or not app.config["DATABASE_URL"] or not app.config["SECRET_KEY"]:
            raise ValueError("云端运行需要配置会话密钥和 MySQL 连接。")
        app.config["SESSION_COOKIE_SECURE"] = True
    else:
        instance.mkdir(parents=True, exist_ok=True)
        if not app.config["SECRET_KEY"]:
            app.config["SECRET_KEY"] = local_secret(instance)
    if mode != "mysql" and not app.config["DATABASE_URL"]:
        app.config["DATABASE_URL"] = URL.create("sqlite+pysqlite", database=str(instance / f"{mode}.sqlite3"))
    elif mode == "mysql" and not app.config["DATABASE_URL"] and "DATABASE_URL" not in (test_config or {}):
        app.config["DATABASE_URL"], _ = portable_config()

    if mode == "mysql" and not app.testing:
        raise RuntimeError("UI 副本只允许使用本地 SQLite。")
    app.config["TEMPLATES_AUTO_RELOAD"] = True
    setup_database(app)
    app.teardown_appcontext(close_db)
    app.register_blueprint(auth.bp)
    app.register_blueprint(web.bp)
    app.register_blueprint(web.api)
    cli.register(app)

    @app.get("/health")
    def health():
        ok, state = database_status()
        return jsonify(status="ok" if ok else "degraded", database=state, mode=mode), 200 if ok else 503

    @app.get("/favicon.ico")
    def favicon():
        return send_from_directory(app.static_folder, "favicon.ico")

    @app.context_processor
    def common_context():
        return {
            "app_mode": mode,
            "csrf_token": auth.csrf_token,
            "user": g.get("user"),
        }

    @app.after_request
    def headers(response):
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Referrer-Policy"] = "no-referrer"
        if app.config["HOSTED"]:
            response.headers["Strict-Transport-Security"] = "max-age=31536000"
        response.headers["Content-Security-Policy"] = (
            "default-src 'self'; img-src 'self' https: data:; "
            "style-src 'self' 'unsafe-inline'; script-src 'self'; "
            "connect-src 'self'; base-uri 'self'; frame-ancestors 'none'; form-action 'self'"
        )
        if request.endpoint == "favicon" or (
                request.endpoint == "static" and request.path.startswith(("/static/covers/", "/static/vendor/"))):
            # 只有公开且变动很少的资源可缓存，登录态页面和 API 始终不落浏览器缓存。
            if response.status_code in (200, 304):
                response.headers["Cache-Control"] = "public, max-age=86400"
        elif request.endpoint != "static":
            response.headers["Cache-Control"] = "no-store"
        return response

    @app.errorhandler(DatabaseUnavailable)
    @app.errorhandler(SQLAlchemyError)
    def database_error(error):
        if "db" in g:
            try:
                g.db.rollback()
            except SQLAlchemyError:
                app.logger.warning("Failed to roll back the unavailable database session")
        app.logger.warning("Database request failed: %s", type(error).__name__)
        message = "暂时无法读取数据，请检查数据库连接及初始化状态后重试。"
        if request.path.startswith("/api/"):
            return jsonify(error=message), 503
        return render_template("error.html", title="数据库暂不可用", message=message, code=503), 503

    @app.errorhandler(HTTPException)
    def http_error(error):
        messages = {
            400: "请求内容不正确，请检查输入后重试。",
            401: "请先登录后继续。",
            403: "当前请求已失效，请刷新页面后重试。",
            404: "这个页面或歌单已经找不到了。",
            405: "当前页面不支持此操作。",
            413: "提交的数据过大，请缩短内容后重试。",
            415: "请使用正确的数据格式。",
        }
        message = messages.get(error.code, "暂时无法完成请求，请稍后重试。")
        if request.path.startswith("/api/"):
            return jsonify(error=message), error.code
        return render_template("error.html", title=error.name, message=message, code=error.code), error.code

    return app
