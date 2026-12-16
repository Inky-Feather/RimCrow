import tempfile
import unittest
from pathlib import Path

from backend.localization.audit import (
    AuditOptions,
    CATEGORY_BUILTIN_ZH,
    CATEGORY_COVERED_BY_PACK,
    CATEGORY_LOCALIZATION_PACK,
    CATEGORY_MISSING_ZH,
    CATEGORY_NO_L10N,
    CATEGORY_OFFICIAL,
    PROBLEM_MULTI_PACK,
    PROBLEM_PACK_DISABLED,
    PROBLEM_PACK_UNMATCHED,
    PROBLEM_PACK_VERSION_MISMATCH,
    PROBLEM_PARTIAL_ZH,
    PROBLEM_TRADITIONAL_ONLY,
    audit_mods,
    build_summary,
    format_problem_zh,
    game_major_version,
    is_outdated_version,
    missing_items,
    scan_languages,
)


def _write_language_dir(mod_dir: Path, folder: str, files: dict[str, int]) -> None:
    lang_dir = mod_dir / "Languages" / folder
    lang_dir.mkdir(parents=True, exist_ok=True)
    for filename, entry_count in files.items():
        entries = "".join(f"<Entry key=\"k{index}\"><value>v</value></Entry>" for index in range(entry_count))
        (lang_dir / filename).write_text(f"<LanguageData>{entries}</LanguageData>", encoding="utf-8")


def _problem_types(item: dict) -> list[str]:
    return [problem["type"] for problem in item["problems"]]


class TestVersionHelpers(unittest.TestCase):
    def test_game_major_version(self):
        self.assertEqual(game_major_version("1.7.5028 rev893"), "1.7")
        self.assertEqual(game_major_version("1.6"), "1.6")
        self.assertEqual(game_major_version(""), "")

    def test_is_outdated_version(self):
        self.assertTrue(is_outdated_version(["1.4", "1.5"], "1.7"))
        self.assertFalse(is_outdated_version(["1.6", "1.7"], "1.7"))
        self.assertFalse(is_outdated_version(["*"], "1.7"))
        self.assertFalse(is_outdated_version([], "1.7"))
        self.assertFalse(is_outdated_version(["1.8"], "1.7"))
        self.assertFalse(is_outdated_version(["unknown"], "1.7"))


