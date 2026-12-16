import json
import shutil
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import backend.api as api_module
from backend.api import API


class _FakeLoadOrderManager:
    def __init__(self, active_mods=None):
        self.active_mods = list(active_mods or [])
        self.saved = []
        self.last_backup_error = ""

    def read_active_mods(self):
        return {
            "active_mods": list(self.active_mods),
            "modify_time": 123,
            "version_token": {"hash": "abc"},
        }

    def is_version_token_stale(self, base_version_token=None):
        return False, {"hash": "abc"}

    def save_active_mods(self, active_ids, is_dirty=True):
        self.saved.append(list(active_ids))
        self.active_mods = list(active_ids)
        return True


class _FakeSorter:
    rule_mgr = None

    def smart_insert_mods(self, target_ids, current_ids, mod_map):
        return list(current_ids) + list(target_ids)


class TestLocalizationApi(unittest.TestCase):
    def setUp(self):
        self.temp_root = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.temp_root, ignore_errors=True)
        config_path = self.temp_root / "ModsConfig.xml"
        config_path.write_text("<ModsConfigData />", encoding="utf-8")
        self.api = API.__new__(API)
        self.api.active_context = SimpleNamespace(
            is_healthy=True,
            game_version="1.7.5028 rev893",
            game_config_path=str(config_path.parent),
            mods_config_file=str(config_path),
        )
        self.load_order = _FakeLoadOrderManager(["ludeon.rimworld", "author.mod"])
        self.api.load_order_mgr = self.load_order
        self.api.sorter = _FakeSorter()
        self.api._localization_candidate_cache = {}

    def _patch_mods(self, mods, disabled=None):
        return (
            patch.object(api_module.ModDAO, "get_profile_mods", return_value=mods),
            patch.object(api_module.ModDAO, "get_profile_disabled_mods", return_value=disabled or []),
        )

    def test_audit_returns_classified_items_without_internal_fields(self):
        mods = [
            {"package_id": "ludeon.rimworld", "name": "Core", "store": "dlc"},
            {"package_id": "author.mod", "name": "Mod", "supported_languages": ["en"]},
            {"package_id": "author.mod.zh", "name": "Mod 汉化", "is_language_pack": True, "supported_languages": ["zh-CN"]},
        ]
        self.load_order.active_mods = ["ludeon.rimworld", "author.mod", "author.mod.zh"]
        p1, p2 = self._patch_mods(mods)
        with p1, p2:
            res = self.api.localization_audit({})
        self.assertEqual(res["status"], "success")
        data = res["data"]
        self.assertEqual(data["game_major"], "1.7")
        self.assertEqual(data["summary"]["total"], 3)
        by_id = {item["package_id"]: item for item in data["items"]}
        self.assertNotIn("path", by_id["author.mod"])
        self.assertNotIn("_disabled", by_id["author.mod"])
        # RimCrow 的语言包归属推断会按名称相似度把 author.mod.zh 关联到 author.mod
        self.assertEqual(by_id["author.mod"]["category"], "covered_by_pack")
        self.assertEqual(by_id["author.mod"]["effective_pack"]["package_id"], "author.mod.zh")

    def test_audit_links_pack_by_dependency_and_reports_covered(self):
        mods = [
            {"package_id": "author.mod", "name": "Mod", "supported_languages": ["en"]},
            {
                "package_id": "author.pack",
                "name": "Some Translation",
                "is_language_pack": True,
                "supported_languages": ["zh-CN"],
                "dependencies_mods": [{"package_id": "author.mod"}],
            },
        ]
        self.load_order.active_mods = ["author.mod", "author.pack"]
        p1, p2 = self._patch_mods(mods)
        with p1, p2:
            res = self.api.localization_audit({})
        self.assertEqual(res["status"], "success")
        by_id = {item["package_id"]: item for item in res["data"]["items"]}
        self.assertEqual(by_id["author.mod"]["category"], "covered_by_pack")
        self.assertEqual(by_id["author.mod"]["effective_pack"]["package_id"], "author.pack")

    def test_audit_requires_healthy_context(self):
        self.api.active_context = SimpleNamespace(is_healthy=False)
        res = self.api.localization_audit()
        self.assertEqual(res["status"], "error")

    def test_query_candidates_uses_cache_source_and_merges(self):
        mods = [{"package_id": "author.mod", "name": "Big Mod", "supported_languages": ["en"]}]
        calls = []

        def fake_search(query, page=1, page_size=100, filters=None):
            calls.append((query, page_size))
            if query.endswith(" 汉化"):
                return {"items": [{"workshop_id": "555", "title": "Big Mod 汉化", "short_description": "中文", "stats": {"subscriptions": 10}}]}
            return {"items": []}

        p1, p2 = self._patch_mods(mods)
        with p1, p2, patch.object(api_module.SteamWebAPI, "_get_steam_web_api_key", return_value=""), \
                patch.object(api_module.ExtDAO, "search_workshop", side_effect=fake_search):
            res = self.api.localization_query_candidates(None, {})
        self.assertEqual(res["status"], "success")
        data = res["data"]
        self.assertEqual(data["source"], "cache")
        self.assertEqual(calls[0][0], "Big Mod 汉化")
        result = data["results"]["author.mod"]
        self.assertEqual([c["workshop_id"] for c in result["candidates"]], ["555"])
        self.assertEqual(data["summary"]["has_candidates"], 1)
        # 再次体检应带回已查询到的候选
        with p1, p2:
            audit_res = self.api.localization_audit({})
        item = next(i for i in audit_res["data"]["items"] if i["package_id"] == "author.mod")
        self.assertEqual([c["workshop_id"] for c in item["candidates"]], ["555"])

    def test_query_candidates_uses_online_source_when_api_key_present(self):
        mods = [{"package_id": "author.mod", "name": "Big Mod", "supported_languages": ["en"]}]
        seen = {}

        def fake_online(query, cursor="*", page_size=25, sort="relevance", filters=None):
            seen["query"] = query
            seen["filters"] = filters
            return {"items": [{"workshop_id": "777", "title": "Big Mod 中文汉化", "short_description": "Big Mod 中文", "stats": {"subscriptions": 100}}]}

        p1, p2 = self._patch_mods(mods)
        with p1, p2, patch.object(api_module.SteamWebAPI, "_get_steam_web_api_key", return_value="key"), \
                patch.object(api_module.SteamWebAPI, "search_workshop_items_enhanced", side_effect=fake_online):
            res = self.api.localization_query_candidates(["author.mod"], {})
        self.assertEqual(res["status"], "success")
        self.assertEqual(res["data"]["source"], "steam_online")
        self.assertEqual(seen["query"], "Big Mod 汉化")
        self.assertEqual(seen["filters"], {"skip_author_profiles": True, "skip_summary_save": True})

    def test_active_steam_variant_and_generic_name(self):
        mods = [{"package_id": "author.mod", "name": "Local", "supported_languages": ["zh-CN"],
                 "coexist_workshop_variant": {"package_id": "author.mod", "name": "Core", "supported_languages": ["en"]}}]
        self.load_order.active_mods = ["author.mod_steam"]
        p1, p2 = self._patch_mods(mods)
        with p1, p2:
            item = self.api.localization_audit()["data"]["items"][0]
            self.assertEqual(item["name"], "Core")
            self.assertEqual(item["category"], "missing_zh")
            self.assertFalse(item["queryable"])
            self.assertEqual(self.api.localization_query_candidates()["status"], "warning")

    def test_query_candidates_skips_mods_without_language_files(self):
        no_text_dir = self.temp_root / "FSharpCore"
        (no_text_dir / "About").mkdir(parents=True)
        mods = [
            {"package_id": "latta.fsharp.core", "name": "FSharp.Core", "path": str(no_text_dir)},
            {"package_id": "author.mod", "name": "Big Mod", "supported_languages": ["en"]},
        ]
        calls = []

        def fake_search(query, page=1, page_size=100, filters=None):
            calls.append(query)
            return {"items": [{"workshop_id": "555", "title": "Big Mod 汉化", "short_description": "中文", "stats": {"subscriptions": 10}}]}

        self.load_order.active_mods = ["ludeon.rimworld", "latta.fsharp.core", "author.mod"]
        p1, p2 = self._patch_mods(mods)
        with p1, p2, patch.object(api_module.SteamWebAPI, "_get_steam_web_api_key", return_value=""), \
                patch.object(api_module.ExtDAO, "search_workshop", side_effect=fake_search):
            audit_res = self.api.localization_audit({})
            res = self.api.localization_query_candidates(None, {})
        by_id = {item["package_id"]: item for item in audit_res["data"]["items"]}
        self.assertEqual(by_id["latta.fsharp.core"]["category"], "no_l10n")
        self.assertEqual(by_id["latta.fsharp.core"]["needs_localization"], False)
        self.assertEqual(audit_res["data"]["summary"]["no_l10n"], 1)
        self.assertEqual(audit_res["data"]["summary"]["missing_zh"], 1)
        self.assertEqual(list(res["data"]["results"].keys()), ["author.mod"])
        self.assertEqual(calls, ["Big Mod 汉化"])

    def test_export_report_writes_markdown_and_json(self):
        mods = [{"package_id": "author.mod", "name": "Big Mod", "supported_languages": ["en"]}]
        p1, p2 = self._patch_mods(mods)
        md_path = self.temp_root / "report.md"
        json_path = self.temp_root / "report.json"
        with p1, p2, patch.object(api_module.file_mgr, "save_file_dialog", return_value=str(md_path)):
            res = self.api.localization_export_report("markdown", {})
        self.assertEqual(res["status"], "success")
        self.assertIn("# 模组汉化体检报告", md_path.read_text(encoding="utf-8"))
        with p1, p2, patch.object(api_module.file_mgr, "save_file_dialog", return_value=str(json_path)):
            res = self.api.localization_export_report("json", {})
        self.assertEqual(res["status"], "success")
        payload = json.loads(json_path.read_text(encoding="utf-8"))
        self.assertEqual(payload["tool"], "RimCrow Localization Audit")
        self.assertEqual(payload["summary"]["missing_zh"], 1)

    def test_export_report_cancel_returns_warning(self):
        mods = [{"package_id": "author.mod", "name": "Big Mod", "supported_languages": ["en"]}]
        p1, p2 = self._patch_mods(mods)
        with p1, p2, patch.object(api_module.file_mgr, "save_file_dialog", return_value=None):
            res = self.api.localization_export_report("markdown", {})
        self.assertEqual(res["status"], "warning")

    def test_invalid_targets_and_failed_read_never_save(self):
        mods = [{"package_id": "other.mod", "name": "Normal", "supported_languages": ["en"]}]
        p1, p2 = self._patch_mods(mods)
        with p1, p2:
            for ids in ("other.mod", ["other.mod"], ["absent.zh"], [None]):
                self.assertEqual(self.api.localization_enable_packs(ids)["status"], "error")
            self.assertEqual(self.api.localization_query_candidates([])["status"], "warning")
            self.assertEqual(self.api.localization_query_candidates("author.mod")["status"], "error")
            self.assertEqual(self.api.localization_audit({"allowPartialZh": "false"})["status"], "error")
            with patch.object(self.load_order, "read_active_mods", return_value={"errors": ["bad"], "active_mods": [], "version_token": {"hash": "bad"}}):
                self.assertEqual(self.api.localization_enable_packs(["author.mod.zh"])["status"], "error")
                self.assertEqual(self.api.localization_audit()["status"], "error")
        self.assertFalse(self.load_order.saved)

    def test_stale_baseline_and_invalid_sort_result(self):
        pack = {"package_id": "author.mod.zh", "name": "Mod 汉化", "supported_languages": ["zh-CN"]}
        p1, p2 = self._patch_mods([pack])
        with p1, p2:
            self.assertEqual(self.api.localization_enable_packs(["author.mod.zh"], {"hash": "old"})["status"], "warning")
            self.assertFalse(self.load_order.saved)
            with patch.object(self.api.sorter, "smart_insert_mods", return_value=["author.mod.zh"]):
                self.api.localization_enable_packs(["author.mod.zh"])
            self.assertEqual(self.load_order.saved, [["ludeon.rimworld", "author.mod", "author.mod.zh"]])

    def test_fallback_excludes_installed_and_refresh_clears_old_result(self):
        mods = [{"package_id": "author.mod", "name": "Big Mod", "supported_languages": ["en"]},
                {"package_id": "other.pack", "name": "Other", "workshop_id": "11", "supported_languages": ["zh-CN"]}]
        p1, p2 = self._patch_mods(mods)
        with p1, p2, patch.object(api_module.SteamWebAPI, "_get_steam_web_api_key", return_value="key"), \
                patch.object(api_module.SteamWebAPI, "search_workshop_items_enhanced", side_effect=TimeoutError()), \
                patch.object(api_module.ExtDAO, "search_workshop") as local:
            local.return_value = {"items": [{"workshop_id": i, "title": "Big Mod 汉化"} for i in ("11", "22")]}
            data = self.api.localization_query_candidates()["data"]
            self.assertEqual(data["source"], "cache_fallback")
            self.assertEqual([c["workshop_id"] for c in data["results"]["author.mod"]["candidates"]], ["22"])
            self.api.active_context.profile_id = "other"
            self.assertEqual(self.api.localization_audit()["data"]["summary"]["has_candidates"], 0)
            self.api.active_context.profile_id = ""
            local.return_value = {"items": []}
            self.assertEqual(self.api.localization_query_candidates()["data"]["summary"]["has_candidates"], 0)
            self.assertEqual(self.api.localization_audit()["data"]["summary"]["has_candidates"], 0)

    def test_save_conflict_and_backup_warning_preserve_disk_state(self):
        pack = {"package_id": "author.mod.zh", "name": "Mod 汉化", "supported_languages": ["zh-CN"]}
        self.load_order.active_mods = ["author.mod_steam"]
        p1, p2 = self._patch_mods([pack])
        with p1, p2:
            with patch.object(self.load_order, "is_version_token_stale", return_value=(True, {"hash": "new"})):
                response = self.api.localization_enable_packs(["author.mod.zh"], {"hash": "abc"})
                self.assertEqual(response["status"], "warning")
                self.assertFalse(self.load_order.saved)
            self.load_order.last_backup_error = "backup failed"
            response = self.api.localization_enable_packs(["author.mod.zh"])
            self.assertEqual(response["status"], "warning")
            self.assertTrue(response["data"]["saved"])
            self.assertEqual(self.load_order.saved, [["author.mod_steam", "author.mod.zh"]])

    def test_cancel_stops_followup_requests(self):
        p1, p2 = self._patch_mods([{"package_id": "author.mod", "name": "Big Mod", "supported_languages": ["en"]}])
        def cancel(*args, **kwargs):
            self.api.localization_cancel_query("batch")
            return {"items": []}
        with p1, p2, patch.object(api_module.SteamWebAPI, "_get_steam_web_api_key", return_value=""), \
                patch.object(api_module.ExtDAO, "search_workshop", side_effect=cancel) as search:
            response = self.api.localization_query_candidates(None, {}, "batch")
        self.assertEqual(response["status"], "warning")
        self.assertEqual(search.call_count, 1)
        self.assertFalse(self.api._localization_candidate_cache)

    def test_online_search_skips_database_summary_write(self):
        steam = api_module.SteamWebAPI
        with patch.object(steam, "_get_steam_web_api_key", return_value="key"), \
                patch.object(steam, "_request_json", return_value={"response": {"total": 0, "publishedfiledetails": []}}), \
                patch.object(steam, "_save_online_search_summaries") as save:
            steam.search_workshop_items_enhanced("Big Mod", filters={"skip_author_profiles": True, "skip_summary_save": True})
            save.assert_not_called()

    def test_enable_blocks_unconfirmed_sorter_dependencies(self):
        pack = {"package_id": "author.mod.zh", "name": "Mod 汉化", "supported_languages": ["zh-CN"]}
        p1, p2 = self._patch_mods([pack, {"package_id": "extra.mod", "name": "Extra Mod"}])
        with p1, p2, patch.object(self.api.sorter, "smart_insert_mods",
                                  return_value=self.load_order.active_mods + ["extra.mod", "author.mod.zh"]):
            response = self.api.localization_enable_packs(["author.mod.zh"])
        self.assertEqual(response["status"], "warning")
        self.assertIn("Extra Mod", response["message"])
        self.assertEqual(response["data"]["missing_dependencies"], ["extra.mod"])
        self.assertFalse(self.load_order.saved)

    def test_enable_checks_dependencies_without_sorter_and_accepts_alternatives(self):
        self.api.sorter = None
        pack = {"package_id": "author.mod.zh", "name": "Mod 汉化", "supported_languages": ["zh-CN"],
                "dependencies_mods": ["missing.lib", {"package_id": "other.lib", "alternatives": ["author.mod"]}]}
        p1, p2 = self._patch_mods([pack])
        with p1, p2:
            response = self.api.localization_enable_packs(["author.mod.zh"])
            self.assertEqual(response["status"], "warning")
            self.assertEqual(response["data"]["missing_dependencies"], ["missing.lib"])
            self.assertFalse(self.load_order.saved)
            self.load_order.active_mods.append("missing.lib_steam")
            self.assertEqual(self.api.localization_enable_packs(["author.mod.zh"])["status"], "success")

    def test_enable_packs_inserts_and_saves_load_order(self):
        mods = [
            {"package_id": "author.mod", "name": "Mod", "supported_languages": ["en"]},
            {"package_id": "author.mod.zh", "name": "Mod 汉化", "is_language_pack": True, "supported_languages": ["zh-CN"]},
        ]
        p1, p2 = self._patch_mods(mods)
        with p1, p2:
            res = self.api.localization_enable_packs(["author.mod.zh"])
        self.assertEqual(res["status"], "success")
        self.assertEqual(res["data"]["enabled"], ["author.mod.zh"])
        self.assertEqual(self.load_order.saved, [["ludeon.rimworld", "author.mod", "author.mod.zh"]])
        self.assertIn("author.mod.zh", res["data"]["active_ids"])

    def test_enable_packs_noop_when_already_active(self):
        p1, p2 = self._patch_mods([])
        with p1, p2:
            res = self.api.localization_enable_packs(["author.mod"])
        self.assertEqual(res["status"], "success")
        self.assertEqual(res["data"]["enabled"], [])
        self.assertEqual(self.load_order.saved, [])


if __name__ == "__main__":
    unittest.main()
