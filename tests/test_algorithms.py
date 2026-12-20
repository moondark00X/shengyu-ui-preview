import unittest

from music_app.evaluate import run_evaluation, split_ratings, top_k_metrics
from music_app.recommend import CatalogItem, RecommendationEngine, pearson, popularity_scores


def item(key, features=(), plays=100):
    return CatalogItem(key, key, tuple(features), (plays, None, None, None))


class RecommendationTests(unittest.TestCase):
    def test_popularity_preserves_missing_and_handles_constant_columns(self):
        scores = popularity_scores([item("a", plays=0), item("b", plays=99), item("c", plays=None)])
        self.assertEqual(scores, {"a": 0.0, "b": 1.0, "c": 0.0})
        self.assertEqual(popularity_scores([item("a"), item("b")]), {"a": 0.0, "b": 0.0})

    def test_pearson_and_mean_centered_user_prediction(self):
        self.assertAlmostEqual(pearson([1, 3, 5], [2, 3, 4]), 1.0)
        self.assertEqual(pearson([3, 3, 3], [2, 3, 4]), 0.0)
        self.assertEqual(pearson([1, 2], [1, 2]), 0.0)
        catalog = [item(key) for key in "abcd"]
        engine = RecommendationEngine(catalog, {1: {"a": 1, "b": 3, "c": 5}, 2: {"a": 2, "b": 3, "c": 4, "d": 5}})
        estimate = engine.predict_user(1, "d")
        self.assertAlmostEqual(estimate.stars, 4.5)
        self.assertEqual(estimate.evidence, (1,))
        self.assertIsNone(engine.predict_user(3, "d"))

    def test_adjusted_item_prediction_uses_common_users(self):
        catalog = [item(key) for key in "xyz"]
        engine = RecommendationEngine(catalog, {
            1: {"x": 4},
            2: {"x": 5, "y": 4, "z": 1},
            3: {"x": 4, "y": 5, "z": 1},
            4: {"x": 4, "y": 4, "z": 1},
        })
        self.assertGreater(engine.item_similarity("x", "y"), 0)
        self.assertAlmostEqual(engine.predict_item(1, "y").stars, 4)
        self.assertIsNone(engine.predict_item(1, "z"))

    def test_cold_start_fallback_and_profile_weighting(self):
        catalog = [item("popular", ("摇滚",), 9999), item("matched", ("民谣",), 20), item("seen", ("民谣",), 50)]
        engine = RecommendationEngine(catalog, {1: {"seen": 5}})
        self.assertEqual(engine.rank()[0].item_id, "popular")
        result = engine.rank(1, preference_tokens=("民谣",))
        self.assertEqual([row.item_id for row in result], ["matched", "popular"])
        self.assertEqual(result[0].weights, {"content": 0.8, "popularity": 0.2})
        self.assertEqual(result[1].method, "popularity")
        self.assertIsNone(result[0].predicted_stars)
        fallback = engine.rank(1, "user_cf")
        self.assertEqual(fallback[0].method, "content")
        self.assertEqual(RecommendationEngine(catalog, {1: {row.id: 5 for row in catalog}}).rank(1), [])


class EvaluationTests(unittest.TestCase):
    def test_split_is_disjoint_and_reproducible(self):
        ratings = {1: {str(i): 4 for i in range(10)}, 2: {"0": 3}}
        train, validation, test, sparse = split_ratings(ratings)
        self.assertEqual((len(train[1]), len(validation[1]), len(test[1]), sparse), (6, 2, 2, 1))
        self.assertTrue(train[1].keys().isdisjoint(validation[1]))
        self.assertTrue((train[1].keys() | validation[1].keys()).isdisjoint(test[1]))
        self.assertEqual(split_ratings(ratings), (train, validation, test, sparse))
        self.assertNotIn(2, test)

    def test_top_k_and_empty_observed_evaluation(self):
        precision, recall, hit, ndcg = top_k_metrics(["hit", "miss"], {"hit"}, 2)
        self.assertEqual((precision, recall, hit, ndcg), (0.5, 1.0, 1.0, 1.0))
        report = run_evaluation([item("1")], {}, synthetic=False)
        self.assertEqual(report["test_users"], 0)
        self.assertIsNone(report["ranking"]["hybrid"]["ndcg"])
        self.assertIsNone(report["prediction"]["user_cf"]["mae"])
