import unittest

from backend.localization.candidates import (
    build_queries,
    candidate_confidence,
    clean_name,
    normalize_candidate,
    query_candidates_for_items,
    rank_candidates,
    score_candidate,
)


def _item(workshop_id: str, title: str, description: str = "", subscriptions: int = 100) -> dict:
    return {
        "workshop_id": workshop_id,
        "title": title,
        "short_description": description,
        "stats": {"subscriptions": subscriptions},
    }


class TestNameHelpers(unittest.TestCase):
    def test_clean_name_strips_leading_tags(self):
        self.assertEqual(clean_name("[KV] More Traits"), "More Traits")
        self.assertEqual(clean_name("【汉化】Big Mod (Continued)"), "Big Mod (Continued)")
        self.assertEqual(clean_name("(1.6) Simple Mod"), "Simple Mod")
        self.assertEqual(clean_name(""), "")

    def test_build_queries(self):
        self.assertEqual(
            build_queries("[KV] More Traits"),
            ["More Traits 汉化", "More Traits Chinese", "More Traits 中文"],
        )
        self.assertEqual(build_queries(""), [])


class TestScoring(unittest.TestCase):
    def test_score_rejects_non_localization_and_own_id(self):
        self.assertLessEqual(score_candidate("Big Mod", "", _item("1", "Big Mod", "just a mod")), 0)
        self.assertLessEqual(score_candidate("Big Mod", "123", _item("123", "Big Mod 汉化", "中文")), 0)
        self.assertLessEqual(score_candidate("Big Mod", "", _item("", "Big Mod 汉化")), 0)

    def test_full_name_match_is_high_confidence(self):
        item = _item("100", "Big Mod 简体中文汉化", "Big Mod 的中文翻译", 500)
        self.assertGreater(score_candidate("Big Mod", "", item), 0)
        self.assertEqual(candidate_confidence("Big Mod", item), "high")

    def test_partial_token_match_is_medium_or_low(self):
        item = _item("101", "Traits Expanded 汉化", "中文", 50)
        self.assertEqual(candidate_confidence("[KV] More Traits", item), "medium")
        self.assertGreater(score_candidate("[KV] More Traits", "", item), 0)
        other = _item("102", "Some Tweaks 汉化", "中文", 50)
        self.assertEqual(candidate_confidence("[KV] More Traits", other), "low")
        self.assertLessEqual(score_candidate("[KV] More Traits", "", other), 0)

    def test_rank_candidates_orders_and_excludes(self):
        items = [
            _item("1", "Big Mod 汉化", "Big Mod 中文", 10),
            _item("2", "Big Mod 汉化", "Big Mod 中文", 900),
            _item("3", "Unrelated 汉化", "other", 9999),
            _item("4", "Big Mod 汉化", "Big Mod 中文", 9999),
        ]
        ranked = rank_candidates("Big Mod", "4", items, max_count=3)
        self.assertEqual([entry["workshop_id"] for entry in ranked], ["2", "1"])
        self.assertEqual(ranked[0]["url"], "https://steamcommunity.com/sharedfiles/filedetails/?id=2")
        self.assertIn("score", ranked[0])
        self.assertEqual(ranked[0]["confidence"], "high")

    def test_normalize_candidate_accepts_name_and_flat_subscriptions(self):
        candidate = normalize_candidate({"id": "77", "name": "X 汉化", "subscriptions": 12})
        self.assertEqual(candidate["workshop_id"], "77")
        self.assertEqual(candidate["title"], "X 汉化")
        self.assertEqual(candidate["subscriptions"], 12)


class TestQueryCandidates(unittest.TestCase):
    def test_falls_back_to_next_query_and_skips_non_targets(self):
        calls: list[str] = []

        def search_fn(query: str, limit: int) -> list[dict]:
            calls.append(query)
            if query.endswith(" 汉化"):
                return [_item("1", "Unrelated 汉化")]
            return [_item("2", "Big Mod 中文汉化", "Big Mod 中文", 300)]

        items = [
            {"package_id": "author.big", "name": "Big Mod", "category": "missing_zh", "active": True, "disabled": False, "workshop_id": "9"},
            {"package_id": "author.zh", "name": "Builtin", "category": "builtin_zh", "active": True, "disabled": False},
            {"package_id": "author.off", "name": "Disabled", "category": "missing_zh", "active": True, "disabled": True},
        ]
        results = query_candidates_for_items(items, search_fn)
        self.assertEqual(list(results.keys()), ["author.big"])
        self.assertEqual(calls, ["Big Mod 汉化", "Big Mod Chinese"])
        candidates = results["author.big"]["candidates"]
        self.assertEqual([entry["workshop_id"] for entry in candidates], ["2"])
        self.assertTrue(results["author.big"]["queried"])

    def test_query_error_is_captured_per_mod(self):
        def search_fn(query: str, limit: int) -> list[dict]:
            raise RuntimeError("boom")

        items = [
            {"package_id": "author.big", "name": "Big Mod", "category": "missing_zh", "active": True, "disabled": False},
        ]
        results = query_candidates_for_items(items, search_fn)
        self.assertEqual(results["author.big"]["candidates"], [])
        self.assertIn("boom", results["author.big"]["error"])

    def test_no_targets_returns_empty_without_calling_search(self):
        def search_fn(query: str, limit: int) -> list[dict]:
            raise AssertionError("should not be called")

        self.assertEqual(query_candidates_for_items([], search_fn), {})


if __name__ == "__main__":
    unittest.main()
