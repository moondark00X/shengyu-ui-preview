"""Exercise the complete application with a local Edge session and isolated data."""

import argparse
import asyncio
from getpass import getpass
import json
from pathlib import Path
import re
import secrets
from tempfile import TemporaryDirectory
from threading import Thread
from urllib.parse import urlsplit
from urllib.request import getproxies

from playwright.async_api import async_playwright, expect
from sqlalchemy import delete, func, select
from sqlalchemy.engine import URL
from werkzeug.serving import WSGIRequestHandler, make_server

from music_app import create_app
from music_app.__main__ import portable_mysql
from music_app.db import get_db, init_schema
from music_app.ingest import ingest_dataset, read_dataset
from music_app.models import Playlist, RatingEvent, User, UserRating


ROOT = Path(__file__).resolve().parents[1]
FEATURED = "18516805934"
COMMENT_COUNT = len(read_dataset(ROOT / "data" / "netease_final.json")["comments"])


class QuietHandler(WSGIRequestHandler):
    def log_request(self, code="-", size="-"):
        if str(code).startswith("5"):
            super().log_request(code, size)


def public_browser_proxy():
    address = getproxies().get("https")
    return {"server": address} if address else None


async def check_persisted_rating(base, username, password, *, direct=False):
    async with async_playwright() as playwright:
        browser = await playwright.chromium.launch(
            channel="msedge", headless=True, proxy=None if direct else public_browser_proxy(),
            args=["--no-proxy-server"] if direct else None,
        )
        page = await browser.new_page()
        await page.goto(base + "/my-ratings")
        await page.get_by_label("用户名").fill(username)
        await page.get_by_label("密码", exact=True).fill(password)
        await page.get_by_role("button", name="登录", exact=True).click()
        await expect(page.get_by_role("heading", name="我的评分")).to_be_visible()
        await expect(page.locator("[data-rating-form] input[value='5']")).to_be_checked()
        await browser.close()


async def check_stars(form, amount):
    for index in range(5):
        await expect(form.locator(".star-option").nth(index)).to_have_css(
            "color", "rgb(217, 187, 142)" if index < amount else "rgb(89, 103, 127)"
        )


