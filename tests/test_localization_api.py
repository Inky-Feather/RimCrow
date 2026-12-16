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
            game_config_path=str(config_path),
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
        self.assertEqual(seen["filters"], {"skip_author_profiles": True})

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
