import plistlib
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

from esign.app_info_manager import AppInfoManager
from esign.exceptions import AppInfoManagerError


class TestAppInfoManager(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory(prefix="esign metadata test ")
        self.addCleanup(self.temp_dir.cleanup)
        self.app_path = Path(self.temp_dir.name) / "Example App.app"
        self.app_path.mkdir()
        self.info_path = self.app_path / "Info.plist"
        self._write_plist(
            self.info_path,
            {
                "CFBundleIdentifier": "com.example.Main",
                "CFBundleName": "Example",
                "CFBundleExecutable": "Example",
                "CFBundleShortVersionString": "1.0",
                "CFBundleVersion": "1",
                "UISupportedDevices": ["iPhone1,1"],
            },
        )
        self.manager = AppInfoManager(str(self.app_path))
        self.manager.logger = MagicMock()

    @staticmethod
    def _write_plist(path, content):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(plistlib.dumps(content))

    @staticmethod
    def _read_plist(path):
        with path.open("rb") as plist_file:
            return plistlib.load(plist_file)

    def _create_nested_bundle(self, relative_path, bundle_id):
        bundle_path = self.app_path / relative_path
        self._write_plist(
            bundle_path / "Info.plist",
            {
                "CFBundleIdentifier": bundle_id,
                "CFBundleExecutable": bundle_path.stem,
            },
        )
        return bundle_path

    def test_init_requires_info_plist(self):
        empty_app = Path(self.temp_dir.name) / "Empty.app"
        empty_app.mkdir()
        with self.assertRaises(AppInfoManagerError):
            AppInfoManager(str(empty_app))

    def test_read_and_modify_main_metadata(self):
        self.assertEqual(self.manager.get_bundle_id(), "com.example.Main")
        self.assertEqual(self.manager.get_executable_path(), str(self.app_path / "Example"))

        self.manager.modify_bundle_id("com.new.Main")
        self.manager.modify_bundle_name("New Example")
        self.manager.delete_support_devices()

        content = self._read_plist(self.info_path)
        self.assertEqual(content["CFBundleIdentifier"], "com.new.Main")
        self.assertEqual(content["CFBundleName"], "New Example")
        self.assertNotIn("UISupportedDevices", content)

    def test_nested_appex_and_xctest_bundle_ids_are_updated(self):
        self._create_nested_bundle(
            Path("PlugIns") / "Extension.appex", "com.example.Main.Extension"
        )
        self._create_nested_bundle(
            Path("PlugIns") / "Tests.xctest", "com.example.UnrelatedTests"
        )

        self.manager.modify_bundle_id("com.new.Main")

        extension_info = self._read_plist(
            self.app_path / "PlugIns" / "Extension.appex" / "Info.plist"
        )
        xctest_info = self._read_plist(
            self.app_path / "PlugIns" / "Tests.xctest" / "Info.plist"
        )
        self.assertEqual(
            extension_info["CFBundleIdentifier"], "com.new.Main.Extension"
        )
        self.assertEqual(
            xctest_info["CFBundleIdentifier"], "com.new.Main.Tests"
        )

    def test_missing_plist_key_raises_instead_of_returning_command_error(self):
        content = self._read_plist(self.info_path)
        del content["CFBundleExecutable"]
        self._write_plist(self.info_path, content)

        with self.assertRaises(AppInfoManagerError):
            self.manager.get_executable_name()

    def test_invalid_plist_write_leaves_original_file_unchanged(self):
        original = self.info_path.read_bytes()
        with patch("esign.app_info_manager.plistlib.dump", side_effect=ValueError("bad plist")):
            with self.assertRaises(AppInfoManagerError):
                self.manager.modify_bundle_name("Broken")
        self.assertEqual(self.info_path.read_bytes(), original)

    def test_print_info_content_uses_real_plist(self):
        with patch("builtins.print") as mock_print:
            self.manager.print_info_plist_content()
        self.assertIn("com.example.Main", mock_print.call_args.args[0])


if __name__ == "__main__":
    unittest.main()
