import asyncio
import plistlib
import tempfile
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

from esign.econfig import ConfigHandler
from esign.entitlements_manager import EntitlementsManager
from esign.exceptions import EntitlementsError


class TestEntitlementsManager(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory(prefix="esign entitlements test ")
        self.addCleanup(self.temp_dir.cleanup)
        self.root = Path(self.temp_dir.name)
        self.config = ConfigHandler(str(self.root / "config.ini"))
        self.config.set("esign_dir", str(self.root / "esign"), "GENERAL")
        self.config.set("provisions_dir", str(self.root / "provisions"), "GENERAL")
        self.app_path = self.root / "Demo.app"
        self.app_path.mkdir()
        self.profile_path = self.root / "Demo.mobileprovision"
        self.profile_path.write_text(
            plistlib.dumps(
                {
                    "ApplicationIdentifierPrefix": ["TEAM123"],
                    "Entitlements": {
                        "application-identifier": "TEAM123.com.example.Demo",
                        "get-task-allow": True,
                    },
                }
            ).decode("utf-8"),
            encoding="ascii",
        )
        self.manager = EntitlementsManager(self.config)
        self.manager.logger = MagicMock()

    @staticmethod
    def _process(stdout=b"", stderr=b"", returncode=0):
        process = MagicMock()
        process.returncode = returncode
        process.communicate = AsyncMock(return_value=(stdout, stderr))
        return process

    def test_mismatched_certificate_raises(self):
        self.manager._check_provisioning_profile = AsyncMock(return_value=False)
        with self.assertRaisesRegex(EntitlementsError, "do not match"):
            asyncio.run(
                self.manager.process("IDENTITY", str(self.app_path), str(self.profile_path))
            )

    def test_process_embeds_profile_and_writes_entitlements(self):
        entitlements = {
            "application-identifier": "TEAM123.com.example.Demo",
            "get-task-allow": True,
        }
        self.manager._check_provisioning_profile = AsyncMock(return_value=True)
        self.manager._extract_entitlements = AsyncMock(return_value=entitlements)

        result_path = asyncio.run(
            self.manager.process("IDENTITY", str(self.app_path), str(self.profile_path))
        )

        embedded = self.app_path / "embedded.mobileprovision"
        self.assertTrue(embedded.is_file())
        self.assertEqual(embedded.read_bytes(), self.profile_path.read_bytes())
        self.assertEqual(Path(result_path).name, "entitlements.plist")
        with open(result_path, "rb") as entitlement_file:
            self.assertEqual(plistlib.load(entitlement_file), entitlements)

    def test_extract_entitlements_from_profile(self):
        payload = plistlib.dumps(
            {
                "Entitlements": {
                    "application-identifier": "TEAM123.com.example.Demo",
                }
            }
        )
        process = self._process(stdout=payload)
        with patch(
            "esign.entitlements_manager.asyncio.create_subprocess_shell",
            new=AsyncMock(return_value=process),
        ) as mock_shell:
            entitlements = asyncio.run(
                self.manager._extract_entitlements(str(self.profile_path))
            )

        self.assertEqual(
            entitlements["application-identifier"], "TEAM123.com.example.Demo"
        )
        self.assertIn("security cms -D -i", mock_shell.await_args.args[0])

    def test_extract_entitlements_failure_raises(self):
        process = self._process(stderr=b"invalid profile", returncode=1)
        with patch(
            "esign.entitlements_manager.asyncio.create_subprocess_shell",
            new=AsyncMock(return_value=process),
        ):
            with self.assertRaisesRegex(EntitlementsError, "invalid profile"):
                asyncio.run(
                    self.manager._extract_entitlements(str(self.profile_path))
                )


if __name__ == "__main__":
    unittest.main()
