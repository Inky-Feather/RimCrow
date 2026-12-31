import shutil
import tempfile
import time
import unittest
from pathlib import Path

from backend.managers.mgr_mod_vault import ModVaultManager


class TestModVaultManager(unittest.TestCase):
    def setUp(self):
        self._tmpdir = tempfile.TemporaryDirectory()
        self.root = Path(self._tmpdir.name)
        self.ws_root = self.root / "workshop" / "294100"
        self.local_root = self.root / "RimWorld" / "Mods"
        self.vault_root = self.root / "vault"
        self.ws_root.mkdir(parents=True, exist_ok=True)
        self.local_root.mkdir(parents=True, exist_ok=True)

        # 创建两个模拟工坊 Mod
        self.mod_a_dir = self.ws_root / "100001"
        (self.mod_a_dir / "About").mkdir(parents=True)
        (self.mod_a_dir / "About" / "About.xml").write_text("<ModMetaData><packageId>author.moda</packageId></ModMetaData>", encoding="utf-8")

        self.mod_b_dir = self.ws_root / "100002"
        (self.mod_b_dir / "About").mkdir(parents=True)
        (self.mod_b_dir / "About" / "About.xml").write_text("<ModMetaData><packageId>author.modb</packageId></ModMetaData>", encoding="utf-8")

        self.mgr = ModVaultManager(vault_root=self.vault_root)

    def tearDown(self):
        self._tmpdir.cleanup()

    def _sample_mods(self):
        return [
            {
                "workshop_id": "100001",
                "package_id": "author.moda",
                "name": "Mod A",
                "author": "Alice",
                "source": "workshop",
                "state": "present",
                "path": str(self.mod_a_dir),
            },
            {
                "workshop_id": "100002",
                "package_id": "author.modb",
                "name": "Mod B",
                "author": "Bob",
                "source": "workshop",
                "state": "present",
                "path": str(self.mod_b_dir),
            },
        ]

    def test_incremental_snapshot_delist_detect_restore_and_delete(self):
        mods = self._sample_mods()

        # 1. 首次快照：应复制 2 个
        res1 = self.mgr.snapshot_mods(mods)
        self.assertEqual(res1["copied"], 2)
        self.assertEqual(res1["skipped"], 0)
        self.assertEqual(res1["failed"], 0)
        self.assertTrue((self.vault_root / "100001" / "About" / "About.xml").is_file())
        self.assertTrue((self.vault_root / "100002" / "About" / "About.xml").is_file())

        # 2. 二次增量快照：未修改应全部跳过
        res2 = self.mgr.snapshot_mods(mods)
        self.assertEqual(res2["copied"], 0)
        self.assertEqual(res2["skipped"], 2)

        # 3. 模拟 Mod A 被工坊作者下架删除，Mod B 被工坊更新修改
        shutil.rmtree(self.mod_a_dir)
        time.sleep(0.05)
        (self.mod_b_dir / "About" / "About.xml").write_text(
            "<ModMetaData><packageId>author.modb</packageId><description>v2</description></ModMetaData>",
            encoding="utf-8",
        )

        # 模拟扫描后的 installed_mods（Mod A 已不在）
        current_installed = [mods[1]]
        ov = self.mgr.get_overview(current_installed, active_pids={"author.moda", "author.modb"})
        self.assertEqual(ov["summary"]["item_count"], 2)
        self.assertEqual(ov["summary"]["delisted_count"], 1)
        self.assertEqual(ov["summary"]["modified_count"], 1)

        by_wid = {item["workshop_id"]: item for item in ov["items"]}
        self.assertEqual(by_wid["100001"]["status"], "delisted_recoverable")
        self.assertEqual(by_wid["100002"]["status"], "modified_recoverable")

        # 4. 一键复活 Mod A 到本地安全目录
        restored = self.mgr.restore_mods(["100001"], self.local_root)
        self.assertEqual(restored["restored_count"], 1)
        self.assertEqual(restored["errors"], [])
        restored_dir = Path(restored["restored"][0]["restored_path"])
        self.assertTrue((restored_dir / "About" / "About.xml").is_file())

        # 5. 复活后重新查看概览，Mod A 应转为 restored_local
        current_installed.append({
            "workshop_id": "",
            "package_id": "author.moda",
            "name": "Mod A",
            "source": "local",
            "state": "present",
            "path": str(restored_dir),
        })
        ov2 = self.mgr.get_overview(current_installed, active_pids={"author.moda", "author.modb"})
        by_wid2 = {item["workshop_id"]: item for item in ov2["items"]}
        self.assertEqual(by_wid2["100001"]["status"], "restored_local")
        self.assertEqual(ov2["summary"]["delisted_count"], 0)

        # 6. 删除备份
        deleted = self.mgr.delete_items(["100002"])
        self.assertEqual(deleted["deleted_count"], 1)
        self.assertFalse((self.vault_root / "100002").exists())


if __name__ == "__main__":
    unittest.main()
