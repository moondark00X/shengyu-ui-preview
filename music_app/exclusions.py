"""正式站只随包携带匿名匹配值，测试账号清单留在私有目录。"""
import hashlib
import json


def marker(salt, *fields):
    value = json.dumps([salt, *fields], ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(value.encode()).hexdigest()


def build_exclusions(confirmed, salt):
    return {
        "salt": salt,
        "accounts": [marker(salt, key) for key in confirmed.get("accounts", [])],
        "ratings": [
            marker(salt, row["username"], row["playlist_id"], row["stars"], row["updated_at"])
            for row in confirmed.get("ratings", [])
        ],
    }


def is_test_rating(rules, username, playlist_id, stars, updated_at):
    if not rules:
        return False
    salt = rules["salt"]
    return (marker(salt, username) in rules["accounts"] or
            marker(salt, username, playlist_id, stars, updated_at.isoformat()) in rules["ratings"])