async def test_pages(base, output, username, password, *, external=False, direct=False, expected_counts=(47, COMMENT_COUNT)):
    issues = []
    async with async_playwright() as playwright:
        browser = await playwright.chromium.launch(
            channel="msedge", headless=True, timeout=20000,
            proxy=public_browser_proxy() if external and not direct else None,
            args=["--no-proxy-server"] if direct else None,
        )
        context = await browser.new_context(viewport={"width": 1440, "height": 960}, locale="zh-CN")
        page = await context.new_page()
        page.on("pageerror", lambda error: issues.append(str(error)))
        health = await page.goto(base + "/health")
        assert health.ok and (await health.json())["database"] == "ready"
        if external:
            assert (await health.json())["mode"] == "mysql"
        await page.goto(base, wait_until="domcontentloaded")
        await expect(page.locator("#discover-title")).to_contain_text("今天，想听点")
        brand = page.get_by_role("link", name="声屿首页")
        await expect(brand).to_have_attribute("href", "/")
        await brand.locator("img").evaluate("(image) => image.decode()")
        await page.locator(".feature-card img").evaluate("(image) => image.decode()")
        await page.screenshot(path=str(output / "discover-desktop.png"), animations="disabled")

        search = page.get_by_role("searchbox", name="搜索歌曲、歌手、歌单、标签或创建者")
        await page.keyboard.press("Tab")
        assert await page.evaluate("document.activeElement.classList.contains('skip-link')")

        featured_url = await page.locator(".feature-card").get_attribute("href")
        await page.get_by_role("navigation", name="歌单分页").get_by_role("link", name="下一页").click()
        await expect(page).to_have_url(re.compile(r"[?&]page=2"))
        await expect(page.locator("[data-discovery-hero]")).to_be_visible()
        await expect(page.locator(".feature-card")).to_have_attribute("href", featured_url)
        await page.reload(wait_until="domcontentloaded")
        await expect(page.locator("[data-discovery-hero]")).to_be_visible()
        await expect(page.locator(".feature-card")).to_have_attribute("href", featured_url)
        await page.goto(base, wait_until="domcontentloaded")
        assert await page.locator(".feature-card").get_attribute("href") != featured_url

        await search.fill("aespa")
        await expect(page.locator(".song-search-link").first).to_be_visible()
        first_song = await page.locator(".song-search-info strong").first.text_content()
        await page.get_by_role("navigation", name="歌曲分页").get_by_role("link", name="下一页").click()
        await expect(page).to_have_url(re.compile(r"[?&]song_page=2"))
        await expect(page.locator(".song-search-info strong").first).not_to_have_text(first_song)
        await search.fill("水星记 郭顶")
        match = page.locator('.song-search-link[href$="#track-441491828"]')
        await expect(match).to_contain_text("水星记")
        await expect(match).to_contain_text("郭顶")
        await expect(page.locator(".discovery-marquee")).to_be_hidden()
        await page.evaluate("window.scrollTo({top: 0, behavior: 'instant'})")
        await page.screenshot(path=str(output / "song-search-desktop.png"), animations="disabled")
        await page.set_viewport_size({"width": 390, "height": 844})
        await page.wait_for_function("() => document.documentElement.scrollWidth <= innerWidth + 1")
        logo_box, search_box = await brand.bounding_box(), await search.bounding_box()
        assert logo_box["y"] + logo_box["height"] <= search_box["y"]
        await page.screenshot(path=str(output / "song-search-mobile.png"), animations="disabled")
        await page.set_viewport_size({"width": 1440, "height": 960})
        await match.click()
        await expect(page.locator("#track-441491828")).to_be_in_viewport()
        await page.goto(base, wait_until="domcontentloaded")

        async def reorder_requests(route):
            if "q=%E7%88%B5%E5%A3%AB" in route.request.url:
                await asyncio.sleep(0.75)
            try:
                await route.continue_()
            except Exception:
                if not route.request.failure:
                    raise

        await page.route("**/api/playlists?*", reorder_requests)
        await search.fill("爵士")
        await page.wait_for_timeout(310)
        await search.fill("民谣")
        await expect(page.locator(".section-meta").first).to_contain_text("民谣")
        await page.wait_for_timeout(900)
        await expect(page.locator(".section-meta").first).to_contain_text("民谣")
        assert "q=" in page.url
        first_card = page.locator(".playlist-card").first
        await first_card.click()
        await page.wait_for_url("**/playlists/*")
        await page.go_back()
        await expect(search).to_have_value("民谣")
        await page.unroute("**/api/playlists?*", reorder_requests)
        # 250 ms 防抖结束前直接点击筛选，搜索词必须保留。
        await page.goto(base + "/")
        await search.fill("民谣")
        await page.locator(".filter-list .chip", has_text="爵士").click()
        await expect(page.locator(".empty-state")).to_be_visible()
        await expect(search).to_have_value("民谣")
        assert "q=" in page.url and "tag=" in page.url
        await page.locator(".topbar [data-login-return]").click()
        await expect(page).to_have_title("登录 · 声屿")
        destination = await page.locator("input[name=next]").input_value()
        assert "q=" in destination and "tag=" in destination

        await page.goto(base + "/auth/register")
        await expect(page).to_have_title("注册 · 声屿")
        await page.get_by_label("用户名").fill(username)
        await page.get_by_label("密码", exact=True).fill(password)
        async with page.expect_response(lambda response: response.url == base + "/auth/register" and response.request.method == "POST") as registration:
            await page.get_by_role("button", name="创建账户").click()
        response = await registration.value
        assert response.status == 303, ("registration", response.status)
        await page.wait_for_url(base + "/preferences", wait_until="domcontentloaded")
        await expect(page.get_by_role("heading", name="音乐偏好")).to_be_visible()
        await page.get_by_label("显示名称").fill("音乐爱好者")
        await page.locator(".choice-chip").filter(has_text="轻音乐").click()
        await page.locator(".choice-chip").filter(has_text="放松").click()
        await page.get_by_role("button", name="保存偏好").click()
        await expect(page.locator(".recommendation-heading h1")).to_contain_text("为你，")
        await expect(page.locator('a[href*="/recommendations/demo"]')).to_have_count(0)
        await expect(page.locator(".recommendation-reason").first).to_contain_text("符合你的音乐偏好")
        await expect(page.locator(".recommendation-facts").first).to_contain_text("PLAY")
        await expect(page.locator(".ranking-group").first).to_contain_text("组内")
        await page.locator(".recommendation-explanation summary").first.click()
        await expect(page.get_by_text("排序分", exact=True).first).to_be_visible()
        await page.screenshot(path=str(output / "recommendations-desktop.png"), animations="disabled")

        await page.goto(base + f"/playlists/{FEATURED}")
        rating = page.locator("[data-rating-form]")
        await rating.locator(".star-option").nth(3).hover()
        await check_stars(rating, 4)
        await page.mouse.move(0, 0)
        await check_stars(rating, 0)
        await page.locator('.star-option:has(input[value="4"])').click()
        await check_stars(rating, 4)
        await expect(rating.locator("[data-rating-status]")).to_contain_text("待保存")
        await rating.locator(".star-option").nth(1).hover()
        await check_stars(rating, 2)
        await page.mouse.move(0, 0)
        await check_stars(rating, 4)
        await rating.locator('input[name="stars"][value="4"]').focus()
        await page.keyboard.press("ArrowRight")
        await expect(rating.locator('input[name="stars"][value="5"]')).to_be_checked()
        await check_stars(rating, 5)
        await page.keyboard.press("ArrowLeft")
        await check_stars(rating, 4)

        async def reject_rating(route):
            await route.fulfill(status=503, json={"error": "数据库暂不可用，请重试。"})

        await page.route("**/api/ratings/*", reject_rating)
        await rating.get_by_role("button", name="保存评分").click()
        await expect(rating.locator("[data-rating-status]")).to_contain_text("数据库暂不可用")
        await expect(rating.locator('input[name="stars"][value="4"]')).to_be_checked()
        await page.unroute("**/api/ratings/*", reject_rating)
        await rating.get_by_role("button", name="保存评分").click()
        await expect(rating.locator("[data-rating-status]")).to_have_text("已保存 4 星")
        await page.screenshot(path=str(output / "playlist-desktop.png"), animations="disabled")
        await rating.get_by_role("link", name="查看更新后的推荐").click()
        await page.wait_for_url(base + "/recommendations", wait_until="domcontentloaded")
        await expect(page.locator(".recommendation-count")).to_contain_text("已评 1 份")
        assert not await page.locator(f'.recommendation-row a[href="/playlists/{FEATURED}"]').count()
        await page.locator("[data-refresh-recommendations]").click()
        await expect(page.locator("[data-recommendation-status]")).to_contain_text("推荐已更新")
        await page.get_by_role("link", name="我的评分").click()
        # 等待 defer 脚本绑定，避免把浏览器原生表单回退当成异步 API 的测试。
        await page.wait_for_url(base + "/my-ratings", wait_until="domcontentloaded")
        await expect(page.locator("[data-rating-form] input[value='4']")).to_be_checked()
        await check_stars(rating, 4)
        await page.locator('.star-option:has(input[value="5"])').click()
        async with page.expect_response(lambda r: r.request.method == "PUT" and "/api/ratings/" in r.url) as changed:
            await page.get_by_role("button", name="保存评分").click()
        assert (await changed.value).status == 200
        await expect(page.locator("[data-rating-status]")).to_have_text("已保存 5 星")
        await expect(page.locator(".rating-card")).to_have_class(re.compile(r"\brating-5\b"))
        await expect(page.locator("[data-rating-note]")).to_contain_text("5 STAR")
        await check_stars(rating, 5)

        touch = await browser.new_context(
            storage_state=await context.storage_state(), has_touch=True, is_mobile=True,
            viewport={"width": 390, "height": 844},
        )
        phone = await touch.new_page()
        await phone.goto(base + "/playlists/13432605645")
        mobile_form = phone.locator("[data-rating-form]")
        for score in (4, 2):
            await mobile_form.locator(".star-option").nth(score - 1).tap()
            await check_stars(mobile_form, score)
        await touch.close()

        await page.goto(base)
        await search.fill("爵士")
        async with page.expect_response("**/api/search-history") as history_response:
            await search.press("Enter")
        assert (await history_response.value).status == 204
        await page.goto(base + "/analytics")
        await page.locator('[data-chart="tags"] canvas').first.wait_for()
        await page.locator('[data-chart="hot"] canvas').first.wait_for()
        await expect(page.get_by_text(f"模拟评分实验 · {expected_counts[0]} 份歌单 · 仅验证评价流程")).to_be_visible()
        summary = await page.evaluate("async () => (await fetch('/api/analytics/summary')).json()")
        assert len(summary["charts"]) == 6 and all(chart["rows"] for chart in summary["charts"])
        for chart in summary["charts"]:
            box = page.locator('[data-chart="' + chart["key"] + '"]')
            await box.scroll_into_view_if_needed()
            await box.locator("canvas").first.wait_for()
        assert (summary["playlist_count"], summary["comment_count"]) == expected_counts
        assert summary["rating_count"] >= 1 if external else summary["rating_count"] == 1
        assert summary["comment_terms"]
        await page.evaluate("window.scrollTo(0, 0)")
        await page.screenshot(path=str(output / "analytics-desktop.png"), animations="disabled")
        await page.get_by_role("link", name="水星记", exact=True).click()
        discussion = page.locator("#comments-441491828")
        await expect(discussion).to_be_in_viewport()
        await expect(discussion.locator(".song-comment:visible")).to_have_count(6)
        await expect(discussion.locator(".track-preview")).to_be_hidden()
        await expect(discussion.locator(".comment-feed > .song-comment + .song-comment")).to_have_count(5)
        await discussion.screenshot(path=str(output / "comments.png"))
        await discussion.get_by_role("button", name="收起短评").click()
        await expect(discussion.locator("summary")).to_be_focused()
        await expect(discussion.locator(".track-preview")).to_be_visible()
        await page.get_by_label("短评预览").uncheck()
        await expect(discussion.locator(".track-preview")).to_be_hidden()
        await page.get_by_label("短评预览").check()
        await discussion.locator("summary").press("Enter")
        await expect(discussion.locator(".song-comment:visible")).to_have_count(6)
        await page.set_viewport_size({"width": 320, "height": 800})
        await page.wait_for_function("() => document.documentElement.scrollWidth <= innerWidth + 1")
        await discussion.screenshot(path=str(output / "comments-mobile.png"))
        await page.goto(base + "/playlists/26467411")
        await expect(page.locator(".track-list li")).to_have_count(44)
        await expect(page.locator(".track-position").last).to_have_text("44")

        for route in ("/", f"/playlists/{FEATURED}", "/recommendations", "/analytics", "/preferences"):
            await page.set_viewport_size({"width": 1440, "height": 900})
            navigation = await page.goto(base + route, wait_until="domcontentloaded")
            assert navigation and navigation.ok, (route, navigation and navigation.status, await page.title())
            await expect(page.locator("main")).to_be_visible()
            await brand.locator("img").evaluate("(image) => image.decode()")
            for width in (1440, 1024, 768, 390, 320):
                await page.set_viewport_size({"width": width, "height": 900})
                await page.wait_for_function("() => document.documentElement.scrollWidth <= innerWidth + 1", timeout=4000)
                await expect(brand).to_be_in_viewport(ratio=1)
        await page.set_viewport_size({"width": 390, "height": 844})
        await page.emulate_media(reduced_motion="reduce")
        await page.goto(base, wait_until="domcontentloaded")
        await page.locator(".feature-card img").evaluate("(image) => image.decode()")
        assert await page.locator(".feature-card img").evaluate(
            "(image) => parseFloat(getComputedStyle(image).transitionDuration) < 0.02"
        )
        await page.screenshot(path=str(output / "discover-mobile.png"), animations="disabled")
        await page.get_by_role("button", name="退出登录").click()
        await page.wait_for_url(base + "/")
        await page.goto(base + "/my-ratings")
        await expect(page).to_have_url(re.compile(r"/auth/login\?next="))
        await page.get_by_label("用户名").fill(username)
        await page.get_by_label("密码", exact=True).fill(password)
        await page.get_by_role("button", name="登录", exact=True).click()
        await expect(page.get_by_role("heading", name="我的评分")).to_be_visible()
        await expect(page.locator("[data-rating-form] input[value='5']")).to_be_checked()
        if external:
            cookie = next(item for item in await context.cookies() if item["name"] == "session")
            assert cookie["secure"] and cookie["httpOnly"]
        assert not issues, issues
        result = {
            "browser": browser.version,
            "checked_widths": [1440, 1024, 768, 390, 320],
            "checked_responsive_routes": 5,
            "loaded_charts": len(summary["charts"]),
            "star_inputs": ["mouse", "keyboard", "emulated touch"],
            "tracks_in_26467411": 44, "comments_in_441491828": 6, "demo_link_on_recommendations": False,
            "javascript_errors": issues,
        }
        await browser.close()
        return result


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--mysql", action="store_true", help="Use this project's isolated music_gallery_test database")
    parser.add_argument("--url", help="Run against an HTTPS acceptance deployment using a fresh test account")
    parser.add_argument("--username", help="Name a dedicated test account and enter its password interactively")
    parser.add_argument("--check-persisted", action="store_true", help="Sign in to that test account and check its saved five-star rating")
    parser.add_argument("--direct", action="store_true", help="Disable the network proxy for an HTTPS acceptance check")
    parser.add_argument("--expected-playlists", type=int, default=47)
    parser.add_argument("--expected-comments", type=int, default=COMMENT_COUNT)
    parser.add_argument("--output", type=Path, default=ROOT / "artifacts" / "browser")
    args = parser.parse_args()
    if args.url:
        url = urlsplit(args.url)
        if args.mysql or url.scheme != "https" or not url.hostname or url.username or url.password or url.path not in ("", "/") or url.query or url.fragment:
            parser.error("--url requires an HTTPS origin without credentials, path or query, and excludes --mysql.")
        if args.output == ROOT / "artifacts" / "browser":
            args.output = ROOT / "artifacts" / "midterm-cloud"
    if (args.username and not args.url) or (args.check_persisted and not args.username):
        parser.error("--username requires --url; --check-persisted also requires --username.")
    if args.direct and not args.url:
        parser.error("--direct requires --url.")
    args.output.mkdir(parents=True, exist_ok=True)
    username = args.username or ("edgecheck_" + secrets.token_hex(5))
    password = getpass("Test account password: ") if args.username else secrets.token_urlsafe(18)
    if args.url:
        expect.set_options(timeout=12000)
        base = args.url.rstrip("/")
        if args.check_persisted:
            asyncio.run(check_persisted_rating(base, username, password, direct=args.direct))
            result = {"url": base, "test_account": username, "rating_persisted": True}
            (args.output / "persistence.json").write_text(json.dumps(result, indent=2), encoding="utf-8")
            print(json.dumps(result))
            return
        result = asyncio.run(test_pages(
            base, args.output, username, password, external=True, direct=args.direct,
            expected_counts=(args.expected_playlists, args.expected_comments),
        ))
        result.update(url=base, database_mode="mysql", test_account=username)
        (args.output / "report.json").write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
        print(json.dumps(result, ensure_ascii=False))
        return
    with TemporaryDirectory() as work:
        folder = Path(work)
        if args.mysql:
            url, _ = portable_mysql()
            url = url.set(database="music_gallery_test")
            mode = "mysql"
        else:
            url = URL.create("sqlite+pysqlite", database=str(folder / "browser.sqlite3"))
            mode = "preview"
        app = create_app({
            "TESTING": True, "MODE": mode, "SECRET_KEY": secrets.token_urlsafe(48),
            "DATABASE_URL": url, "EVALUATION_DIR": folder / "evaluation",
        })
        with app.app_context():
            init_schema()
            ingest_dataset(get_db(), read_dataset(ROOT / "data" / "netease_final.json"), "real")
        evaluation = app.test_cli_runner().invoke(args=["evaluate", "--synthetic"])
        if evaluation.exit_code:
            raise evaluation.exception
        server = make_server("127.0.0.1", 0, app, threaded=True, request_handler=QuietHandler)
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            report = asyncio.run(test_pages(f"http://127.0.0.1:{server.server_port}", args.output, username, password))
            with app.app_context():
                db = get_db()
                user = db.scalar(select(User).where(User.username_key == username))
                assert db.get(UserRating, (user.id, FEATURED)).stars == 5
                assert db.scalar(select(func.count()).select_from(RatingEvent).where(RatingEvent.user_id == user.id)) == 2
                report["playlist_count"] = db.scalar(select(func.count()).select_from(Playlist))
                report["database_mode"] = mode
            (args.output / "report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
            print(json.dumps(report, ensure_ascii=False))
        finally:
            server.shutdown()
            server.server_close()
            thread.join(timeout=4)
            with app.app_context():
                db = get_db()
                db.execute(delete(User).where(User.username_key == username))
                db.commit()
            app.extensions["music_engine"].dispose()


if __name__ == "__main__":
    main()
