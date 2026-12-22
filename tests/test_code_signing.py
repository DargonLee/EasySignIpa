import asyncio
import os
import plistlib
import tempfile
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

from esign.code_signing import CodeSigning
from esign.econfig import ConfigHandler
from esign.exceptions import CodeSigningError


class TestCodeSigning(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory(prefix="esign signing test ")
        self.addCleanup(self.temp_dir.cleanup)
        self.root = Path(self.temp_dir.name)
        self.app_path = self.root / "Payload" / "Example App.app"
        self._create_bundle(self.app_path, "com.example.Main")
        self._create_bundle(
            self.app_path / "Frameworks" / "Alpha.framework", "com.example.Alpha"
        )
        self._create_bundle(
            self.app_path / "PlugIns" / "Extension.appex", "com.example.Main.Extension"
        )
        self._create_bundle(
            self.app_path / "PlugIns" / "Tests.xctest", "com.example.Tests"
        )
        self._create_bundle(
            self.app_path / "PlugIns" / "Tests.xctest" / "Frameworks" / "TestLib.framework",
            "com.example.TestLib",
        )
        self._create_bundle(
            self.app_path / "PlugIns" / "Host.app", "com.example.Host"
        )
        self._create_dylib(
            self.app_path / "Frameworks" / "Alpha.framework" / "Frameworks" / "Inner.dylib"
        )
        self._create_dylib(self.app_path / "Frameworks" / "Standalone.dylib")

        self.entitlements_path = self.root / "profile-entitlements.plist"
        self.base_entitlements = {
            "application-identifier": "TEAM123.com.example.*",
            "com.apple.developer.team-identifier": "TEAM123",
            "keychain-access-groups": ["TEAM123.*", "com.apple.token"],
            "com.apple.security.application-groups": ["group.com.example.Main"],
            "get-task-allow": False,
            "com.apple.developer.associated-domains": ["*"],
        }
        self.entitlements_path.write_bytes(plistlib.dumps(self.base_entitlements))
        (self.root / "config.ini").write_text("", encoding="utf-8")

    @staticmethod
    def _create_bundle(path, bundle_id):
        path.mkdir(parents=True)
        (path / "Info.plist").write_bytes(
            plistlib.dumps(
                {
                    "CFBundleIdentifier": bundle_id,
                    "CFBundleExecutable": path.stem,
                }
            )
        )
        (path / path.stem).write_bytes(b"fixture")

    @staticmethod
    def _create_dylib(path):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"dylib")

    def _signer_with_runner(self, runner):
        config = ConfigHandler(str(self.root / "config.ini"))
        signer = CodeSigning(config, process_runner=runner)
        signer.logger = MagicMock()
        return signer

    def test_recursive_signing_order_and_exec_argument_safety(self):
        commands = []
        entitlements_by_path = {}

        async def runner(command):
            command = list(command)
            commands.append(command)
            if "--entitlements" in command:
                entitlement_path = command[command.index("--entitlements") + 1]
                with open(entitlement_path, "rb") as entitlement_file:
                    entitlements_by_path[command[-1]] = plistlib.load(entitlement_file)
            return 0, b"", b""

        signer = self._signer_with_runner(runner)
        asyncio.run(
            signer.sign_all(
                str(self.app_path), "TEST-IDENTITY", str(self.entitlements_path)
            )
        )

        sign_commands = [
            command
            for command in commands
            if command[0] == "codesign" and "--verify" not in command
        ]
        verify_commands = [
            command
            for command in commands
            if command[0] == "codesign" and "--verify" in command
        ]
        signed_paths = [command[-1] for command in sign_commands]

        self.assertEqual(len(signed_paths), 8)
        self.assertEqual(len(verify_commands), 8)
        self.assertEqual(signed_paths[-1], str(self.app_path))
        self.assertLess(
            signed_paths.index(
                str(self.app_path / "Frameworks" / "Alpha.framework" / "Frameworks" / "Inner.dylib")
            ),
            signed_paths.index(str(self.app_path / "Frameworks" / "Alpha.framework")),
        )
        self.assertLess(
            signed_paths.index(
                str(self.app_path / "PlugIns" / "Tests.xctest" / "Frameworks" / "TestLib.framework")
            ),
            signed_paths.index(str(self.app_path / "PlugIns" / "Tests.xctest")),
        )
        self.assertLess(
            signed_paths.index(str(self.app_path / "PlugIns" / "Tests.xctest")),
            signed_paths.index(str(self.app_path)),
        )
        self.assertLess(
            signed_paths.index(str(self.app_path / "PlugIns" / "Host.app")),
            signed_paths.index(str(self.app_path)),
        )

        for command in commands:
            self.assertIsInstance(command, list)
            self.assertTrue(all(isinstance(argument, str) for argument in command))
            self.assertTrue(command[-1].startswith(str(self.app_path)))
            self.assertNotIn("shell", command)

    def test_per_bundle_entitlements_are_adjusted(self):
        entitlements_by_path = {}

        async def runner(command):
            if "--verify" in command:
                return 0, b"", b""
            if "--entitlements" in command:
                entitlement_path = command[command.index("--entitlements") + 1]
                with open(entitlement_path, "rb") as entitlement_file:
                    entitlements_by_path[command[-1]] = plistlib.load(entitlement_file)
            else:
                entitlements_by_path[command[-1]] = None
            return 0, b"", b""

        signer = self._signer_with_runner(runner)
        asyncio.run(
            signer.sign_all(
                str(self.app_path), "TEST-IDENTITY", str(self.entitlements_path)
            )
        )

        main_entitlements = entitlements_by_path[str(self.app_path)]
        self.assertEqual(
            main_entitlements["application-identifier"], "TEAM123.com.example.Main"
        )
        self.assertEqual(
            main_entitlements["keychain-access-groups"], ["TEAM123.com.example.Main"]
        )
        self.assertEqual(
            main_entitlements["com.apple.developer.associated-domains"], ["*"]
        )

        extension_entitlements = entitlements_by_path[
            str(self.app_path / "PlugIns" / "Extension.appex")
        ]
        self.assertEqual(
            extension_entitlements["application-identifier"],
            "TEAM123.com.example.Main.Extension",
        )
        self.assertEqual(
            extension_entitlements["keychain-access-groups"],
            ["TEAM123.com.example.Main.Extension"],
        )
        self.assertEqual(
            extension_entitlements["com.apple.security.application-groups"],
            ["group.com.example.Main"],
        )
        self.assertNotIn(
            "com.apple.developer.associated-domains", extension_entitlements
        )

        xctest_entitlements = entitlements_by_path[
            str(self.app_path / "PlugIns" / "Tests.xctest")
        ]
        self.assertEqual(
            xctest_entitlements["application-identifier"], "TEAM123.com.example.Tests"
        )
        self.assertIsNone(
            entitlements_by_path[str(self.app_path / "Frameworks" / "Alpha.framework")]
        )
        self.assertIsNone(
            entitlements_by_path[str(self.app_path / "Frameworks" / "Standalone.dylib")]
        )

    def test_default_runner_uses_create_subprocess_exec(self):
        process = MagicMock()
        process.returncode = 0
        process.communicate = AsyncMock(return_value=(b"", b""))
        config = ConfigHandler(str(self.root / "config.ini"))
        signer = CodeSigning(config)
        signer.logger = MagicMock()

        with patch(
            "esign.code_signing.asyncio.create_subprocess_exec",
            new=AsyncMock(return_value=process),
        ) as mock_exec:
            asyncio.run(
                signer.sign_all(
                    str(self.app_path), "TEST-IDENTITY", str(self.entitlements_path)
                )
            )

        self.assertEqual(mock_exec.await_count, 16)
        for call in mock_exec.await_args_list:
            self.assertEqual(call.args[0], "codesign")
            self.assertNotIn("shell", call.kwargs)
            self.assertIsInstance(call.args[-1], str)

    def test_concrete_profile_keeps_profile_application_identifier(self):
        wda_app = self.root / "Payload" / "WebDriverAgentRunner-Runner.app"
        self._create_bundle(
            wda_app, "com.facebook.WebDriverAgentRunner.xctrunner"
        )
        self._create_bundle(
            wda_app / "PlugIns" / "WebDriverAgentRunner.xctest",
            "com.facebook.WebDriverAgentRunner",
        )
        concrete_entitlements = self.root / "concrete-entitlements.plist"
        concrete_entitlements.write_bytes(
            plistlib.dumps(
                {
                    "application-identifier": "TEAM123.www.ninebot.Ninebot",
                    "com.apple.developer.team-identifier": "TEAM123",
                    "keychain-access-groups": ["TEAM123.*", "com.apple.token"],
                    "get-task-allow": False,
                }
            )
        )
        entitlements_by_path = {}

        async def runner(command):
            if "--verify" in command:
                return 0, b"", b""
            entitlement_path = command[command.index("--entitlements") + 1]
            with open(entitlement_path, "rb") as entitlement_file:
                entitlements_by_path[command[-1]] = plistlib.load(entitlement_file)
            return 0, b"", b""

        signer = self._signer_with_runner(runner)
        asyncio.run(
            signer.sign_all(
                str(wda_app), "TEST-IDENTITY", str(concrete_entitlements)
            )
        )

        main_entitlements = entitlements_by_path[str(wda_app)]
        self.assertEqual(
            main_entitlements["application-identifier"],
            "TEAM123.www.ninebot.Ninebot",
        )
        self.assertEqual(
            main_entitlements["keychain-access-groups"],
            ["TEAM123.*", "com.apple.token"],
        )
        self.assertEqual(
            plistlib.loads((wda_app / "Info.plist").read_bytes())["CFBundleIdentifier"],
            "com.facebook.WebDriverAgentRunner.xctrunner",
        )
        xctest_entitlements = entitlements_by_path[
            str(wda_app / "PlugIns" / "WebDriverAgentRunner.xctest")
        ]
        self.assertEqual(
            xctest_entitlements["application-identifier"],
            "TEAM123.www.ninebot.Ninebot",
        )

    def test_wildcard_profile_rejects_unrelated_bundle_id(self):
        other_app = self.root / "Payload" / "Other.app"
        self._create_bundle(other_app, "com.other.App")

        async def runner(command):
            return 0, b"", b""

        signer = self._signer_with_runner(runner)
        with self.assertRaisesRegex(
            CodeSigningError, "not allowed by provisioning profile"
        ):
            asyncio.run(
                signer.sign_all(
                    str(other_app), "TEST-IDENTITY", str(self.entitlements_path)
                )
            )

    def test_signing_failure_is_propagated(self):
        async def runner(command):
            if "--verify" in command:
                return 0, b"", b""
            return 1, b"", b"identity not found"

        signer = self._signer_with_runner(runner)
        with self.assertRaisesRegex(CodeSigningError, "identity not found"):
            asyncio.run(
                signer.sign_all(
                    str(self.app_path), "BAD-IDENTITY", str(self.entitlements_path)
                )
            )


if __name__ == "__main__":
    unittest.main()
