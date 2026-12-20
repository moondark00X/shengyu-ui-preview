import hashlib
import json
from math import floor, log2, sqrt
from random import Random
from statistics import fmean

from .models import utc_text, utcnow
from .recommend import DEFAULT_WEIGHTS, METHODS, RecommendationEngine, VERSION


EVAL_METHODS = {**METHODS, "hybrid_no_user": "混合（去用户协同）", "hybrid_no_item": "混合（去歌单协同）"}
WEIGHT_OPTIONS = [
    DEFAULT_WEIGHTS,
    {"content": 0.45, "user_cf": 0.15, "item_cf": 0.15, "popularity": 0.25},
    {"content": 0.25, "user_cf": 0.30, "item_cf": 0.30, "popularity": 0.15},
]


def catalog_fingerprint(catalog):
    """推荐所用目录的内容指纹，忽略数据库行顺序和采集时间。"""
    rows = [vars(item) for item in sorted(catalog, key=lambda item: item.id)]
    return hashlib.sha256(json.dumps(rows, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def matching_report(report, fingerprint):
    return (isinstance(report, dict) and report.get("version") == VERSION
            and report.get("catalog_sha256") == fingerprint)


def split_ratings(ratings, seed=42):
    train, validation, test = {}, {}, {}
    sparse = 0
    for user, rows in sorted(ratings.items()):
        items = sorted(rows.items())
        if len(items) < 10:
            sparse += 1
            train[user] = dict(items)
            continue
        Random(seed + user).shuffle(items)
        first, second = floor(0.6 * len(items)), floor(0.8 * len(items))
        train[user], validation[user], test[user] = map(dict, (items[:first], items[first:second], items[second:]))
    return train, validation, test, sparse


def top_k_metrics(ranked, positive, k):
    hits = [key in positive for key in ranked[:k]]
    dcg = sum(1 / log2(position + 2) for position, hit in enumerate(hits) if hit)
    ideal = sum(1 / log2(position + 2) for position in range(min(k, len(positive))))
    return sum(hits) / k, sum(hits) / len(positive), float(any(hits)), dcg / ideal


def measure_rankings(engine, holdout, method, k):
    rows, exposed = [], set()
    predicted_results, total_results = 0, 0
    for user, known in sorted(holdout.items()):
        positive = {item for item, stars in known.items() if stars >= 4}
        if not positive:
            continue
        ranked = engine.rank(user, method, k=k)
        keys = [entry.item_id for entry in ranked]
        exposed.update(keys)
        total_results += len(keys)
        predicted_results += sum(entry.method == method for entry in ranked)
        rows.append(top_k_metrics(keys, positive, k))
    averages = [fmean(column) for column in zip(*rows)] if rows else [None] * 4
    return {
        **dict(zip(("precision", "recall", "hit_rate", "ndcg"), averages)),
        "coverage": len(exposed) / len(engine.items) if rows and engine.items else None,
        "positive_users": len(rows),
        "primary_fraction": predicted_results / total_results if total_results and method in ("user_cf", "item_cf") else None,
    }


def errors_summary(errors, possible):
    absolute = [abs(value) for value in errors]
    return {
        "mae": fmean(absolute) if absolute else None,
        "rmse": sqrt(fmean(value**2 for value in absolute)) if absolute else None,
        "coverage": len(absolute) / possible if possible else None,
        "predictions": len(absolute),
    }


def measure_predictions(engine, holdout):
    errors = {"user_cf": {}, "item_cf": {}}
    total = sum(map(len, holdout.values()))
    for user, known in holdout.items():
        neighbors = engine.user_neighbors(user)
        for item, actual in known.items():
            for method, prediction in (
                ("user_cf", engine.predict_user(user, item, neighbors)),
                ("item_cf", engine.predict_item(user, item)),
            ):
                if prediction:
                    errors[method][(user, item)] = prediction.stars - actual
    shared = errors["user_cf"].keys() & errors["item_cf"].keys()
    return {
        method: {
            **errors_summary(values.values(), total),
            "shared": errors_summary([values[key] for key in sorted(shared)], len(shared)),
        }
        for method, values in errors.items()
    }


def run_evaluation(catalog, ratings, *, synthetic, seed=42, k=10):
    item_ids = {item.id for item in catalog}
    ratings = {user: {key: value for key, value in known.items() if key in item_ids} for user, known in ratings.items()}
    train, validation, test, sparse = split_ratings(ratings, seed)
    weight_trials = []
    for weights in WEIGHT_OPTIONS:
        engine = RecommendationEngine(catalog, train, weights)
        score = measure_rankings(engine, validation, "hybrid", k)["ndcg"]
        weight_trials.append({"weights": weights, "ndcg": score})
    best = max(weight_trials, key=lambda trial: -1 if trial["ndcg"] is None else trial["ndcg"])["weights"]
    refitted = {user: {**rows, **validation.get(user, {})} for user, rows in train.items()}
    engine = RecommendationEngine(catalog, refitted, best)
    results = {
        method: measure_rankings(engine, test, method, k)
        for method in EVAL_METHODS
    }
    return {
        "version": VERSION, "evaluated_at": utc_text(utcnow()), "synthetic": synthetic,
        "catalog_sha256": catalog_fingerprint(catalog),
        "seed": seed, "k": k, "item_count": len(catalog), "rated_users": len(ratings),
        "sparse_users": sparse, "test_users": len(test),
        "train_count": sum(map(len, train.values())),
        "validation_count": sum(map(len, validation.values())),
        "test_count": sum(map(len, test.values())),
        "test_users_without_positive": sum(not any(stars >= 4 for stars in known.values()) for known in test.values()),
        "split": "按用户固定随机留出 60% / 20% / 20%，少于十条评分的用户仅供训练邻居",
        "ranking": results, "prediction": measure_predictions(engine, test),
        "weights": best, "validation_trials": weight_trials,
    }
