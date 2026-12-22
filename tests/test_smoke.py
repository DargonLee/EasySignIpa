import asyncio
import plistlib
import tempfile
import unittest
import zipfile
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from esign.app_signer import AppSigner
from esign.econfig import ConfigHandler


class FakeProvision:
    def __init__(self, path):
        self.path = path
        self.name = "Demo Profile"

    def contain_cer_identity(self, identity):
        return identity == "TEST-IDENTITY"

    def app_id(self):
        return "com.example.*"


class TestSigningSmoke(unittest.TestCase):
    """End-to-end signing flow with external macOS tools mocked."""

    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory(prefix="esign smoke test ")
        self.addCleanup(self.temp_dir.cleanup)
        self.root = Path(self.temp_dir.name)
        self.app_name = "Demo"
        self.original_bundle_id = "com.example.Demo"
        self.ipa_path = self.root / "Demo.ipa"
        self.output_ipa = self.root / "Demo-resigned.ipa"
        self.profile_path = self.root / "Demo.mobileprovision"
        self.profile_path.write_bytes(b"fake-mobileprovision")
        self.dylib_path = self.root / "Hook.dylib"
        self.dylib_path.write_bytes(b"fake-dylib")

        self._create_ipa(self.ipa_path)
        self.config = ConfigHandler(str(self.root / "config.ini"))
        self.config.set("codesign_identity_value", "TEST-IDENTITY", "DEFAULTCONFIG")
        self.config.set(
            "embedded_mobileprovision_path",
            str(self.profile_path),
            "DEFAULTCONFIG",
        )
        self.config.set("esign_dir", str(self.root / "esign"), "GENERAL")
        for tool in [
            "ios-deploy_new",
            "optool",
            "jtool2",
            "restore-symbol",
            "ideviceinstaller",
            "unsign",
        ]:
            self.config.set(tool, str(self.root / tool), "TOOLS")

        self.entitlements = {
            "application-identifier": "TEAM123.com.example.*",
            "com.apple.developer.team-identifier": "TEAM123",
            "keychain-access-groups": ["TEAM123.*"],
            "get-task-allow": False,
        }

    def _write_bundle(self, bundle_dir, bundle_id, executable):
        bundle_dir.mkdir(parents=True, exist_ok=True)
        (bundle_dir / "Info.plist").write_bytes(
            plistlib.dumps(
                {
                    "CFBundleIdentifier": bundle_id,
                    "CFBundleName": "Demo",
                    "CFBundleExecutable": executable,
                    "CFBundleShortVersionString": "1.0",
                    "CFBundleVersion": "1",
                    "UISupportedDevices": ["iPhone1,1"],
                }
            )
        )
        (bundle_dir / executable).write_bytes(b"binary")

    def _create_ipa(self, ipa_path):
        app_dir = self.root / "source" / "Payload" / f"{self.app_name}.app"
        self._write_bundle(app_dir, self.original_bundle_id, self.app_name)
        self._write_bundle(
            app_dir / "PlugIns" / "Widget.appex",
            f"{self.original_bundle_id}.Widget",
            "Widget",
        )
        self._write_bundle(
            app_dir / "Frameworks" / "Test.framework",
            "com.example.TestFramework",
            "Test",
        )
        with zipfile.ZipFile(ipa_path, "w") as archive:
            payload_root = self.root / "source"
            for file_path in app_dir.rglob("*"):
                if file_path.is_file():
                    archive.write(
                        file_path,
                        str(Path("Payload") / f"{self.app_name}.app" / file_path.relative_to(app_dir)),
                    )

    @staticmethod
    def _async_process(stdout=b"", stderr=b"", returncode=0):
        return SimpleNamespace(
            returncode=returncode,
            communicate=AsyncMock(return_value=(stdout, stderr)),
        )

    def test_end_to_end_resign_with_dylib_injection(self):
        exec_calls = []
        entitlements_by_target = {}

        async def fake_exec(*args, **kwargs):
            args = list(args)
            exec_calls.append(args)
            if args[0] == "codesign" and "--entitlements" in args:
                entitlement_path = args[args.index("--entitlements") + 1]
                with open(entitlement_path, "rb") as entitlement_file:
                    entitlements_by_target[args[-1]] = plistlib.load(entitlement_file)
            return self._async_process()

        async def fake_shell(command, **kwargs):
            self.assertIn("security cms -D -i", command)
            return self._async_process(
                stdout=plistlib.dumps({"Entitlements": self.entitlements})
            )

        with patch(
            "esign.app_signer.EProvision", FakeProvision
        ), patch(
            "esign.entitlements_manager.EProvision", FakeProvision
        ), patch(
            "esign.encryption_checker.subprocess.run",
            return_value=SimpleNamespace(stdout="     cryptid 0\n", returncode=0),
        ), patch(
            "asyncio.create_subprocess_exec",
            new=AsyncMock(side_effect=fake_exec),
        ), patch(
            "asyncio.create_subprocess_shell",
            new=AsyncMock(side_effect=fake_shell),
        ):
            signer = AppSigner(self.config)
            signer.run(
                str(self.ipa_path),
                {
                    "output_path": str(self.output_ipa),
                    "bundle_id": "com.example.Resigned",
                    "bundle_name": "Resigned Demo",
                    "inject_dylibs": [str(self.dylib_path)],
                    "no_clear_plugins": True,
                },
            )

        self.assertTrue(self.output_ipa.is_file())
        with zipfile.ZipFile(self.output_ipa) as archive:
            names = set(archive.namelist())
            main_app = "Payload/Demo.app"
            self.assertIn(f"{main_app}/Info.plist", names)
            self.assertIn(f"{main_app}/Hook.dylib", names)
            self.assertIn(
                f"{main_app}/PlugIns/Widget.appex/Info.plist", names
            )
            self.assertIn(f"{main_app}/embedded.mobileprovision", names)
            self.assertEqual(
                archive.read(f"{main_app}/embedded.mobileprovision"),
                self.profile_path.read_bytes(),
            )

            main_info = plistlib.loads(archive.read(f"{main_app}/Info.plist"))
            self.assertEqual(main_info["CFBundleIdentifier"], "com.example.Resigned")
            self.assertEqual(main_info["CFBundleName"], "Resigned Demo")
            self.assertNotIn("UISupportedDevices", main_info)

            widget_info = plistlib.loads(
                archive.read(f"{main_app}/PlugIns/Widget.appex/Info.plist")
            )
            self.assertEqual(
                widget_info["CFBundleIdentifier"],
                "com.example.Resigned.Widget",
            )

        signed_apps = [
            path
            for path in entitlements_by_target
            if path.endswith("Demo.app")
        ]
        self.assertEqual(len(signed_apps), 1)
        main_entitlements = entitlements_by_target[signed_apps[0]]
        self.assertEqual(
            main_entitlements["application-identifier"],
            "TEAM123.com.example.Resigned",
        )
        self.assertEqual(
            main_entitlements["keychain-access-groups"],
            ["TEAM123.com.example.Resigned"],
        )

        widget_paths = [
            path
            for path in entitlements_by_target
            if path.endswith("Widget.appex")
        ]
        self.assertEqual(len(widget_paths), 1)
        self.assertEqual(
            entitlements_by_target[widget_paths[0]]["application-identifier"],
            "TEAM123.com.example.Resigned.Widget",
        )

        sign_commands = [
            args
            for args in exec_calls
            if args[0] == "codesign" and "--verify" not in args and "--remove-signature" not in args
        ]
        verify_commands = [
            args for args in exec_calls if args[0] == "codesign" and "--verify" in args
        ]
        self.assertEqual(len(sign_commands), 4)
        self.assertTrue(sign_commands[-1][-1].endswith("Demo.app"))
        self.assertEqual(len(verify_commands), len(sign_commands))

        command_kinds = [args[:2] for args in exec_calls]
        self.assertIn(["codesign", "--remove-signature"], command_kinds)
        optool_install = [
            args
            for args in exec_calls
            if args[0] == str(self.root / "optool") and args[1] == "install"
        ]
        self.assertEqual(len(optool_install), 1)
        self.assertIn("@executable_path/Hook.dylib", optool_install[0])
        remove_signature_index = next(
            index
            for index, args in enumerate(exec_calls)
            if args[:2] == ["codesign", "--remove-signature"]
        )
        optool_install_index = exec_calls.index(optool_install[0])
        self.assertLess(remove_signature_index, optool_install_index)


if __name__ == "__main__":
    unittest.main()