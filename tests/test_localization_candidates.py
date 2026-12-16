import unittest

from backend.localization.candidates import (
    build_queries,
    candidate_confidence,
    clean_name,
    is_queryable_name,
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

    def test_phrase_boundaries_and_generic_names(self):
        self.assertEqual(candidate_confidence("Big Mod", _item("1", "BigMod 汉化")), "high")
        self.assertEqual(candidate_confidence("Fridge", _item("2", "汉化", "SuperFridge")), "low")
        self.assertFalse(is_queryable_name("The And"))
        self.assertTrue(rank_candidates("Big Mod", "", [{"publishedfileid": "1", "name": "Big Mod", "description": "中文"}]))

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
        # 只命中一个词不算匹配：Traits Expanded 不是 More Traits 的汉化
        other = _item("101", "Traits Expanded 汉化", "中文", 50)
        self.assertEqual(candidate_confidence("[KV] More Traits", other), "low")
        self.assertLessEqual(score_candidate("[KV] More Traits", "", other), 0)
        # 所有有效词都出现在标题中才作为中置信度候选
        expanded = _item("102", "More Expanded Traits 汉化", "中文", 50)
        self.assertEqual(candidate_confidence("[KV] More Traits", expanded), "medium")
        self.assertGreater(score_candidate("[KV] More Traits", "", expanded), 0)

    def test_generic_token_does_not_match_unrelated_mod(self):
        # 复现错误候选：FSharp.Core 的 core 不能命中 "A Rim Reborn - Core ... 汉化"
        wrong = _item("2059725183", "A Rim Reborn - Core 最终幻想14 重生之境 汉化", "最终幻想14 重生之境 汉化", 500)
        self.assertLessEqual(score_candidate("FSharp.Core", "", wrong), 0)
        self.assertEqual(candidate_confidence("FSharp.Core", wrong), "low")
        self.assertLessEqual(score_candidate("Big Mod", "", _item("103", "Big Modification 汉化", "中文", 50)), 0)
        self.assertFalse(is_queryable_name("Core"))
        self.assertTrue(is_queryable_name("FSharp.Core"))

    def test_primary_name_match_handles_subtitles(self):
        item = _item("104", "RimFridge 汉化", "中文", 200)
        self.assertEqual(candidate_confidence("RimFridge: Now with Shelves!", item), "medium")
        self.assertGreater(score_candidate("RimFridge: Now with Shelves!", "", item), 0)
        # 主名称不匹配时仍然拒绝
        unrelated = _item("105", "Dubs Mint Menus 汉化", "中文", 200)
        self.assertLessEqual(score_candidate("RimFridge: Now with Shelves!", "", unrelated), 0)

    def test_rank_candidates_orders_by_confidence_before_score(self):
        items = [
            _item("1", "Big Expansion Mod 汉化", "Big Mod 中文", 99999),  # 全部词命中但非连续 → 中
            _item("2", "Big Mod 汉化", "Big Mod 中文", 1),  # 完整名称 → 高
        ]
        ranked = rank_candidates("Big Mod", "", items, max_count=3)
        self.assertEqual([entry["workshop_id"] for entry in ranked], ["2", "1"])
        self.assertEqual([entry["confidence"] for entry in ranked], ["high", "medium"])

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

    def test_query_skips_mods_that_do_not_need_localization(self):
        calls: list[str] = []

        def search_fn(query: str, limit: int) -> list[dict]:
            calls.append(query)
            return [_item("2", "Big Mod 中文汉化", "Big Mod 中文", 300)]

        items = [
            {"package_id": "author.big", "name": "Big Mod", "category": "missing_zh", "active": True, "disabled": False, "needs_localization": True},
            {"package_id": "latta.fsharp.core", "name": "FSharp.Core", "category": "no_l10n", "active": True, "disabled": False, "needs_localization": False},
            {"package_id": "author.legacy", "name": "Legacy Mod", "category": "missing_zh", "active": True, "disabled": False, "needs_localization": False},
            {"package_id": "author.generic", "name": "Core", "category": "missing_zh", "active": True, "disabled": False, "needs_localization": True},
        ]
        results = query_candidates_for_items(items, search_fn)
        self.assertEqual(list(results.keys()), ["author.big"])
        self.assertEqual(calls, ["Big Mod 汉化"])
        self.assertEqual([entry["workshop_id"] for entry in results["author.big"]["candidates"]], ["2"])


if __name__ == "__main__":
    unittest.main()
