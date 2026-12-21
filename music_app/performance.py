"""进程内只缓存不带登录状态的曲目、歌单及公开评论。"""
from collections import OrderedDict
from hashlib import sha256
from pathlib import Path
from threading import Lock
from time import monotonic

from flask import g, request


class PublicCache:
    def __init__(self, ttl, capacity=64):
        self.ttl = ttl
        self.capacity = capacity
        self.data = OrderedDict()
        self.lock = Lock()
        self.stripes = [Lock() for _ in range(16)]

    def read(self, key, load):
        if not self.ttl:
            return load(), False
        # 同一歌单的悬停预取和实际点击共用一次查询。
        with self.stripes[hash(key) % len(self.stripes)]:
            with self.lock:
                entry = self.data.get(key)
                if entry and entry[0] > monotonic():
                    self.data.move_to_end(key)
                    return entry[1], True
            value = load()
            with self.lock:
                self.data[key] = (monotonic() + self.ttl, value)
                self.data.move_to_end(key)
                if len(self.data) > self.capacity:
                    self.data.popitem(last=False)
            return value, False


def setup_performance(app):
    app.extensions["playlist_cache"] = PublicCache(
        app.config.get("PUBLIC_CACHE_SECONDS", 300 if app.config["HOSTED"] else 0)
    )
    versions = {}
    if app.config["HOSTED"]:
        for name in ("app.js", "charts.js", "styles.css", "shengyu.svg", "apple-touch-icon.png"):
            versions[name] = sha256((Path(app.static_folder) / name).read_bytes()).hexdigest()[:12]

    @app.url_defaults
    def asset_version(endpoint, values):
        if endpoint == "static" and values.get("filename") in versions:
            values["v"] = versions[values["filename"]]

    @app.before_request
    def start():
        g.started = monotonic()

    @app.after_request
    def finish(response):
        if request.endpoint == "static":
            name = request.view_args["filename"]
            if name in versions and request.args.get("v") == versions[name] and response.status_code in (200, 304):
                response.headers["Cache-Control"] = "public, max-age=31536000, immutable"
        elif "started" in g:
            times = {"app": (monotonic() - g.started) * 1000}
            for key in ("connect", "sql", "catalog", "render"):
                if key + "_ms" in g:
                    times[key] = getattr(g, key + "_ms")
            response.headers["Server-Timing"] = ", ".join(f"{k};dur={v:.2f}" for k, v in times.items())
            if "cache_hit" in g:
                response.headers["X-Catalog-Cache"] = "hit" if g.cache_hit else "miss"
        return response
