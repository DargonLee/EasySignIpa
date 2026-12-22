import contextlib
import io
import sys
import unittest
from unittest.mock import MagicMock, patch

from esign import __version__
from esign.cli import main
from esign.exceptions import ESignError


class TestCLI(unittest.TestCase):
    def setUp(self):
        patcher = patch("esign.cli.ConfigHandler")
        self.config_class = patcher.start()
        self.addCleanup(patcher.stop)
        self.config = MagicMock()
        self.config_class.return_value = self.config

    def _run(self, argv):
        with patch.object(sys, "argv", ["esign"] + argv):
            stdout = io.StringIO()
            with contextlib.redirect_stdout(stdout):
                main()
            return stdout.getvalue()

    def test_version_command(self):
        self.assertIn(__version__, self._run(["version"]))

    def test_sign_command_passes_all_options(self):
        signer = MagicMock()
        with patch("esign.cli.AppSigner", return_value=signer):
            self._run(
                [
                    "sign",
                    "-f",
                    "/tmp/Demo.ipa",
                    "-o",
                    "/tmp/out.ipa",
                    "-l",
                    "/tmp/A.dylib",
                    "-l",
                    "/tmp/B.framework",
                    "--bundle_id",
                    "com.example.New",
                    "--bundle_name",
                    "New Demo",
                    "--symbol",
                    "--info",
                    "--no_clear_plugins",
                    "-d",
                    "UDID-1",
                    "-b",
                ]
            )

        signer.run.assert_called_once()
        app_path, options = signer.run.call_args.args
        self.assertEqual(app_path, "/tmp/Demo.ipa")
        self.assertEqual(options["output_path"], "/tmp/out.ipa")
        self.assertEqual(
            options["inject_dylibs"], ["/tmp/A.dylib", "/tmp/B.framework"]
        )
        self.assertEqual(options["bundle_id"], "com.example.New")
        self.assertEqual(options["bundle_name"], "New Demo")
        self.assertEqual(options["device_id"], "UDID-1")
        self.assertTrue(options["restore_symbol"])
        self.assertTrue(options["print_info"])
        self.assertTrue(options["install"])
        self.assertFalse(options["reinstall"])
        self.assertTrue(options["no_clear_plugins"])

    def test_update_profile_command(self):
        updater = MagicMock()
        with patch("esign.cli.EUpdate", return_value=updater):
            self._run(
                ["update", "-m", "release", "-p", "/tmp/Demo.mobileprovision"]
            )

        updater.update_mobileprovision.assert_called_once_with(
            "/tmp/Demo.mobileprovision", "release"
        )

    def test_update_identity_command(self):
        updater = MagicMock()
        with patch("esign.cli.EUpdate", return_value=updater):
            self._run(["update", "-m", "debug", "-i", "IDENTITY-1"])

        updater.update_identity.assert_called_once_with("IDENTITY-1", "debug")

    def test_sign_error_exits_with_nonzero_code(self):
        signer = MagicMock()
        signer.run.side_effect = ESignError("sign failed")
        with patch("esign.cli.AppSigner", return_value=signer):
            with self.assertRaises(SystemExit) as context:
                self._run(["sign", "-f", "/tmp/Demo.ipa"])

        self.assertEqual(context.exception.code, 1)


if __name__ == "__main__":
    unittest.main()