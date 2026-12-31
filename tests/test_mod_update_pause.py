import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from backend.managers.mgr_steam import SteamManager
from backend.settings import settings


class TestModUpdatePause(unittest.TestCase):
    def setUp(self):
        self._tmpdir = tempfile.TemporaryDirectory()
        self.root = Path(self._tmpdir.name)
        self.steam_root = self.root / "steam"
        self.ws_content = self.steam_root / "steamapps" / "workshop" / "content" / "294100"
        self.ws_content.mkdir(parents=True, exist_ok=True)
        self.ws_acf = self.steam_root / "steamapps" / "workshop" / "appworkshop_294100.acf"
        self.ws_acf.write_text('"AppWorkshop" {}', encoding="utf-8")
        self.game_manifest = self.steam_root / "steamapps" / "appmanifest_294100.acf"
        self.game_manifest.write_text('"AppState" {}', encoding="utf-8")

        self._orig_ws_path = settings.config.workshop_mods_path
        self._orig_steam_path = settings.config.steam_path
        self._orig_pause = settings.config.pause_mod_updates
        self._orig_lock_game = settings.config.pause_game_updates_with_mods

        settings.config.workshop_mods_path = str(self.ws_content)
        settings.config.steam_path = str(self.steam_root)
        settings.config.pause_mod_updates = False
        settings.config.pause_game_updates_with_mods = False

        self.mgr = SteamManager.__new__(SteamManager)

    def tearDown(self):
        try:
            SteamManager._set_file_readonly(str(self.ws_acf), False)
            SteamManager._set_file_readonly(str(self.game_manifest), False)
        except Exception:
            pass
        settings.config.workshop_mods_path = self._orig_ws_path
        settings.config.steam_path = self._orig_steam_path
        settings.config.pause_mod_updates = self._orig_pause
        settings.config.pause_game_updates_with_mods = self._orig_lock_game
        self._tmpdir.cleanup()

    def test_pause_and_resume_locks_workshop_acf(self):
        with patch.object(settings, "update_from_dict", side_effect=lambda d: [setattr(settings.config, k, v) for k, v in d.items()]):
            st0 = self.mgr.get_mod_update_pause_status()
            self.assertFalse(st0["paused"])
            self.assertTrue(st0["workshop_acf_exists"])
            self.assertFalse(st0["workshop_acf_readonly"])
            self.assertFalse(st0["game_manifest_readonly"])

            st1 = self.mgr.set_mod_updates_paused(True, lock_game_manifest=False)
            self.assertTrue(st1["paused"])
            self.assertTrue(st1["workshop_acf_readonly"])
            self.assertFalse(st1["game_manifest_readonly"])

            st2 = self.mgr.set_mod_updates_paused(True, lock_game_manifest=True)
            self.assertTrue(st2["paused"])
            self.assertTrue(st2["workshop_acf_readonly"])
            self.assertTrue(st2["game_manifest_readonly"])

            st3 = self.mgr.set_mod_updates_paused(False)
            self.assertFalse(st3["paused"])
            self.assertFalse(st3["workshop_acf_readonly"])
            self.assertFalse(st3["game_manifest_readonly"])


if __name__ == "__main__":
    unittest.main()
