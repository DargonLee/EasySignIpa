import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock

from esign.econfig import ConfigHandler
from esign.eupdate import EUpdate


class TestEUpdate(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory(prefix="esign update test ")
        self.addCleanup(self.temp_dir.cleanup)
        self.root = Path(self.temp_dir.name)
        self.config = ConfigHandler(str(self.root / "config.ini"))
        self.config.provisions_dir_path = str(self.root / "provisions")
        self.updater = EUpdate(self.config)
        self.updater.logger = MagicMock()

    def test_update_mobileprovision_debug_and_release(self):
        profile = self.root / "Demo.mobileprovision"
        profile.write_bytes(b"profile")

        self.updater.update_mobileprovision(str(profile), "debug")
        self.updater.update_mobileprovision(str(profile), "release")

        self.assertEqual(
            self.config.get_debug_mobileprovision_path(),
            str(self.root / "provisions" / "Demo.mobileprovision"),
        )
        self.assertTrue(Path(self.config.get_release_mobileprovision_path()).is_file())

    def test_update_mobileprovision_rejects_invalid_input(self):
        self.updater.update_mobileprovision(str(self.root / "bad.txt"), "debug")
        self.updater.update_mobileprovision(str(self.root / "missing.mobileprovision"), "debug")
        profile = self.root / "Demo.mobileprovision"
        profile.write_bytes(b"profile")
        self.updater.update_mobileprovision(str(profile), "invalid")

        self.assertEqual(self.updater.logger.error.call_count, 3)

    def test_update_identity_debug_and_release(self):
        self.updater.update_identity(" ID-1 ", "debug")
        self.updater.update_identity("ID-2", "release")

        self.assertEqual(self.config.get_debug_identity(), "ID-1")
        self.assertEqual(self.config.get_release_identity(), "ID-2")
        self.updater.update_identity("ID-3", "invalid")
        self.updater.logger.error.assert_called_once()

    def test_update_tool_path(self):
        tool = self.root / "tool"
        tool.write_text("#!/bin/sh\n", encoding="utf-8")

        self.updater.update_tool_path("optool", str(tool))
        self.assertEqual(self.config.get_tool_path("optool"), str(tool))

        self.updater.update_tool_path("optool", str(self.root / "missing"))
        self.updater.logger.error.assert_called_once()

    def test_list_config_logs_sections(self):
        self.updater.list_config()
        logged = [call.args[0] for call in self.updater.logger.info.call_args_list]
        self.assertIn("[GENERAL]", logged)
        self.assertTrue(any("codesign_identity_value" in line for line in logged))


if __name__ == "__main__":
    unittest.main()
