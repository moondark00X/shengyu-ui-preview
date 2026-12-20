from unicodedata import normalize


GENRES = ("华语", "流行", "民谣", "轻音乐", "爵士", "电子", "摇滚", "古典", "纯音乐", "独立", "R&B", "日语")
SCENES = {
    "学习": ("学习", "轻音乐", "纯音乐", "古典", "钢琴"),
    "通勤": ("通勤", "流行", "华语", "独立"),
    "夜晚": ("夜晚", "夜深", "深夜", "爵士", "R&B", "民谣"),
    "运动": ("运动", "电子", "摇滚", "兴奋"),
    "旅行": ("旅行", "民谣", "独立", "公路"),
}
MOODS = {
    "放松": ("放松", "轻音乐", "爵士", "治愈"),
    "专注": ("专注", "学习", "纯音乐", "电子", "古典"),
    "怀旧": ("怀旧", "经典", "华语", "年代"),
    "振奋": ("振奋", "运动", "摇滚", "电子"),
    "安静": ("安静", "钢琴", "轻音乐", "夜晚", "纯音乐"),
}


def canonical(text: str) -> str:
    return " ".join(normalize("NFKC", text).casefold().split())


def questionnaire_tokens(tags=(), scene=None, mood=None) -> set[str]:
    return {
        canonical(term)
        for term in (*tags, *SCENES.get(scene, ()), *MOODS.get(mood, ()))
    }


def search_matches(keyword: str, feature: str) -> bool:
    return bool(keyword and feature and (keyword == feature or (len(feature) >= 2 and feature in keyword)))
