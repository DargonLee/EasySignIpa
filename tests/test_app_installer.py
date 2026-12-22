import asyncio
import tempfile
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

from esign.app_installer import AppInstaller
from esign.econfig import ConfigHandler
from esign.exceptions import AppInstallationError


class FakeStream:
    def __init__(self, lines):
        self._lines = iter(lines)

    def __aiter__(self):
        return self

    async def __anext__(self):
        try:
            return next(self._lines)
        except StopIteration:
            raise StopAsyncIteration


class TestAppInstaller(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory(prefix="esign install test ")
        self.addCleanup(self.temp_dir.cleanup)
        self.root = Path(self.temp_dir.name)
        tool = self.root / "ios-deploy_new"
        tool.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
        (self.root / "config.ini").write_text("", encoding="utf-8")
        config = ConfigHandler(str(self.root / "config.ini"))
        config.set("ios-deploy_new", str(tool), "TOOLS")
        self.installer = AppInstaller(config)
        self.installer.logger = MagicMock()

    @staticmethod
    def _process(stdout_lines=(), stderr_lines=(), returncode=0):
        process = MagicMock()
        process.stdout = FakeStream(stdout_lines)
        process.stderr = FakeStream(stderr_lines)
        process.wait = AsyncMock(return_value=returncode)
        process.returncode = returncode
        return process

    def test_install_builds_expected_command(self):
        process = self._process(stdout_lines=[b"installing"])
        with patch(
            "esign.app_installer.asyncio.create_subprocess_exec",
            new=AsyncMock(return_value=process),
        ) as mock_exec:
            asyncio.run(
                self.installer.install(
                    "/tmp/Demo.app", install=True, device_id="UDID-1"
                )
            )

        args = mock_exec.await_args.args
        self.assertEqual(args[0], str(self.root / "ios-deploy_new"))
        self.assertEqual(args[1], "-b")
        self.assertEqual(args[2], "/tmp/Demo.app")
        self.assertIn("--id", args)
        self.assertIn("UDID-1", args)
        self.assertEqual(args[-1], "-W")
        self.installer.logger.default.assert_called_with("installing")

    def test_reinstall_uses_reinstall_flag(self):
        process = self._process()
        with patch(
            "esign.app_installer.asyncio.create_subprocess_exec",
            new=AsyncMock(return_value=process),
        ) as mock_exec:
            asyncio.run(self.installer.install("/tmp/Demo.app", reinstall=True))

        self.assertEqual(mock_exec.await_args.args[1], "-rb")

    def test_missing_install_type_raises(self):
        with self.assertRaisesRegex(AppInstallationError, "Installation type error"):
            asyncio.run(self.installer.install("/tmp/Demo.app"))

    def test_stderr_output_raises_installation_error(self):
        process = self._process(stderr_lines=[b"device locked"])
        with patch(
            "esign.app_installer.asyncio.create_subprocess_exec",
            new=AsyncMock(return_value=process),
        ):
            with self.assertRaisesRegex(AppInstallationError, "device locked"):
                asyncio.run(self.installer.install("/tmp/Demo.app", install=True))


if __name__ == "__main__":
    unittest.main()
