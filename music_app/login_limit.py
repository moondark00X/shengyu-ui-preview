"""Persist a bounded login-attempt budget across workers and restarts."""

from hashlib import sha256
from hmac import digest
from time import time

from flask import current_app
from sqlalchemy import case, delete, or_, update
from sqlalchemy.dialects.mysql import insert as mysql_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert

from .db import get_engine
from .models import LoginThrottle


def claim_login(username):
    table = LoginThrottle.__table__
    width = current_app.config["LOGIN_WINDOW_SECONDS"]
    now = int(time())
    window = now // width
    secret = current_app.secret_key
    if isinstance(secret, str):
        secret = secret.encode()
    key = digest(secret, username.encode(), sha256).hex()
    engine = get_engine()
    first = {"key": key, "window": window, "attempts": 0}
    if engine.dialect.name == "mysql":
        insert = mysql_insert(table).values(first).on_duplicate_key_update(key=table.c.key)
    else:
        insert = sqlite_insert(table).values(first).on_conflict_do_nothing(index_elements=[table.c.key])
    with engine.begin() as connection:
        connection.execute(insert)
        changed = connection.execute(
            update(table)
            .where(table.c.key == key, or_(table.c.window < window, table.c.attempts < current_app.config["LOGIN_ATTEMPT_LIMIT"]))
            .ordered_values(
                ("attempts", case((table.c.window == window, table.c.attempts + 1), else_=1)),
                ("window", window),
            )
        ).rowcount
    if changed and key.endswith("00"):
        with engine.begin() as connection:
            connection.execute(delete(table).where(table.c.window < window - 6))
    return (key, window) if changed else (None, (window + 1) * width - now)


def finish_login(key, window):
    table = LoginThrottle.__table__
    with get_engine().begin() as connection:
        connection.execute(
            update(table)
            .where(table.c.key == key, table.c.window == window, table.c.attempts > 0)
            .values(attempts=table.c.attempts - 1)
        )
