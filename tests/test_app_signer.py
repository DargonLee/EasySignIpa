import plistlib
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock

from esign.app_signer import AppSigner
from esign.exceptions import ESignError


class TestAppSignerBundleIdSafety(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory(prefix="esign signer test ")
        self.addCleanup(self.temp_dir.cleanup)
        self.root = Path(self.temp_dir.name)
        self.profile_path = self.root / "profile.mobileprovision"
        self._write_profile("TEAM123.www.ninebot.Ninebot")

        signer = object.__new__(AppSigner)
        signer.logger = MagicMock()
        self.signer = signer

    def _write_profile(self, application_identifier):
        xml = plistlib.dumps(
            {
                "ApplicationIdentifierPrefix": ["TEAM123"],
                "Entitlements": {"application-identifier": application_identifier},
            }
        ).decode("utf-8")
        self.profile_path.write_text(xml, encoding="ascii")

    def test_install_rejects_bundle_id_that_replaces_profile_app(self):
        with self.assertRaisesRegex(ESignError, "overwrite"):
            self.signer._validate_bundle_id_change(
                "com.facebook.WebDriverAgentRunner.xctrunner",
                "www.ninebot.Ninebot",
                str(self.profile_path),
                installing=True,
            )

    def test_packaging_only_warns_about_bundle_id_collision(self):
        self.signer._validate_bundle_id_change(
            "com.facebook.WebDriverAgentRunner.xctrunner",
            "www.ninebot.Ninebot",
            str(self.profile_path),
            installing=False,
        )
        self.signer.logger.warning.assert_called_once()

    def test_keeping_original_bundle_id_is_allowed(self):
        self.signer._validate_bundle_id_change(
            "com.facebook.WebDriverAgentRunner.xctrunner",
            None,
            str(self.profile_path),
            installing=True,
        )
        self.signer.logger.warning.assert_not_called()

    def test_wildcard_profile_allows_unique_bundle_id(self):
        self._write_profile("TEAM123.www.ninebot.*")
        self.signer._validate_bundle_id_change(
            "com.facebook.WebDriverAgentRunner.xctrunner",
            "www.ninebot.wda",
            str(self.profile_path),
            installing=True,
        )
        self.signer.logger.warning.assert_not_called()


if __name__ == "__main__":
    unittest.main()