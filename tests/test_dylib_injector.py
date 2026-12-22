import asyncio
import plistlib
import tempfile
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

from esign.dylib_injector import DylibInjector
from esign.econfig import ConfigHandler


class TestDylibInjector(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory(prefix="esign inject test ")
        self.addCleanup(self.temp_dir.cleanup)
        self.root = Path(self.temp_dir.name)
        self.app_path = self.root / "Demo.app"
        self.app_path.mkdir()
        (self.app_path / "Info.plist").write_bytes(
            plistlib.dumps({"CFBundleExecutable": "Demo"})
        )
        (self.app_path / "Demo").write_bytes(b"binary")
        self.dylib_path = self.root / "Hook.dylib"
        self.dylib_path.write_bytes(b"dylib")
        (self.root / "config.ini").write_text("", encoding="utf-8")

        config = ConfigHandler(str(self.root / "config.ini"))
        config.set("optool", str(self.root / "optool"), "TOOLS")
        self.injector = DylibInjector(config)
        self.injector.logger = MagicMock()

    @staticmethod
    def _process(returncode=0, stdout=b"", stderr=b""):
        process = MagicMock()
        process.returncode = returncode
        process.communicate = AsyncMock(return_value=(stdout, stderr))
        return process

    def test_existing_signature_is_removed_before_optool_injection(self):
        commands = []

        async def fake_exec(*args, **kwargs):
            commands.append(list(args))
            return self._process()

        with patch(
            "esign.dylib_injector.asyncio.create_subprocess_exec",
            new=AsyncMock(side_effect=fake_exec),
        ):
            asyncio.run(self.injector.inject(str(self.app_path), [str(self.dylib_path)]))

        self.assertEqual(commands[0][:2], ["codesign", "--remove-signature"])
        self.assertEqual(commands[0][2], str(self.app_path / "Demo"))
        self.assertEqual(commands[1][0], str(self.root / "optool"))
        self.assertTrue((self.app_path / "Hook.dylib").is_file())

    def test_optool_failure_falls_back_to_stdout_message(self):
        async def fake_exec(*args, **kwargs):
            if args[0] == "codesign":
                return self._process()
            return self._process(returncode=1, stdout=b"bad mach-o")

        with patch(
            "esign.dylib_injector.asyncio.create_subprocess_exec",
            new=AsyncMock(side_effect=fake_exec),
        ):
            with self.assertRaisesRegex(Exception, "bad mach-o"):
                asyncio.run(
                    self.injector.inject(str(self.app_path), [str(self.dylib_path)])
                )


if __name__ == "__main__":
    unittest.main()