class TestLanguageScan(unittest.TestCase):
    def test_scan_counts_simplified_and_english_entries(self):
        with tempfile.TemporaryDirectory() as tmp:
            mod_dir = Path(tmp) / "Mod"
            _write_language_dir(mod_dir, "ChineseSimplified (简体中文)", {"Keyed.xml": 3, "Defs.xml": 2})
            _write_language_dir(mod_dir, "English", {"Keyed.xml": 10})
            _write_language_dir(mod_dir, "ChineseTraditional (繁體中文)", {"Keyed.xml": 1})
            scan = scan_languages(mod_dir)
            self.assertTrue(scan.has_zh)
            self.assertTrue(scan.has_traditional)
            self.assertTrue(scan.has_english)
            self.assertTrue(scan.has_language_files)
            self.assertEqual(scan.zh_files, 2)
            self.assertEqual(scan.zh_entries, 5)
            self.assertEqual(scan.en_entries, 10)

    def test_empty_language_folders_do_not_count(self):
        with tempfile.TemporaryDirectory() as tmp:
            mod_dir = Path(tmp) / "Mod"
            (mod_dir / "Languages" / "ChineseTraditional").mkdir(parents=True)
            scan = scan_languages(mod_dir)
            self.assertFalse(scan.has_traditional)
            self.assertFalse(scan.has_language_files)

    def test_version_subfolder_languages_are_scanned(self):
        with tempfile.TemporaryDirectory() as tmp:
            mod_dir = Path(tmp) / "Mod"
            _write_language_dir(mod_dir / "1.7", "ChineseSimplified", {"Keyed.xml": 2})
            _write_language_dir(mod_dir / "1.6", "English", {"Keyed.xml": 9})
            scan = scan_languages(mod_dir, "1.7.5028 rev893")
            self.assertTrue(scan.has_zh)
            self.assertEqual(scan.zh_entries, 2)
            self.assertFalse(scan.has_english)
            self.assertEqual(scan.en_entries, 0)
            self.assertTrue(scan.has_language_files)

    def test_loadfolders_selects_version_block_and_conditions(self):
        with tempfile.TemporaryDirectory() as tmp:
            mod_dir = Path(tmp) / "Mod"
            _write_language_dir(mod_dir, "English", {"Keyed.xml": 5})
            _write_language_dir(mod_dir / "1.7", "ChineseSimplified", {"Keyed.xml": 2})
            _write_language_dir(mod_dir / "1.6", "ChineseSimplified", {"Keyed.xml": 9})
            _write_language_dir(mod_dir / "1.7" / "Optional", "ChineseSimplified", {"Keyed.xml": 4})
            (mod_dir / "LoadFolders.xml").write_text(
                "<loadFolders>"
                "<v1.6><li>/</li><li>1.6</li></v1.6>"
                "<v1.7><li>/</li><li>1.7</li>"
                "<li IfModActive=\"some.optional.mod\">1.7/Optional</li></v1.7>"
                "</loadFolders>",
                encoding="utf-8",
            )
            without_optional = scan_languages(mod_dir, "1.7.5028 rev893", ["ludeon.rimworld"])
            self.assertTrue(without_optional.has_english)
            self.assertTrue(without_optional.has_zh)
            self.assertEqual(without_optional.zh_entries, 2)
            with_optional = scan_languages(mod_dir, "1.7.5028 rev893", ["ludeon.rimworld", "some.optional.mod"])
            self.assertEqual(with_optional.zh_entries, 6)

    def test_refresh_nested_files_and_empty_tar(self):
        with tempfile.TemporaryDirectory() as tmp:
            lang = Path(tmp) / "Languages"
            xml = lang / "ChineseSimplified" / "Keyed" / "data.xml"
            xml.parent.mkdir(parents=True)
            xml.write_text("")
            (lang / "English.tar").write_bytes(b"")
            self.assertFalse(scan_languages(tmp).has_language_files)
            xml.write_text("<LanguageData/>")
            self.assertTrue(scan_languages(tmp).has_zh)
            (Path(tmp) / "LoadFolders.xml").write_text("<loadFolders><v1.7/></loadFolders>")
            self.assertFalse(scan_languages(tmp, "1.7").has_zh)

    def test_disabled_and_empty_packs_do_not_cover(self):
        target = {"package_id": "author.big", "name": "Big Mod", "supported_languages": ["en"]}
        pack = {"package_id": "author.big.zh", "name": "Big Mod 汉化", "is_language_pack": True}
        result = audit_mods([target, pack], ["author.big"], disabled_mods=[dict(pack, package_id="other.zh", supported_languages=["zh-CN"])])
        self.assertEqual(next(i for i in result["items"] if i["active"])["category"], CATEGORY_MISSING_ZH)

    def test_tar_language_pack_marks_packaged(self):
        with tempfile.TemporaryDirectory() as tmp:
            mod_dir = Path(tmp) / "Mod"
            (mod_dir / "Languages").mkdir(parents=True)
            (mod_dir / "Languages" / "ChineseSimplified (简体中文).tar").write_bytes(b"fake")
            scan = scan_languages(mod_dir)
            self.assertTrue(scan.has_zh)
            self.assertTrue(scan.zh_packaged)
            self.assertEqual(scan.zh_files, 1)


