from functools import wraps
import re
import secrets
from urllib.parse import urlsplit

from flask import Blueprint, abort, current_app, flash, g, redirect, render_template, request, session, url_for
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from werkzeug.security import check_password_hash, generate_password_hash

from .db import get_db
from .login_limit import claim_login, finish_login
from .models import User, UserRating
from .preferences import canonical


bp = Blueprint("auth", __name__, url_prefix="/auth")
USERNAME = re.compile(r"[\w.-]{3,24}", re.UNICODE)


def csrf_token():
    if "csrf" not in session:
        session["csrf"] = secrets.token_urlsafe(24)
    return session["csrf"]


@bp.before_app_request
def prepare_request():
    if request.method in ("POST", "PUT", "PATCH", "DELETE"):
        supplied = request.headers.get("X-CSRF-Token") or request.form.get("csrf_token")
        expected = session.get("csrf")
        if not supplied or not expected or not secrets.compare_digest(supplied.encode(), expected.encode()):
            abort(403)
    g.user = None
    user_id = session.get("user_id")
    if user_id is not None and request.endpoint == "web.playlist":
        # 个人评分和登录状态每次读库，不能混入公共缓存。
        row = get_db().execute(
            select(User, UserRating).outerjoin(
                UserRating, (UserRating.user_id == User.id) &
                (UserRating.playlist_id == request.view_args["item_id"])
            ).where(User.id == user_id)
        ).first()
        if row:
            g.user, g.rating = row
    elif user_id is not None and request.endpoint not in (
            "static", "favicon", "health", "auth.logout", "api.playlist_info", "api.song_comments"):
        g.user = get_db().get(User, user_id)


def login_required(view):
    @wraps(view)
    def protected(*args, **kwargs):
        if g.user is None:
            if request.blueprint == "api":
                abort(401)
            return redirect(url_for("auth.login", next=request.full_path if request.query_string else request.path))
        return view(*args, **kwargs)
    return protected


def safe_destination(value):
    if not value or len(value) > 2048 or not value.startswith("/") or value.startswith("//"):
        return None
    if "\\" in value or any(ord(ch) < 32 for ch in value):
        return None
    try:
        parts = urlsplit(value)
    except ValueError:
        return None
    return value if not parts.netloc and not parts.scheme else None


def sign_in(user):
    session.clear()
    session["user_id"] = user.id
    csrf_token()


@bp.route("/register", methods=["GET", "POST"])
def register():
    destination = safe_destination(request.values.get("next"))
    values, errors = {}, {}
    if request.method == "POST":
        username = request.form.get("username", "").strip()
        key = canonical(username)
        password = request.form.get("password", "")
        values["username"] = username[:24]
        if not USERNAME.fullmatch(username) or len(key) > 80 or key.startswith("demo_"):
            errors["username"] = "请输入 3–24 个汉字、字母、数字、点、下划线或短横线。"
        if not 8 <= len(password) <= 128:
            errors["password"] = "请输入 8–128 个字符的密码。"
        if not errors:
            db = get_db()
            hash_password = current_app.config.get("PASSWORD_HASHER", generate_password_hash)
            user = User(username_key=key, display_name=username, password_hash=hash_password(password))
            db.add(user)
            try:
                db.commit()
            except IntegrityError:
                db.rollback()
                errors["username"] = "这个用户名已被使用，请换一个。"
            else:
                sign_in(user)
                flash("账户已创建。", "success")
                return redirect(destination or url_for("web.preferences"), 303)
    return render_template(
        "auth.html", title="注册", register=True, values=values, errors=errors, destination=destination,
    ), 400 if errors else 200


@bp.route("/login", methods=["GET", "POST"])
def login():
    destination = safe_destination(request.values.get("next"))
    values, errors = {}, {}
    if request.method == "POST":
        username = request.form.get("username", "").strip()
        password = request.form.get("password", "")
        values["username"] = username[:24]
        normalized = canonical(username)
        user = None
        if USERNAME.fullmatch(username) and len(normalized) <= 80 and 8 <= len(password) <= 128:
            key, window = claim_login(normalized)
            if key is None:
                errors["password"] = "登录尝试过多，请稍后再试。"
                return (
                    render_template("auth.html", title="登录", register=False, values=values, errors=errors, destination=destination),
                    429, {"Retry-After": str(window)},
                )
            user = get_db().scalar(select(User).where(User.username_key == normalized))
        verify_password = current_app.config.get("PASSWORD_VERIFIER", check_password_hash)
        if user and not user.is_demo and verify_password(user.password_hash, password):
            finish_login(key, window)
            sign_in(user)
            return redirect(destination or url_for("web.discover"), 303)
        errors["password"] = "用户名或密码不匹配，请重试。"
    return render_template(
        "auth.html", title="登录", register=False, values=values, errors=errors, destination=destination,
    ), 400 if errors else 200


@bp.post("/logout")
def logout():
    session.clear()
    return redirect(url_for("web.discover"), 303)
