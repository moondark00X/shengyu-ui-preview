from collections import Counter, defaultdict
from dataclasses import dataclass, field
from math import log, log1p, sqrt
from statistics import fmean

from .preferences import canonical, search_matches


VERSION = "1.0.0"
METHODS = {
    "hybrid": "混合推荐",
    "popularity": "热度推荐",
    "content": "内容推荐",
    "user_cf": "用户协同",
    "item_cf": "歌单协同",
}
DEFAULT_WEIGHTS = {"content": 0.35, "user_cf": 0.25, "item_cf": 0.25, "popularity": 0.15}
MIN_COMMON = 3
MAX_NEIGHBORS = 20
MIN_HYBRID_RATINGS = 5
EPSILON = 1e-12


@dataclass(frozen=True)
class CatalogItem:
    id: str
    name: str
    features: tuple[str, ...]
    counts: tuple[int | None, int | None, int | None, int | None]

    @classmethod
    def from_playlist(cls, row):
        features = tuple(dict.fromkeys(canonical(tag) for tag in (*row.tags, row.category) if tag))
        counts = (row.play_count, row.subscribed_count, row.share_count, row.comment_count)
        return cls(row.id, row.name, features, counts)


@dataclass(frozen=True)
class Prediction:
    stars: float
    evidence: tuple


@dataclass(frozen=True)
class Recommendation:
    item_id: str
    score: float
    method: str
    components: dict[str, float]
    weights: dict[str, float]
    reason: str
    predicted_stars: float | None = None
    priority: int = 0
    channel_reasons: dict[str, str] = field(default_factory=dict)


def unit_vector(vector):
    norm = sqrt(sum(value * value for value in vector.values()))
    return {key: value / norm for key, value in vector.items()} if norm > EPSILON else {}


def cosine(left, right):
    dot = sum(a * b for a, b in zip(left, right))
    denominator = sqrt(sum(a * a for a in left) * sum(b * b for b in right))
    return dot / denominator if denominator > EPSILON else 0.0


def pearson(left, right):
    if len(left) < MIN_COMMON or len(right) != len(left):
        return 0.0
    left_mean, right_mean = fmean(left), fmean(right)
    return cosine([x - left_mean for x in left], [y - right_mean for y in right])


def limit_stars(value):
    return min(5.0, max(1.0, value))


def weighted_average(values, weights):
    denominator = sum(weights.values())
    if denominator <= EPSILON:
        return None
    normalized = {key: weight / denominator for key, weight in weights.items()}
    return sum(values[key] * weight for key, weight in normalized.items()), normalized


def popularity_scores(catalog):
    popularity = {item.id: 0.0 for item in catalog}
    available_weight = {item.id: 0.0 for item in catalog}
    for index, weight in enumerate((0.4, 0.3, 0.1, 0.2)):
        values = {item.id: log1p(item.counts[index]) for item in catalog if item.counts[index] is not None}
        if not values:
            continue
        minimum, maximum = min(values.values()), max(values.values())
        if maximum - minimum <= EPSILON:
            continue
        for key, value in values.items():
            popularity[key] += weight * (value - minimum) / (maximum - minimum)
            available_weight[key] += weight
    return {
        key: value / available_weight[key] if available_weight[key] else 0.0
        for key, value in popularity.items()
    }