class TestAuditClassification(unittest.TestCase):
    def test_categories_and_metadata_fallback(self):
        mods = [
            {"package_id": "ludeon.rimworld", "name": "Core", "store": "dlc"},
            {
                "package_id": "author.modzh",
                "name": "Builtin Mod",
                "supported_languages": ["zh-CN", "en"],
                "file_stats": {"lang_xml": 4},
            },
            {
                "package_id": "author.modpack",
                "name": "某模组 简体中文汉化包",
                "is_language_pack": True,
                "supported_languages": ["zh-CN"],
                "rules": {"dependencies": {"author.modzh": {"source": "native"}}},
            },
            {"package_id": "author.raw", "name": "Raw Mod", "supported_languages": ["en"]},
            {"package_id": "author.pack2", "name": "Raw Mod 汉化", "supported_languages": ["zh-CN"]},
        ]
        result = audit_mods(mods, active_ids=["ludeon.rimworld", "author.modzh", "author.raw", "author.pack2"])
        by_id = {item["package_id"]: item for item in result["items"]}
        self.assertEqual(by_id["ludeon.rimworld"]["category"], CATEGORY_OFFICIAL)
        self.assertEqual(by_id["author.modzh"]["category"], CATEGORY_BUILTIN_ZH)
        # 依赖声明优先，汉化包关联到 author.modzh，而不是名称更接近的其它模组
        self.assertEqual(by_id["author.modpack"]["category"], CATEGORY_LOCALIZATION_PACK)
        self.assertEqual([t["package_id"] for t in by_id["author.modpack"]["targets"]], ["author.modzh"])
        self.assertEqual(by_id["author.raw"]["category"], CATEGORY_COVERED_BY_PACK)
        self.assertEqual(by_id["author.raw"]["effective_pack"]["package_id"], "author.pack2")
        self.assertEqual(by_id["author.raw"]["problems"], [])
        summary = result["summary"]
        self.assertEqual(summary["official"], 1)
        self.assertEqual(summary["builtin_zh"], 1)
        self.assertEqual(summary["localization_pack"], 1)
        self.assertEqual(summary["covered_by_pack"], 1)
        self.assertEqual(summary["missing_zh"], 0)

    def test_name_fallback_association_and_unmatched_pack(self):
        mods = [
            {"package_id": "author.bigmod", "name": "Big Mod", "supported_languages": ["en"]},
            {"package_id": "author.bigmod.zh", "name": "Big Mod 汉化", "is_language_pack": True, "supported_languages": ["zh-CN"]},
            {"package_id": "author.orphan.zh", "name": "Orphan 汉化", "is_language_pack": True, "supported_languages": ["zh-CN"]},
        ]
        result = audit_mods(mods, active_ids=["author.bigmod", "author.bigmod.zh", "author.orphan.zh"])
        by_id = {item["package_id"]: item for item in result["items"]}
        self.assertEqual(by_id["author.bigmod"]["category"], CATEGORY_COVERED_BY_PACK)
        self.assertEqual(by_id["author.bigmod"]["effective_pack"]["package_id"], "author.bigmod.zh")
        self.assertEqual(by_id["author.orphan.zh"]["targets"], [])
        self.assertIn(PROBLEM_PACK_UNMATCHED, _problem_types(by_id["author.orphan.zh"]))

    def test_multiple_packs_effective_is_last_active_by_load_order(self):
        mods = [
            {"package_id": "author.target", "name": "Target", "supported_languages": ["en"]},
            {
                "package_id": "author.pack.old",
                "name": "Target 汉化 A",
                "is_language_pack": True,
                "supported_languages": ["zh-CN"],
                "rules": {"dependencies": [{"package_id": "author.target"}]},
            },
            {
                "package_id": "author.pack.new",
                "name": "Target 汉化 B",
                "is_language_pack": True,
                "supported_languages": ["zh-CN"],
                "rules": {"dependencies": [{"package_id": "author.target"}]},
            },
        ]
        # 加载顺序：new 在前，old 在后 → old 为生效包
        result = audit_mods(
            mods,
            active_ids=["author.target", "author.pack.new", "author.pack.old"],
        )
        target = next(item for item in result["items"] if item["package_id"] == "author.target")
        self.assertEqual(target["effective_pack"]["package_id"], "author.pack.old")
        self.assertIn(PROBLEM_MULTI_PACK, _problem_types(target))
        multi = next(p for p in target["problems"] if p["type"] == PROBLEM_MULTI_PACK)
        self.assertEqual(multi["params"]["count"], 2)
        self.assertEqual(multi["params"]["effective"], "Target 汉化 A")

    def test_disabled_pack_reported_and_disabled_pack_items(self):
        mods = [
            {"package_id": "author.target", "name": "Target", "supported_languages": ["en"]},
            {
                "package_id": "author.pack.zh",
                "name": "Target 汉化",
                "is_language_pack": True,
                "supported_languages": ["zh-CN"],
                "rules": {"dependencies": [{"package_id": "author.target"}]},
            },
        ]
        # 汉化包已安装但不在启用列表中
        result = audit_mods(mods, active_ids=["author.target"])
        target = next(item for item in result["items"] if item["package_id"] == "author.target")
        self.assertEqual(target["category"], CATEGORY_COVERED_BY_PACK)
        self.assertIsNone(target["effective_pack"])
        self.assertIn(PROBLEM_PACK_DISABLED, _problem_types(target))
        self.assertIn("汉化包已安装但未启用", target["note"])
        pack = next(item for item in result["items"] if item["package_id"] == "author.pack.zh")
        self.assertFalse(pack["active"])
        self.assertFalse(pack["disabled"])
        # 未启用包不计入生效模组统计
        self.assertEqual(result["summary"]["total"], 1)

    def test_physically_disabled_mod_excluded_from_active_summary(self):
        mods = [{"package_id": "author.a", "name": "A", "supported_languages": ["en"]}]
        disabled = [{"package_id": "author.b", "name": "B", "supported_languages": ["en"], "disabled": True}]
        result = audit_mods(mods, active_ids=["author.a"], disabled_mods=disabled)
        self.assertEqual(result["summary"]["total"], 1)
        self.assertEqual(result["summary"]["missing_zh"], 1)
        self.assertEqual(result["summary"]["disabled"], 1)
        self.assertEqual([item["package_id"] for item in missing_items(result)], ["author.a"])

    def test_duplicate_package_in_mods_and_disabled_is_deduped(self):
        mods = [{"package_id": "author.a", "name": "A", "supported_languages": ["zh-CN"]}]
        disabled = [{"package_id": "author.a", "name": "A", "supported_languages": ["zh-CN"]}]
        result = audit_mods(mods, active_ids=["author.a"], disabled_mods=disabled)
        self.assertEqual(len(result["items"]), 1)
        self.assertEqual(result["items"][0]["category"], CATEGORY_BUILTIN_ZH)

    def test_no_l10n_category_for_mods_without_language_files(self):
        with tempfile.TemporaryDirectory() as tmp:
            mod_dir = Path(tmp) / "FSharpCore"
            (mod_dir / "About").mkdir(parents=True)
            (mod_dir / "Assemblies").mkdir(parents=True)
            result = audit_mods(
                [
                    {"package_id": "latta.fsharp.core", "name": "FSharp.Core", "path": str(mod_dir)},
                    {"package_id": "author.big", "name": "Big Mod", "supported_languages": ["en"]},
                ],
                active_ids=["latta.fsharp.core", "author.big"],
            )
            by_id = {item["package_id"]: item for item in result["items"]}
            library = by_id["latta.fsharp.core"]
            self.assertEqual(library["category"], CATEGORY_NO_L10N)
            self.assertFalse(library["needs_localization"])
            self.assertFalse(library["has_language_files"])
            self.assertIn("无需汉化", library["note"])
            self.assertEqual([item["package_id"] for item in missing_items(result)], ["author.big"])
            self.assertEqual(result["summary"]["no_l10n"], 1)
            self.assertEqual(result["summary"]["missing_zh"], 1)

    def test_missing_mod_directory_is_skipped(self):
        with tempfile.TemporaryDirectory() as tmp:
            missing_path = str(Path(tmp) / "NotInstalled")
            result = audit_mods(
                [
                    {"package_id": "author.gone", "name": "Gone Mod", "path": missing_path, "supported_languages": ["en"]},
                    {"package_id": "author.big", "name": "Big Mod", "supported_languages": ["en"]},
                ],
                active_ids=["author.gone", "author.big"],
            )
            self.assertEqual([item["package_id"] for item in result["items"]], ["author.big"])

    def test_language_pack_not_linked_to_library_without_text(self):
        with tempfile.TemporaryDirectory() as tmp:
            library_dir = Path(tmp) / "Harmony"
            (library_dir / "About").mkdir(parents=True)
            mods = [
                {"package_id": "brrainz.harmony", "name": "Harmony", "path": str(library_dir)},
                {"package_id": "author.big", "name": "Big Mod", "supported_languages": ["en"]},
                {
                    "package_id": "author.pack",
                    "name": "Big Mod 汉化",
                    "is_language_pack": True,
                    "supported_languages": ["zh-CN"],
                    "rules": {"dependencies": [{"package_id": "brrainz.harmony"}, {"package_id": "author.big"}]},
                },
            ]
            result = audit_mods(mods, active_ids=["brrainz.harmony", "author.big", "author.pack"])
            by_id = {item["package_id"]: item for item in result["items"]}
            self.assertEqual(by_id["brrainz.harmony"]["category"], CATEGORY_NO_L10N)
            self.assertEqual(by_id["brrainz.harmony"]["packs"], [])
            self.assertEqual([t["package_id"] for t in by_id["author.pack"]["targets"]], ["author.big"])
            self.assertEqual(by_id["author.big"]["category"], CATEGORY_COVERED_BY_PACK)


