import asyncio
import tempfile
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

from esign.econfig import ConfigHandler
from esign.exceptions import SymbolRestorationError
from esign.symbol_restorer import SymbolRestorer


class TestSymbolRestorer(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory(prefix="esign symbol test ")
        self.addCleanup(self.temp_dir.cleanup)
        self.root = Path(self.temp_dir.name)
        self.tool = self.root / "restore-symbol"
        self.tool.write_text("#!/bin/sh\n", encoding="utf-8")
        (self.root / "config.ini").write_text("", encoding="utf-8")
        config = ConfigHandler(str(self.root / "config.ini"))
        config.set("restore_symbol", str(self.tool), "TOOLS")
        self.restorer = SymbolRestorer(config)
        self.restorer.logger = MagicMock()
        self.executable = self.root / "Demo"
        self.executable.write_bytes(b"original")

    @staticmethod
    def _process(stdout=b"", stderr=b"", returncode=0):
        process = MagicMock()
        process.returncode = returncode
        process.communicate = AsyncMock(return_value=(stdout, stderr))
        return process

    def test_restore_symbol_replaces_binary_on_success(self):
        async def fake_exec(*args, **kwargs):
            output_path = args[args.index("-o") + 1]
            Path(output_path).write_bytes(b"restored")
            return self._process(stdout=b"Finish\n")

        with patch(
            "esign.symbol_restorer.asyncio.create_subprocess_exec",
            new=AsyncMock(side_effect=fake_exec),
        ) as mock_exec:
            result = asyncio.run(self.restorer._restore_symbol(str(self.executable)))

        self.assertTrue(result)
        self.assertEqual(self.executable.read_bytes(), b"restored")
        self.assertFalse(Path(f"{self.executable}_1").exists())
        args = mock_exec.await_args.args
        self.assertEqual(args[0], str(self.tool))
        self.assertEqual(args[1], str(self.executable))

    def test_restore_symbol_reports_failure_without_finish_marker(self):
        async def fake_exec(*args, **kwargs):
            output_path = args[args.index("-o") + 1]
            Path(output_path).write_bytes(b"partial")
            return self._process(stdout=b"failed\n")

        with patch(
            "esign.symbol_restorer.asyncio.create_subprocess_exec",
            new=AsyncMock(side_effect=fake_exec),
        ):
            result = asyncio.run(self.restorer._restore_symbol(str(self.executable)))

        self.assertFalse(result)
        self.assertEqual(self.executable.read_bytes(), b"original")
        self.assertFalse(Path(f"{self.executable}_1").exists())

    def test_restore_symbol_nonzero_exit_raises(self):
        process = self._process(stderr=b"unsupported binary", returncode=1)
        with patch(
            "esign.symbol_restorer.asyncio.create_subprocess_exec",
            new=AsyncMock(return_value=process),
        ):
            with self.assertRaisesRegex(SymbolRestorationError, "unsupported binary"):
                asyncio.run(self.restorer._restore_symbol(str(self.executable)))

    def test_missing_tool_raises(self):
        self.restorer.config.set("restore_symbol", str(self.root / "missing"), "TOOLS")
        with self.assertRaisesRegex(SymbolRestorationError, "does not exist"):
            asyncio.run(self.restorer._restore_symbol(str(self.executable)))

    def test_restore_processes_plugins(self):
        app_path = self.root / "Demo.app"
        plugin_dir = app_path / "PlugIns" / "Ext.appex"
        plugin_dir.mkdir(parents=True)
        (plugin_dir / "Ext").write_bytes(b"plugin")
        app_executable = app_path / "Demo"
        app_executable.write_bytes(b"main")

        self.restorer._restore_symbol = AsyncMock(return_value=True)
        asyncio.run(self.restorer.restore(str(app_executable)))

        restored_paths = [call.args[0] for call in self.restorer._restore_symbol.await_args_list]
        self.assertIn(str(app_executable), restored_paths)
        self.assertIn(str(plugin_dir / "Ext"), restored_paths)


if __name__ == "__main__":
    unittest.main()