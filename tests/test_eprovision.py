import os
import plistlib
import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from unittest.mock import PropertyMock, patch

from esign.eprovision import EProvision


class FakeCertificate:
    def __init__(self, sha1):
        self.sha1 = sha1


class TestEProvision(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory(prefix="esign provision test ")
        self.addCleanup(self.temp_dir.cleanup)
        self.root = Path(self.temp_dir.name)
        self.profile_path = self.root / "Demo.mobileprovision"
        self.profile_data = {
            "AppIDName": "Demo App",
            "ApplicationIdentifierPrefix": ["TEAM123"],
            "CreationDate": datetime(2000, 1, 1),
            "ExpirationDate": datetime(2035, 1, 1),
            "Entitlements": {
                "application-identifier": "TEAM123.com.example.Demo",
                "get-task-allow": True,
            },
            "Name": "Demo Profile",
            "ProvisionedDevices": ["UDID-1", "UDID-2"],
            "TeamIdentifier": ["TEAM123"],
            "TeamName": "Example Team",
            "UUID": "PROFILE-UUID",
            "Version": 1,
        }
        xml = plistlib.dumps(self.profile_data)
        self.profile_path.write_bytes(b"binary-wrapper" + xml + b"trailer")

    def _provision(self):
        return EProvision(str(self.profile_path))

    def test_metadata_properties(self):
        provision = self._provision()
        self.assertEqual(provision.name, "Demo Profile")
        self.assertEqual(provision.app_id_name, "Demo App")
        self.assertEqual(provision.team_name, "Example Team")
        self.assertEqual(provision.team_identifier, "TEAM123")
        self.assertEqual(provision.app_id_prefix, "TEAM123")
        self.assertEqual(provision.uuid, "PROFILE-UUID")
        self.assertEqual(provision.version, 1)
        self.assertEqual(provision.provisioned_devices, ["UDID-1", "UDID-2"])
        self.assertEqual(provision.entitlements, self.profile_data["Entitlements"])

    def test_app_id_with_and_without_prefix(self):
        provision = self._provision()
        self.assertEqual(provision.app_id(), "com.example.Demo")
        self.assertEqual(provision.app_id(True), "TEAM123.com.example.Demo")

    def test_wildcard_app_id(self):
        entitlements = dict(self.profile_data["Entitlements"])
        entitlements["application-identifier"] = "TEAM123.com.example.*"
        data = dict(self.profile_data, Entitlements=entitlements)
        self.profile_path.write_bytes(plistlib.dumps(data))
        self.assertEqual(self._provision().app_id(), "com.example.*")

    def test_date_validation(self):
        provision = self._provision()
        self.assertTrue(provision.date_is_valid())
        self.assertEqual(provision.date_is_valid_str(), "Valid")

        expired = dict(
            self.profile_data,
            CreationDate=datetime(2000, 1, 1),
            ExpirationDate=datetime(2001, 1, 1),
        )
        self.profile_path.write_bytes(plistlib.dumps(expired))
        self.assertFalse(self._provision().date_is_valid())
        self.assertEqual(self._provision().date_is_valid_str(), "Invalid")

    def test_contain_cer_identity(self):
        provision = self._provision()
        certificates = [FakeCertificate("AAA"), FakeCertificate("BBB")]
        with patch.object(
            EProvision,
            "developer_certificates",
            new_callable=PropertyMock,
            return_value=certificates,
        ):
            self.assertTrue(provision.contain_cer_identity("BBB"))
            self.assertFalse(provision.contain_cer_identity("CCC"))

    def test_export_and_convert_files(self):
        provision = self._provision()
        entitlements_path = self.root / "entitlements.plist"
        plist_path = self.root / "profile.plist"

        provision.export_entitlements_file(str(entitlements_path))
        provision.convert_to_plist_file(str(plist_path))

        self.assertEqual(
            plistlib.loads(entitlements_path.read_bytes()),
            self.profile_data["Entitlements"],
        )
        self.assertTrue(plist_path.read_text(encoding="ascii").startswith("<?xml"))
        self.assertEqual(os.path.basename(plist_path), "profile.plist")


if __name__ == "__main__":
    unittest.main()