class TestAuditProblems(unittest.TestCase):
    def test_traditional_only_problem_and_allow_option(self):
        mods = [{"package_id": "author.trad", "name": "Trad", "supported_languages": ["zh-TW", "en"]}]
        result = audit_mods(mods, active_ids=["author.trad"])
        item = result["items"][0]
        self.assertEqual(item["category"], CATEGORY_MISSING_ZH)
        self.assertIn(PROBLEM_TRADITIONAL_ONLY, _problem_types(item))
        self.assertEqual(result["summary"]["missing_zh_with_traditional"], 1)

        relaxed = audit_mods(mods, active_ids=["author.trad"], options=AuditOptions(allow_traditional_only=True))
        relaxed_item = relaxed["items"][0]
        # 只取消提示，不改变状态
        self.assertEqual(relaxed_item["category"], CATEGORY_MISSING_ZH)
        self.assertNotIn(PROBLEM_TRADITIONAL_ONLY, _problem_types(relaxed_item))

    def test_partial_zh_problem_and_allow_option(self):
        with tempfile.TemporaryDirectory() as tmp:
            mod_dir = Path(tmp) / "Partial"
            _write_language_dir(mod_dir, "ChineseSimplified", {"Keyed.xml": 5})
            _write_language_dir(mod_dir, "English", {"Keyed.xml": 30})
            mods = [{"package_id": "author.partial", "name": "Partial", "path": str(mod_dir)}]
            result = audit_mods(mods, active_ids=["author.partial"])
            item = result["items"][0]
            self.assertEqual(item["category"], CATEGORY_BUILTIN_ZH)
            self.assertEqual(item["zh_percent"], 17)
            self.assertIn(PROBLEM_PARTIAL_ZH, _problem_types(item))

            relaxed = audit_mods(mods, active_ids=["author.partial"], options=AuditOptions(allow_partial_zh=True))
            self.assertNotIn(PROBLEM_PARTIAL_ZH, _problem_types(relaxed["items"][0]))

    def test_partial_zh_requires_enough_english_entries(self):
        with tempfile.TemporaryDirectory() as tmp:
            mod_dir = Path(tmp) / "Tiny"
            _write_language_dir(mod_dir, "ChineseSimplified", {"Keyed.xml": 1})
            _write_language_dir(mod_dir, "English", {"Keyed.xml": 10})
            result = audit_mods(
                [{"package_id": "author.tiny", "name": "Tiny", "path": str(mod_dir)}],
                active_ids=["author.tiny"],
            )
            self.assertNotIn(PROBLEM_PARTIAL_ZH, _problem_types(result["items"][0]))

    def test_outdated_pack_version_problem_and_allow_option(self):
        mods = [
            {"package_id": "author.target", "name": "Target", "supported_languages": ["en"]},
            {
                "package_id": "author.pack.zh",
                "name": "Target 汉化",
                "is_language_pack": True,
                "supported_languages": ["zh-CN"],
                "supported_versions": ["1.4", "1.5"],
                "rules": {"dependencies": [{"package_id": "author.target"}]},
            },
        ]
        active = ["author.target", "author.pack.zh"]
        result = audit_mods(mods, active_ids=active, game_version="1.7.5028 rev893")
        pack = next(item for item in result["items"] if item["package_id"] == "author.pack.zh")
        self.assertIn(PROBLEM_PACK_VERSION_MISMATCH, _problem_types(pack))
        self.assertFalse(pack["outdated_allowed"])

        relaxed = audit_mods(
            mods,
            active_ids=active,
            game_version="1.7.5028 rev893",
            options=AuditOptions(allow_outdated_zh=True),
        )
        relaxed_pack = next(item for item in relaxed["items"] if item["package_id"] == "author.pack.zh")
        self.assertNotIn(PROBLEM_PACK_VERSION_MISMATCH, _problem_types(relaxed_pack))
        self.assertTrue(relaxed_pack["outdated_allowed"])
        self.assertIn("过时汉化（已允许）", relaxed_pack["note"])

    def test_pack_with_matching_or_wildcard_version_has_no_problem(self):
        mods = [
            {"package_id": "author.target", "name": "Target", "supported_languages": ["en"]},
            {
                "package_id": "author.pack.zh",
                "name": "Target 汉化",
                "is_language_pack": True,
                "supported_languages": ["zh-CN"],
                "supported_versions": ["1.6", "1.7"],
                "rules": {"dependencies": [{"package_id": "author.target"}]},
            },
        ]
        result = audit_mods(mods, active_ids=["author.target", "author.pack.zh"], game_version="1.7.5028 rev893")
        pack = next(item for item in result["items"] if item["package_id"] == "author.pack.zh")
        self.assertEqual(pack["problems"], [])

    def test_format_problem_zh(self):
        self.assertEqual(format_problem_zh({"type": PROBLEM_PACK_UNMATCHED, "params": {}}), "汉化包未匹配到原模组")
        text = format_problem_zh({"type": PROBLEM_MULTI_PACK, "params": {"count": 2, "effective": "A"}})
        self.assertIn("2 个已启用", text)
        self.assertIn("生效：A", text)

    def test_build_summary_problem_counts(self):
        items = [
            {"active": True, "disabled": False, "category": CATEGORY_MISSING_ZH, "has_traditional": False, "candidates": [], "problems": [{"type": PROBLEM_TRADITIONAL_ONLY}]},
            {"active": False, "disabled": False, "category": CATEGORY_MISSING_ZH, "has_traditional": False, "candidates": [], "problems": []},
        ]
        summary = build_summary(items)
        self.assertEqual(summary["total"], 1)
        self.assertEqual(summary["with_problems"], 1)
        self.assertEqual(summary["problem_counts"][PROBLEM_TRADITIONAL_ONLY], 1)


if __name__ == "__main__":
    unittest.main()
