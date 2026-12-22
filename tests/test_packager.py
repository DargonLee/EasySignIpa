import asyncio
import os
import plistlib
import stat
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import MagicMock, patch

from esign.econfig import ConfigHandler
from esign.exceptions import IPAPackagingError
from esign.ipa_packager import IPAPackager


class TestIPAPackager(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory(prefix="esign package test ")
        self.addCleanup(self.temp_dir.cleanup)
        self.root = Path(self.temp_dir.name)
        self.payload_path = self.root / "Payload"
        self.app_path = self.payload_path / "Test.app"
        self.app_path.mkdir(parents=True)
        (self.app_path / "Info.plist").write_bytes(
            plistlib.dumps(
                {
                    "CFBundleIdentifier": "com.example.Test",
                    "CFBundleExecutable": "Test",
                }
            )
        )
        (self.app_path / "Test").write_bytes(b"executable")
        (self.app_path / "resource.txt").write_text("resource", encoding="utf-8")
        (self.root / "config.ini").write_text("", encoding="utf-8")

        config = ConfigHandler(str(self.root / "config.ini"))
        self.packager = IPAPackager(config)
        self.packager.logger = MagicMock()

    def test_package_creates_expected_ipa_structure(self):
        output_path = self.root / "output" / "Test.ipa"
        result = asyncio.run(
            self.packager.package(str(self.payload_path), str(output_path))
        )

        self.assertEqual(result, str(output_path))
        self.assertTrue(output_path.is_file())
        with zipfile.ZipFile(output_path) as archive:
            names = set(archive.namelist())
            self.assertIn("Payload/Test.app/Info.plist", names)
            self.assertIn("Payload/Test.app/Test", names)
            self.assertIn("Payload/Test.app/resource.txt", names)
            self.assertEqual(archive.read("Payload/Test.app/resource.txt"), b"resource")

    def test_directory_output_uses_executable_name(self):
        output_dir = self.root / "output"
        result = asyncio.run(
            self.packager.package(str(self.payload_path), str(output_dir))
        )
        self.assertEqual(result, str(output_dir / "Test_signed.ipa"))
        self.assertTrue(Path(result).is_file())

    def test_atomic_output_preserves_existing_file_on_failure(self):
        output_path = self.root / "Existing.ipa"
        output_path.write_bytes(b"previous archive")

        with patch.object(
            self.packager, "_zip_payload", side_effect=OSError("simulated failure")
        ):
            with self.assertRaises(IPAPackagingError):
                asyncio.run(
                    self.packager.package(str(self.payload_path), str(output_path))
                )

        self.assertEqual(output_path.read_bytes(), b"previous archive")
        self.assertEqual(list(self.root.glob(".esign-ipa-*")), [])

    def test_symlinks_are_preserved_in_archive(self):
        frameworks = self.app_path / "Frameworks"
        frameworks.mkdir()
        target = frameworks / "Real.framework"
        target.mkdir()
        (target / "Info.plist").write_bytes(plistlib.dumps({"CFBundleIdentifier": "x"}))
        os.symlink("Real.framework", frameworks / "Linked.framework")

        output_path = self.root / "Symlink.ipa"
        asyncio.run(self.packager.package(str(self.payload_path), str(output_path)))

        with zipfile.ZipFile(output_path) as archive:
            linked_info = archive.getinfo("Payload/Test.app/Frameworks/Linked.framework")
            self.assertTrue(stat.S_ISLNK(linked_info.external_attr >> 16))
            self.assertEqual(
                archive.read("Payload/Test.app/Frameworks/Linked.framework"),
                b"Real.framework",
            )

    def test_missing_payload_is_rejected(self):
        with self.assertRaises(IPAPackagingError):
            asyncio.run(
                self.packager.package(
                    str(self.root / "MissingPayload"), str(self.root / "out.ipa")
                )
            )


if __name__ == "__main__":
    unittest.main()
