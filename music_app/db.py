import json
from pathlib import Path

from flask import current_app, g
from sqlalchemy import create_engine, event, text
from sqlalchemy.engine import URL, make_url
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session
from sqlalchemy.pool import NullPool

from .models import Base, LoginThrottle, Playlist


class DatabaseUnavailable(RuntimeError):
    pass


def portable_config():
    folder = Path(__file__).resolve().parent.parent / ".local" / "mysql"
    path = folder / "connection.json"
    if not path.is_file():
        return None, folder
    settings = json.loads(path.read_text(encoding="utf-8"))
    return URL.create(
        "mysql+pymysql", username=settings["username"], password=settings["password"],
        host="127.0.0.1", port=settings["port"], database=settings["database"],
    ), folder


def setup_database(app) -> None:
    address = app.config["DATABASE_URL"]
    if not address:
        app.extensions["music_engine"] = None
        return
    url = make_url(address)
    mode = app.config["MODE"]
    if mode in {"demo", "preview"} and url.get_backend_name() != "sqlite":
        raise ValueError("预览环境应使用独立的 SQLite 文件。")
    if mode == "mysql" and url.drivername != "mysql+pymysql":
        raise ValueError("MySQL 连接须使用 mysql+pymysql 驱动。")
    connect_args = (
        {"timeout": 8}
        if url.get_backend_name() == "sqlite"
        else {"connect_timeout": 4, "read_timeout": 8, "write_timeout": 8, "charset": "utf8mb4"}
    )
    if url.get_backend_name() == "mysql" and app.config["DATABASE_SSL_CA"]:
        import ssl

        connect_args["ssl"] = ssl.create_default_context(cafile=app.config["DATABASE_SSL_CA"])
    if app.config["HOSTED"]:
        # Railway 空闲时允许应用和数据库休眠，归还会话时关闭实际连接。
        engine = create_engine(url, poolclass=NullPool, connect_args=connect_args)
    else:
        engine = create_engine(url, pool_pre_ping=True, connect_args=connect_args)
    if engine.dialect.name == "sqlite":
        @event.listens_for(engine, "connect")
        def enable_foreign_keys(connection, _):
            cursor = connection.cursor()
            cursor.execute("PRAGMA foreign_keys=ON")
            cursor.close()
    app.extensions["music_engine"] = engine


def get_engine():
    engine = current_app.extensions["music_engine"]
    if engine is None:
        raise DatabaseUnavailable("尚未配置 MySQL 连接。")
    return engine


def get_db() -> Session:
    if "db" not in g:
        g.db = Session(get_engine(), expire_on_commit=False)
    return g.db


def close_db(_error=None) -> None:
    db = g.pop("db", None)
    if db is not None:
        try:
            db.close()
        except SQLAlchemyError:
            current_app.logger.warning("Failed to close the unavailable database session")


def init_schema() -> None:
    Base.metadata.create_all(get_engine())


def database_status() -> tuple[bool, str]:
    try:
        with get_engine().connect() as connection:
            connection.execute(text("SELECT 1"))
            connection.execute(Playlist.__table__.select().limit(0))
            connection.execute(LoginThrottle.__table__.select().limit(0))
    except DatabaseUnavailable:
        return False, "unconfigured"
    except SQLAlchemyError:
        return False, "unavailable_or_uninitialized"
    return True, "ready"