class RecommendationEngine:
    def __init__(self, catalog, ratings, weights=None):
        self.items = {item.id: item for item in catalog}
        self.popularity = popularity_scores(list(self.items.values()))
        self.weights = dict(DEFAULT_WEIGHTS if weights is None else weights)
        self.by_user = {
            user: {key: value for key, value in known.items() if key in self.items and 1 <= value <= 5}
            for user, known in ratings.items()
        }
        self.means = {user: fmean(known.values()) for user, known in self.by_user.items() if known}
        self.by_item = defaultdict(dict)
        for user, known in self.by_user.items():
            for item, value in known.items():
                self.by_item[item][user] = value
        frequencies = Counter(token for item in self.items.values() for token in set(item.features))
        self.idf = {
            token: 1.0 + log((1 + len(self.items)) / (1 + frequency))
            for token, frequency in frequencies.items()
        }
        self.vectors = {key: self.vector(Counter(item.features)) for key, item in self.items.items()}
        self.item_similarity_cache = {}

    def vector(self, counts):
        return unit_vector({token: count * self.idf[token] for token, count in counts.items() if token in self.idf})

    def profile(self, user_id, preference_tokens=(), keywords=()):
        ratings = self.by_user.get(user_id, {})
        liked = Counter()
        for key, stars in ratings.items():
            if stars >= 4:
                for token in self.items[key].features:
                    liked[token] += stars - 3
        terms = dict.fromkeys(canonical(keyword) for keyword in list(keywords)[:20])
        searched = Counter(
            feature for keyword in terms for feature in self.idf if search_matches(keyword, feature)
        )
        groups = (
            (0.4, self.vector(Counter(preference_tokens))),
            (0.5, self.vector(liked)),
            (0.1, self.vector(searched)),
        )
        combined = defaultdict(float)
        for weight, vector in groups:
            for token, value in vector.items():
                combined[token] += weight * value
        return unit_vector(combined)

    def user_neighbors(self, user_id):
        known = self.by_user.get(user_id, {})
        neighbors = []
        if len(known) < MIN_COMMON:
            return neighbors
        for other, ratings in self.by_user.items():
            if other == user_id:
                continue
            common = sorted(known.keys() & ratings.keys())
            if len(common) >= MIN_COMMON:
                sim = pearson([known[key] for key in common], [ratings[key] for key in common])
                if sim > EPSILON:
                    neighbors.append((sim, other))
        return sorted(neighbors, key=lambda pair: (-pair[0], pair[1]))

    def predict_user(self, user_id, item_id, neighbors=None):
        neighbors = self.user_neighbors(user_id) if neighbors is None else neighbors
        usable = [(sim, other) for sim, other in neighbors if item_id in self.by_user[other]][:MAX_NEIGHBORS]
        if not usable:
            return None
        average = sum(sim * (self.by_user[other][item_id] - self.means[other]) for sim, other in usable)
        prediction = self.means[user_id] + average / sum(sim for sim, _ in usable)
        return Prediction(limit_stars(prediction), (len(usable),))

    def item_similarity(self, first, second):
        key = tuple(sorted((first, second)))
        if key not in self.item_similarity_cache:
            left, right = self.by_item[first], self.by_item[second]
            common = sorted(left.keys() & right.keys())
            self.item_similarity_cache[key] = cosine(
                [left[user] - self.means[user] for user in common],
                [right[user] - self.means[user] for user in common],
            ) if len(common) >= MIN_COMMON else 0.0
        return self.item_similarity_cache[key]

    def predict_item(self, user_id, item_id):
        known = self.by_user.get(user_id, {})
        neighbors = [(self.item_similarity(item_id, other), other) for other in known if other != item_id]
        neighbors = sorted((pair for pair in neighbors if pair[0] > EPSILON), key=lambda pair: (-pair[0], pair[1]))
        neighbors = neighbors[:MAX_NEIGHBORS]
        if not neighbors:
            return None
        mean = self.means[user_id]
        adjustment = sum(sim * (known[other] - mean) for sim, other in neighbors)
        example = max(neighbors, key=lambda pair: pair[0] * known[pair[1]])[1]
        stars = mean + adjustment / sum(sim for sim, _ in neighbors)
        return Prediction(limit_stars(stars), (example, known[example]))

    def rank(self, user_id=None, method="hybrid", preference_tokens=(), keywords=(), k=10):
        if method not in METHODS and method not in ("hybrid_no_user", "hybrid_no_item"):
            raise ValueError("Unknown recommendation method")
        known = self.by_user.get(user_id, {})
        profile = self.profile(user_id, preference_tokens, keywords) if method != "popularity" else {}
        ready = len(known) >= MIN_HYBRID_RATINGS
        need_user = method == "user_cf" or (ready and method in ("hybrid", "hybrid_no_item"))
        need_item = method == "item_cf" or (ready and method in ("hybrid", "hybrid_no_user"))
        neighbors = self.user_neighbors(user_id) if need_user else []
        recommendations = []
        for key, item in self.items.items():
            if key in known:
                continue
            predictions = {
                "user_cf": self.predict_user(user_id, key, neighbors) if neighbors else None,
                "item_cf": self.predict_item(user_id, key) if need_item else None,
            }
            vector = self.vectors[key]
            matches = sorted(profile.keys() & vector.keys(), key=lambda term: (-profile[term] * vector[term], term))
            values = {"popularity": self.popularity[key]}
            if profile and vector:
                values["content"] = min(1.0, sum(profile[term] * vector[term] for term in matches))
            for algorithm, prediction in predictions.items():
                if prediction:
                    values[algorithm] = (prediction.stars - 1) / 4
            used, priority = self._effective_method(method, values)
            if used == "hybrid":
                weights = self.weights if ready else {"content": 0.8, "popularity": 0.2}
                weights = {algorithm: weight for algorithm, weight in weights.items() if algorithm in values and weight > 0}
            else:
                weights = {used: 1.0}
            score, weights = weighted_average(values, weights)
            strongest = max(weights, key=lambda algorithm: weights[algorithm] * values[algorithm])
            if not any(values[algorithm] > EPSILON for algorithm in weights):
                strongest = max(weights, key=weights.get)
            reason = self._reason(strongest, matches, predictions, item)
            rating_parts = {
                algorithm: predictions[algorithm].stars
                for algorithm in weights if predictions.get(algorithm)
            }
            rating_weights = {algorithm: weights[algorithm] for algorithm in rating_parts}
            estimate = weighted_average(rating_parts, rating_weights)
            channel_reasons = {
                algorithm: self._reason(algorithm, matches, predictions, item)
                for algorithm in weights
                if algorithm in rating_parts
            }
            recommendations.append(Recommendation(
                item.id, score, used, values, weights, reason, estimate[0] if estimate else None, priority,
                channel_reasons,
            ))
        return sorted(
            recommendations, key=lambda item: (-item.priority, -item.score, -self.popularity[item.item_id], item.item_id),
        )[:k]

    @staticmethod
    def _effective_method(method, values):
        has_content = values.get("content", 0.0) > EPSILON
        if method.startswith("hybrid"):
            return ("hybrid", 1) if has_content or "user_cf" in values or "item_cf" in values else ("popularity", 0)
        if method == "popularity":
            return "popularity", 0
        if (method == "content" and has_content) or (method in ("user_cf", "item_cf") and method in values):
            return method, 2
        return ("content", 1) if has_content else ("popularity", 0)

    def _reason(self, algorithm, matches, predictions, item):
        if algorithm == "content" and matches:
            return "符合你的音乐偏好 · " + "、".join(matches[:3])
        if algorithm == "user_cf":
            return f"基于 {predictions[algorithm].evidence[0]} 位与你评分趋势相近的用户"
        if algorithm == "item_cf":
            example, stars = predictions[algorithm].evidence
            title = self.items[example].name[:75]
            return f"与你评过 {stars} 星的《{title}》有相似评分模式"
        if not any(value is not None for value in item.counts):
            return "热度数据暂缺，作为补充歌单展示"
        return "根据播放、收藏等公开热度指标推荐"
