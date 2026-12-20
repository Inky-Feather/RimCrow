import unittest

from backend.database.workshop_selection import dedupe_install_sources, select_best_workshop_detail_for_package
from backend.utils.tools import normalize_workshop_id


class TestWorkshopSelection(unittest.TestCase):
    def test_normalize_workshop_id_rejects_non_numeric_and_zero(self):
        self.assertEqual(normalize_workshop_id("0", digits_only=True, min_length=7, max_length=20), "")
        self.assertEqual(normalize_workshop_id("abc123", digits_only=True, min_length=7, max_length=20), "")
        self.assertEqual(normalize_workshop_id("1234567", digits_only=True, min_length=7, max_length=20), "1234567")

    def test_select_best_meta_prefers_matching_major_version_then_latest_update(self):
        metas = [
            {
                "workshop_id": "1111111111",
                "package_id": "author.package",
                "title": "Old Candidate",
                "author": "A",
                "game_versions": ["1.4"],
                "time_updated": 500,
            },
            {
                "workshop_id": "2222222222",
                "package_id": "author.package",
                "title": "Best Candidate",
                "author": "B",
                "game_versions": ["1.5"],
                "time_updated": 1000,
            },
            {
                "workshop_id": "3333333333",
                "package_id": "author.package",
                "title": "Older 1.5 Candidate",
                "author": "C",
                "game_versions": ["1.5.4069 rev95"],
                "time_updated": 600,
            },
        ]
        selected = select_best_workshop_detail_for_package(
            "author.package",
            meta_candidates=metas,
            replacement_candidates=[],
            current_game_version="1.5.4069 rev95",
        )
        self.assertEqual(selected["workshop_id"], "2222222222")

    def test_select_best_prefers_replacement_pool_when_available(self):
        metas = [
            {
                "workshop_id": "1111111111",
                "package_id": "legacy.package",
                "title": "Legacy Package",
                "author": "A",
                "game_versions": ["1.5"],
                "time_updated": 1000,
            }
        ]
        replacements = [
            {
                "old_package_id": "legacy.package",
                "new_workshop_id": "9999999999",
                "new_name": "Replacement Package",
                "new_versions": ["1.5"],
            }
        ]
        replacement_meta_map = {
            "9999999999": {
                "workshop_id": "9999999999",
                "package_id": "legacy.package",
                "title": "Replacement Package",
                "author": "B",
                "game_versions": ["1.5"],
                "time_updated": 800,
            }
        }
        selected = select_best_workshop_detail_for_package(
            "legacy.package",
            meta_candidates=metas,
            replacement_candidates=replacements,
            replacement_meta_map=replacement_meta_map,
            current_game_version="1.5.4069 rev95",
        )
        self.assertEqual(selected["workshop_id"], "9999999999")
        self.assertTrue(selected["is_replacement_derived"])

    def test_dedupe_install_sources_preserves_git_catalog_payload(self):
        sources = dedupe_install_sources([{
            "package_id": "author.gitmod",
            "source_kind": "git",
            "install_type": "source",
            "default_branch": "Dev",
            "url": "https://gitgud.io/team/active",
            "name": "Git Mod",
            "source_origin": "git_catalog",
            "info": {"type": "git", "name": "Git Mod"},
        }])

        self.assertEqual(sources[0]["kind"], "git")
        self.assertEqual(sources[0]["source_kind"], "git")
        self.assertEqual(sources[0]["install_type"], "source")
        self.assertEqual(sources[0]["default_branch"], "Dev")
        self.assertEqual(sources[0]["info"]["name"], "Git Mod")

    def test_select_best_meta_prefers_inherited_lower_over_higher_only(self):
        metas = [
            {
                "workshop_id": "1111111111",
                "package_id": "author.package",
                "title": "Inherited 1.6",
                "author": "A",
                "game_versions": ["1.6"],
                "time_updated": 100,
            },
            {
                "workshop_id": "2222222222",
                "package_id": "author.package",
                "title": "Higher only 1.8",
                "author": "B",
                "game_versions": ["1.8"],
                "time_updated": 9000,
            },
        ]
        selected = select_best_workshop_detail_for_package(
            "author.package",
            meta_candidates=metas,
            replacement_candidates=[],
            current_game_version="1.7.5041 rev1065",
        )
        self.assertEqual(selected["workshop_id"], "1111111111")

    def test_select_best_meta_prefers_exact_over_inherited_even_when_older(self):
        metas = [
            {
                "workshop_id": "1111111111",
                "package_id": "author.package",
                "title": "Exact 1.7",
                "author": "A",
                "game_versions": ["1.7"],
                "time_updated": 100,
            },
            {
                "workshop_id": "2222222222",
                "package_id": "author.package",
                "title": "Inherited 1.6",
                "author": "B",
                "game_versions": ["1.6"],
                "time_updated": 9000,
            },
        ]
        selected = select_best_workshop_detail_for_package(
            "author.package",
            meta_candidates=metas,
            replacement_candidates=[],
            current_game_version="1.7",
        )
        self.assertEqual(selected["workshop_id"], "1111111111")

    def test_select_best_meta_both_inherited_prefers_higher_declared_version(self):
        metas = [
            {
                "workshop_id": "1111111111",
                "package_id": "author.package",
                "title": "Inherited 1.5",
                "author": "A",
                "game_versions": ["1.5"],
                "time_updated": 999999,
            },
            {
                "workshop_id": "2222222222",
                "package_id": "author.package",
                "title": "Inherited 1.6",
                "author": "B",
                "game_versions": ["1.6"],
                "time_updated": 1,
            },
        ]
        selected = select_best_workshop_detail_for_package(
            "author.package",
            meta_candidates=metas,
            replacement_candidates=[],
            current_game_version="1.7",
        )
        self.assertEqual(selected["workshop_id"], "2222222222")

    def test_install_source_sort_key_inherited_beats_higher_only(self):
        from backend.database.workshop_selection import install_source_sort_key
        from backend.utils.versioning import version_preference_key

        self.assertGreater(
            version_preference_key("1.7", ["1.6"]),
            version_preference_key("1.7", ["1.8"]),
        )
        self.assertGreater(
            install_source_sort_key("1.7", {"supported_versions": ["1.6"], "kind": "workshop", "workshop_id": "1111111111"}),
            install_source_sort_key("1.7", {"supported_versions": ["1.8"], "kind": "workshop", "workshop_id": "2222222222"}),
        )


if __name__ == "__main__":
    unittest.main()
