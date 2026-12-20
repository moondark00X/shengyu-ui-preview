from random import Random

from sqlalchemy import func, select

from .ingest import ingest_dataset
from .models import Playlist, User, UserRating
from .services import catalog_items


TITLES = [
    ("午后的蓝色留白", "轻音乐", "纯音乐", "放松"),
    ("下班以后慢慢走", "华语", "流行", "通勤"),
    ("路过山与海", "民谣", "旅行", "独立"),
    ("凌晨爵士电台", "爵士", "夜晚", "放松"),
    ("城市脉冲", "电子", "运动", "专注"),
    ("把音量调大", "摇滚", "运动", "振奋"),
    ("窗边的小奏鸣曲", "古典", "钢琴", "学习"),
    ("落雨时的独白", "独立", "民谣", "夜晚"),
    ("明天见，老朋友", "华语", "怀旧", "流行"),
    ("清晨第一班车", "流行", "通勤", "放松"),
    ("漫步在雾里", "纯音乐", "钢琴", "安静"),
    ("今晚不赶时间", "爵士", "R&B", "夜晚"),
    ("电路与星光", "电子", "纯音乐", "专注"),
    ("公路的尽头", "摇滚", "独立", "旅行"),
    ("灯下的一页书", "古典", "学习", "安静"),
    ("海边散步的人", "民谣", "旅行", "治愈"),
    ("夏天的旧磁带", "华语", "怀旧", "经典"),
    ("糖水一样的下午", "流行", "日语", "放松"),
    ("早起者的节拍", "电子", "运动", "振奋"),
    ("咖啡冷了再说", "爵士", "轻音乐", "放松"),
    ("夜里练习告别", "独立", "民谣", "夜晚"),
    ("室内的微风", "古典", "纯音乐", "安静"),
    ("跨过城市边缘", "摇滚", "独立", "通勤"),
    ("白云的行进速度", "轻音乐", "纯音乐", "专注"),
]


def sample_dataset():
    random = Random(81)
    playlists = []
    for index, (name, *tags) in enumerate(TITLES, 1):
        playlist_id = f"demo-{index:02}"
        playlists.append({
            "id": playlist_id, "name": name, "tags": tags, "category": tags[0],
            "creator": "示例歌单",
            "description": f"一份适合探索{tags[0]}的示例歌单，包含「{tags[1]}」和「{tags[2]}」标签。",
            "published_at": f"2026-01-{index:02}",
            "play_count": random.randint(1000, 150000),
            "subscribed_count": random.randint(20, 3000),
            "comment_count": random.randint(0, 250),
            "share_count": random.randint(0, 200),
            "songs": [
                {"id": f"{playlist_id}-song-{number}", "name": title, "artist": "示例曲目"}
                for number, title in enumerate(("序曲", "窗边", "慢慢走", "余音"), 1)
            ],
        })
    return {"schema_version": 1, "dataset_kind": "synthetic", "source": "本项目合成演示歌单", "playlists": playlists}


def synthetic_ratings(catalog, seed=57):
    random = Random(seed)
    items = sorted(catalog, key=lambda item: item.id)
    if not items:
        return {}
    matrix = {}
    for user in range(1, 25):
        favorite = set(items[(user * 7) % len(items)].features)
        favorite.update(items[(user * 7 + 1) % len(items)].features[:1])
        rows = {}
        # 给小型演示目录留出十份未评候选。期末目录仍为每人 22 条。
        for item in random.sample(items, min(22, max(1, len(items) - 10))):
            affinity = min(2, len(favorite.intersection(item.features)))
            stars = round(2.6 + 0.95 * affinity + random.uniform(-1.4, 1.4))
            rows[item.id] = min(5, max(1, stars))
        matrix[user] = rows
    return matrix


def seed_demo(db):
    if not db.scalar(select(func.count()).select_from(Playlist)):
        ingest_dataset(db, sample_dataset(), "synthetic", run_kind="demo")
    existing = set(db.scalars(select(User.username_key).where(User.is_demo.is_(True))))
    added = 0
    for number, ratings in synthetic_ratings(catalog_items(db)).items():
        username = f"demo_{number:02}"
        if username in existing:
            continue
        user = User(username_key=username, display_name=f"示例用户 {number}", password_hash="!", is_demo=True)
        db.add(user)
        db.flush()
        db.add_all(UserRating(user_id=user.id, playlist_id=item, stars=stars) for item, stars in ratings.items())
        added += 1
    db.commit()
    return added
