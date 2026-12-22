import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

from esign.econfig import ConfigHandler
from esign.exceptions import ConfigError


class TestConfigHandler(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory(prefix="esign config test ")
        self.addCleanup(self.temp_dir.cleanup)
        self.root = Path(self.temp_dir.name)
        self.config_path = self.root / "config.ini"

    def _handler(self):
        handler = ConfigHandler(str(self.config_path))
        handler.logger = MagicMock()
        handler.provisions_dir_path = str(self.root / "provisions")
        return handler

    def test_defaults_are_written_and_readable(self):
        handler = self._handler()

        self.assertTrue(self.config_path.exists())
        self.assertEqual(handler.get("esign_dir"), str(Path.home() / ".esign"))
        self.assertIn("ios-deploy_new", handler.get_tool_path("ios-deploy_new"))
        self.assertIn("TOOLS", handler.get_all())

    def test_set_and_persist_value(self):
        handler = self._handler()
        handler.set_debug_identity("IDENTITY-1")
        handler.set("custom", "value", "GENERAL")

        reloaded = self._handler()
        self.assertEqual(reloaded.get_debug_identity(), "IDENTITY-1")
        self.assertEqual(reloaded.get("custom"), "value")

    def test_get_debug_identity_prompts_when_empty(self):
        handler = self._handler()
        with patch("esign.econfig.subprocess.call"), patch(
            "builtins.input", return_value="NEW-IDENTITY"
        ):
            identity = handler.get_debug_identity()

        self.assertEqual(identity, "NEW-IDENTITY")
        self.assertEqual(handler.get_debug_identity(), "NEW-IDENTITY")

    def test_set_mobileprovision_path_copies_profile(self):
        handler = self._handler()
        profile = self.root / "Demo.mobileprovision"
        profile.write_bytes(b"profile")

        new_path = handler.set_debug_mobileprovision_path(str(profile))

        self.assertTrue(Path(new_path).is_file())
        self.assertEqual(Path(new_path).parent, self.root / "provisions")
        self.assertEqual(handler.get_debug_mobileprovision_path(), new_path)

    def test_missing_config_key_raises(self):
        handler = self._handler()
        with self.assertRaises(ConfigError):
            handler.get("does_not_exist", "TOOLS")

    def test_validate_checks_required_tools(self):
        handler = self._handler()
        tools = [
            "ios-deploy_new",
            "optool",
            "jtool2",
            "restore_symbol",
        ]
        for tool in tools:
            path = self.root / tool
            path.write_text("#!/bin/sh\n", encoding="utf-8")
            handler.set(tool, str(path), "TOOLS")

        self.assertTrue(handler.validate())
        handler.set("optool", str(self.root / "missing"), "TOOLS")
        self.assertFalse(handler.validate())


if __name__ == "__main__":
    unittest.main()
