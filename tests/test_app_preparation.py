import asyncio
import plistlib
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import MagicMock

from esign.app_preparation import AppPreparation
from esign.econfig import ConfigHandler
from esign.exceptions import AppPreparationError


class TestAppPreparation(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory(prefix="esign prepare test ")
        self.addCleanup(self.temp_dir.cleanup)
        self.root = Path(self.temp_dir.name)
        self.app_path = self.root / "Demo.app"
        self._create_app(self.app_path)
        self.config = ConfigHandler(str(self.root / "config.ini"))
        self.preparer = AppPreparation(self.config)
        self.preparer.logger = MagicMock()

    @staticmethod
    def _create_app(app_path):
        app_path.mkdir(parents=True)
        (app_path / "Info.plist").write_bytes(
            plistlib.dumps(
                {
                    "CFBundleIdentifier": "com.example.Demo",
                    "CFBundleExecutable": "Demo",
                    "CFBundleName": "Demo",
                }
            )
        )
        (app_path / "Demo").write_bytes(b"binary")
        for directory in ["SC_Info", "Watch", "_CodeSignature", "PlugIns", "Extensions"]:
            (app_path / directory).mkdir()
            (app_path / directory / "content.txt").write_text("x", encoding="utf-8")
        (app_path / ".DS_Store").write_bytes(b"ds")

    def test_prepare_app_preserves_plugins_when_requested(self):
        payload_path, prepared_app = asyncio.run(
            self.preparer.prepare(str(self.app_path), True)
        )

        self.assertEqual(Path(payload_path).name, "Payload")
        self.assertEqual(Path(prepared_app).name, "Demo.app")
        self.assertTrue((Path(prepared_app) / "PlugIns").is_dir())
        self.assertTrue((Path(prepared_app) / "Extensions").is_dir())
        for removed in ["SC_Info", "Watch", "_CodeSignature", ".DS_Store"]:
            self.assertFalse((Path(prepared_app) / removed).exists())
        self.assertTrue((self.app_path / "SC_Info").exists())

    def test_prepare_app_clears_plugins_by_default(self):
        _, prepared_app = asyncio.run(self.preparer.prepare(str(self.app_path), False))
        self.assertFalse((Path(prepared_app) / "PlugIns").exists())
        self.assertFalse((Path(prepared_app) / "Extensions").exists())

    def test_prepare_ipa_extracts_payload(self):
        ipa_path = self.root / "Demo.ipa"
        with zipfile.ZipFile(ipa_path, "w") as archive:
            for file_path in self.app_path.rglob("*"):
                if file_path.is_file():
                    archive.write(
                        file_path,
                        Path("Payload") / "Demo.app" / file_path.relative_to(self.app_path),
                    )

        payload_path, prepared_app = asyncio.run(
            self.preparer.prepare(str(ipa_path), True)
        )

        self.assertEqual(Path(payload_path).name, "Payload")
        self.assertEqual(Path(prepared_app).name, "Demo.app")
        self.assertTrue((Path(prepared_app) / "PlugIns").is_dir())
        self.assertFalse((Path(prepared_app) / "_CodeSignature").exists())

    def test_missing_input_raises(self):
        with self.assertRaisesRegex(AppPreparationError, "does not exist"):
            asyncio.run(self.preparer.prepare(str(self.root / "Missing.app"), True))

    def test_unsupported_extension_raises(self):
        txt_file = self.root / "demo.txt"
        txt_file.write_text("x", encoding="utf-8")
        with self.assertRaisesRegex(AppPreparationError, "Unsupported file type"):
            asyncio.run(self.preparer.prepare(str(txt_file), True))


if __name__ == "__main__":
    unittest.main()
