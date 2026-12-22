import asyncio
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

from esign.econfig import ConfigHandler
from esign.encryption_checker import EncryptionChecker
from esign.exceptions import EncryptionCheckError


class TestEncryptionChecker(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory(prefix="esign encryption test ")
        self.addCleanup(self.temp_dir.cleanup)
        self.root = Path(self.temp_dir.name)
        (self.root / "config.ini").write_text("", encoding="utf-8")
        self.config = ConfigHandler(str(self.root / "config.ini"))
        self.config.set("optool", str(self.root / "optool"), "TOOLS")
        self.checker = EncryptionChecker(self.config)
        self.checker.logger = MagicMock()
        self.app_path = self.root / "Demo.app"
        self.app_path.mkdir()
        self.executable_path = self.app_path / "Demo"
        self.executable_path.write_bytes(b"binary")

    @staticmethod
    def _async_process(stdout=b"", stderr=b"", returncode=0):
        process = MagicMock()
        process.returncode = returncode
        process.communicate = AsyncMock(return_value=(stdout, stderr))
        return process

    def _otool_result(self, cryptid):
        return SimpleNamespace(
            stdout=f"Load command 0\n     cryptid {cryptid}\n", returncode=0
        )

    def test_check_app_encryption_uses_argument_list(self):
        with patch(
            "esign.encryption_checker.subprocess.run",
            return_value=self._otool_result(0),
        ) as mock_run:
            encrypted = asyncio.run(
                self.checker.check_app_encryption(
                    str(self.executable_path), str(self.app_path)
                )
            )

        self.assertFalse(encrypted)
        mock_run.assert_called_once_with(
            ["otool", "-l", str(self.executable_path)],
            capture_output=True,
            text=True,
            check=False,
        )

    def test_encrypted_main_app_raises(self):
        with patch(
            "esign.encryption_checker.subprocess.run",
            return_value=self._otool_result(1),
        ):
            with self.assertRaisesRegex(EncryptionCheckError, "encrypted"):
                asyncio.run(
                    self.checker.check_app_encryption(
                        str(self.executable_path), str(self.app_path)
                    )
                )

    def test_encrypted_plugin_is_reported_and_removable(self):
        plugin = self.app_path / "PlugIns" / "Enc.appex"
        plugin.mkdir(parents=True)
        (plugin / "Enc").write_bytes(b"binary")
        with patch(
            "esign.encryption_checker.subprocess.run",
            return_value=self._otool_result(1),
        ):
            encrypted = asyncio.run(
                self.checker.check_app_encryption(
                    str(plugin / "Enc"), str(self.app_path / "PlugIns")
                )
            )
        self.assertTrue(encrypted)

    def test_check_plugins_removes_only_encrypted_bundles(self):
        plugins_dir = self.app_path / "PlugIns"
        encrypted_plugin = plugins_dir / "Enc.appex"
        plain_plugin = plugins_dir / "Plain.appex"
        for plugin in [encrypted_plugin, plain_plugin]:
            plugin.mkdir(parents=True)
            (plugin / plugin.stem).write_bytes(b"binary")

        async def fake_check(path, parent):
            return "Enc" in path

        with patch.object(
            self.checker, "check_app_encryption", side_effect=fake_check
        ):
            asyncio.run(self.checker.check_plugins_encryption(str(plugins_dir)))

        self.assertFalse(encrypted_plugin.exists())
        self.assertTrue(plain_plugin.exists())
        self.checker.logger.warning.assert_called()
        self.checker.logger.default.assert_called_with("PlugIn not encrypted: Plain.appex ")

    def test_check_extensions_removes_only_encrypted_bundles(self):
        extensions_dir = self.app_path / "Extensions"
        encrypted_extension = extensions_dir / "Enc.appex"
        plain_extension = extensions_dir / "Plain.appex"
        for extension in [encrypted_extension, plain_extension]:
            extension.mkdir(parents=True)
            (extension / extension.stem).write_bytes(b"binary")

        async def fake_check(path, parent):
            return "Enc" in path

        with patch.object(
            self.checker, "check_app_encryption", side_effect=fake_check
        ):
            asyncio.run(
                self.checker.check_extensions_encryption(str(extensions_dir))
            )

        self.assertFalse(encrypted_extension.exists())
        self.assertTrue(plain_extension.exists())
        self.checker.logger.default.assert_called_with(
            "Extensions not encrypted: Plain.appex "
        )

    def test_check_frameworks_handles_dylibs_and_frameworks(self):
        frameworks_dir = self.app_path / "Frameworks"
        framework = frameworks_dir / "Lib.framework"
        framework.mkdir(parents=True)
        (framework / "Lib").write_bytes(b"binary")
        (frameworks_dir / "libHelper.dylib").write_bytes(b"binary")

        with patch(
            "esign.encryption_checker.subprocess.run",
            return_value=self._otool_result(0),
        ):
            asyncio.run(self.checker.check_frameworks_encryption(str(frameworks_dir)))

        logged = [call.args[0] for call in self.checker.logger.default.call_args_list]
        self.assertTrue(any("libHelper.dylib" in line for line in logged))
        self.assertTrue(any("Lib.framework" in line for line in logged))

    def test_full_check_runs_unrestrict_and_returns_encryption_state(self):
        (self.app_path / "PlugIns").mkdir()
        process = self._async_process(stdout=b"unrestricted")
        with patch(
            "esign.encryption_checker.subprocess.run",
            return_value=self._otool_result(0),
        ), patch(
            "esign.encryption_checker.asyncio.create_subprocess_exec",
            new=AsyncMock(return_value=process),
        ) as mock_exec:
            result = asyncio.run(
                self.checker.check_encryption(
                    str(self.executable_path), str(self.app_path)
                )
            )

        self.assertFalse(result)
        args = mock_exec.await_args.args
        self.assertEqual(args[0], str(self.root / "optool"))
        self.assertEqual(args[1], "unrestrict")
        self.assertEqual(args[-1], str(self.executable_path))

    def test_check_encryption_raises_encrypted_error(self):
        with patch(
            "esign.encryption_checker.subprocess.run",
            return_value=self._otool_result(1),
        ):
            with self.assertRaises(EncryptionCheckError):
                asyncio.run(
                    self.checker.check_encryption(
                        str(self.executable_path), str(self.app_path)
                    )
                )


if __name__ == "__main__":
    unittest.main()