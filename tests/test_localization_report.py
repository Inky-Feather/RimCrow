import json
import unittest
from datetime import datetime

from backend.localization.audit import AuditOptions, audit_mods
from backend.localization.report import build_json_payload, build_markdown, default_export_filename


def _sample_result():
    mods = [
        {"package_id": "ludeon.rimworld", "name": "Core", "store": "dlc"},
        {"package_id": "author.missing", "name": "Missing Mod", "supported_languages": ["en"], "workshop_id": "100"},
        {"package_id": "author.lonely", "name": "Lonely Mod", "supported_languages": ["en"]},
        {"package_id": "author.zh", "name": "Builtin Mod", "supported_languages": ["zh-CN"]},
    ]
    result = audit_mods(
        mods,
        active_ids=["ludeon.rimworld", "author.missing", "author.lonely", "author.zh"],
        game_version="1.7.5028 rev893",
    )
    for item in result["items"]:
        if item["package_id"] == "author.missing":
            item["candidates"] = [
                {
                    "workshop_id": "200",
                    "title": "Missing Mod 汉化",
                    "author": "someone",
                    "short_description": "中文",
                    "subscriptions": 500,
                    "url": "https://steamcommunity.com/sharedfiles/filedetails/?id=200",
                    "score": 8.5,
                    "confidence": "high",
                },
                {
                    "workshop_id": "201",
                    "title": "Missing Mod 中文",
                    "author": "other",
                    "short_description": "中文",
                    "subscriptions": 20,
                    "url": "https://steamcommunity.com/sharedfiles/filedetails/?id=201",
                    "score": 4.0,
                    "confidence": "low",
                },
            ]
        if item["package_id"] == "author.lonely":
            item["candidates"] = [
                {
                    "workshop_id": "300",
                    "title": "Lonely Mod 汉化",
                    "author": "someone",
                    "short_description": "中文",
                    "subscriptions": 5,
                    "url": "https://steamcommunity.com/sharedfiles/filedetails/?id=300",
                    "score": 3.0,
                    "confidence": "low",
                },
            ]
    return result


class TestReport(unittest.TestCase):
    def test_json_payload_structure_and_recommendations(self):
        payload = build_json_payload(_sample_result())
        self.assertEqual(payload["tool"], "RimCrow Localization Audit")
        self.assertEqual(payload["gameMajor"], "1.7")
        self.assertEqual(payload["summary"]["missing_zh"], 2)
        self.assertEqual(len(payload["recommendations"]), 2)
        recommendation = payload["recommendations"][0]
        self.assertEqual(recommendation["targetPackageId"], "author.missing")
        self.assertEqual(recommendation["recommended"]["workshopId"], "200")
        self.assertEqual(recommendation["recommended"]["confidenceLabel"], "高")
        self.assertEqual(len(recommendation["alternatives"]), 1)
        # 可被 json.dumps 序列化
        json.dumps(payload, ensure_ascii=False)

    def test_only_active_rows_and_known_confidence_are_recommended(self):
        result = _sample_result()
        for item in result["items"]:
            if item["package_id"] == "author.lonely":
                item["active"] = False
            if item["package_id"] == "author.missing":
                item["candidates"][0]["confidence"] = ""
        payload = build_json_payload(result)
        self.assertNotIn("author.lonely", [item["packageId"] for item in payload["items"]])
        self.assertEqual(payload["recommendations"][0]["recommended"]["confidence"], "low")
        self.assertIn("暂无置信度 高 / 中的推荐候选", build_markdown(result))

    def test_json_payload_skips_disabled_items(self):
        result = audit_mods(
            [{"package_id": "author.a", "name": "A", "supported_languages": ["en"]}],
            active_ids=["author.a"],
            disabled_mods=[{"package_id": "author.b", "name": "B", "supported_languages": ["en"], "disabled": True}],
        )
        payload = build_json_payload(result)
        self.assertEqual([item["packageId"] for item in payload["items"]], ["author.a"])

    def test_markdown_contains_key_sections(self):
        text = build_markdown(_sample_result())
        self.assertIn("# 模组汉化体检报告", text)
        self.assertIn("游戏版本：1.7.5028 rev893（主版本 1.7）", text)
        self.assertIn("宽松判定：全部关闭", text)
        self.assertIn("## 汇总", text)
        self.assertIn("| 无需汉化（无语言文件） |", text)
        self.assertIn("## 推荐订阅（置信度 高 / 中）", text)
        self.assertIn("Missing Mod 汉化", text)
        self.assertIn("## 低置信度候选（需人工确认）", text)
        self.assertIn("## 缺失汉化清单", text)
        self.assertIn("`author.missing`", text)

    def test_markdown_reflects_enabled_options(self):
        result = audit_mods(
            [{"package_id": "author.a", "name": "A", "supported_languages": ["en"]}],
            active_ids=["author.a"],
            game_version="1.7.5028 rev893",
            options=AuditOptions(allow_outdated_zh=True, allow_traditional_only=True),
        )
        text = build_markdown(result)
        self.assertIn("宽松判定：允许过时汉化、允许仅繁中", text)

    def test_default_export_filename(self):
        now = datetime(2026, 12, 16, 9, 5)
        self.assertEqual(default_export_filename("markdown", now), "汉化体检报告-20261216-0905.md")
        self.assertEqual(default_export_filename("json", now), "汉化体检报告-20261216-0905.json")


if __name__ == "__main__":
    unittest.main()
