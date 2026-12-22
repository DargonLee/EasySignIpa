import json
import os
import plistlib
import tempfile
from pathlib import Path
from typing import Any, Dict, Iterable

from esign.elogger import Logger
from esign.exceptions import AppInfoManagerError


class AppInfoManager:
    """Read and atomically mutate an app bundle's metadata."""

    _NESTED_BUNDLE_EXTENSIONS = {".app", ".appex", ".xctest"}

    def __init__(self, prepared_app_path: str):
        self.prepared_app_path = os.path.abspath(prepared_app_path)
        self.info_plist_file_path = os.path.join(self.prepared_app_path, "Info.plist")
        if not os.path.isfile(self.info_plist_file_path):
            raise AppInfoManagerError("Info.plist path does not exist")
        self.plugins_dir = os.path.join(self.prepared_app_path, "PlugIns")
        self.extensions_dir = os.path.join(self.prepared_app_path, "Extensions")
        self.logger = Logger()

    def print_info_plist_content(self):
        self.logger.info("App info plist content")
        plist_content = self._load_plist(self.info_plist_file_path)
        print(json.dumps(plist_content, indent=4, ensure_ascii=False))

    def print_app_info(self):
        self.logger.info("App info")
        bundle_info = {
            "BundleName": self.get_bundle_name(),
            "BundleID": self.get_bundle_id(),
            "ShortVersion": self.get_short_version(),
            "ExecutableName": self.get_executable_name(),
            "BundleVersion": self.get_bundle_version(),
        }
        for key, value in bundle_info.items():
            self.logger.default(f"{key}: {value}")

    def modify_bundle_id(self, new_bundle_id: str):
        if not new_bundle_id:
            raise AppInfoManagerError("New bundle ID cannot be empty")
        old_bundle_id = self.get_bundle_id()
        self._set_plist_value(
            self.info_plist_file_path, "CFBundleIdentifier", new_bundle_id
        )
        self._update_nested_bundle_ids(old_bundle_id, new_bundle_id)
        self.logger.default(f"Bundle ID modified: {old_bundle_id} to {new_bundle_id}")

    def modify_bundle_name(self, new_bundle_name: str):
        if not new_bundle_name:
            raise AppInfoManagerError("New bundle name cannot be empty")
        old_bundle_name = self.get_bundle_name()
        self._set_plist_value(
            self.info_plist_file_path, "CFBundleName", new_bundle_name
        )
        self.logger.default(f"Bundle name modified: {old_bundle_name} to {new_bundle_name}")

    def delete_support_devices(self):
        self._delete_item_value(self.info_plist_file_path, "UISupportedDevices")
        self.logger.default("Deleting: Info.plist: UISupportedDevices")

    def read_info_content(self) -> Dict[str, Any]:
        return self._load_plist(self.info_plist_file_path)

    def get_executable_name(self) -> str:
        return self._get_plist_value(self.info_plist_file_path, "CFBundleExecutable")

    def get_executable_path(self) -> str:
        return os.path.join(self.prepared_app_path, self.get_executable_name())

    def get_bundle_name(self) -> str:
        return self._get_plist_value(self.info_plist_file_path, "CFBundleName")

    def get_bundle_id(self) -> str:
        return self._get_plist_value(self.info_plist_file_path, "CFBundleIdentifier")

    def get_short_version(self) -> str:
        return self._get_plist_value(
            self.info_plist_file_path, "CFBundleShortVersionString"
        )

    def get_bundle_version(self) -> str:
        return self._get_plist_value(self.info_plist_file_path, "CFBundleVersion")

    def _update_nested_bundle_ids(self, old_bundle_id: str, new_bundle_id: str):
        for nested_bundle in self._find_nested_bundles():
            nested_info = os.path.join(nested_bundle, "Info.plist")
            if not os.path.isfile(nested_info):
                raise AppInfoManagerError(
                    f"Info.plist for nested bundle does not exist: {nested_info}"
                )

            nested_bundle_id = self._get_plist_value(
                nested_info, "CFBundleIdentifier"
            )
            suffix = self._relative_bundle_suffix(
                old_bundle_id, nested_bundle_id, nested_bundle
            )
            new_nested_bundle_id = f"{new_bundle_id}.{suffix}"
            self._set_plist_value(
                nested_info, "CFBundleIdentifier", new_nested_bundle_id
            )
            self.logger.default(
                f"Bundle ID for {os.path.basename(nested_bundle)} modified: "
                f"{nested_bundle_id} => {new_nested_bundle_id}"
            )

    def _find_nested_bundles(self) -> Iterable[str]:
        for root, dirs, _files in os.walk(self.prepared_app_path):
            dirs.sort()
            for directory in list(dirs):
                if Path(directory).suffix.lower() in self._NESTED_BUNDLE_EXTENSIONS:
                    bundle_path = os.path.join(root, directory)
                    yield bundle_path
                    dirs.remove(directory)

    @staticmethod
    def _relative_bundle_suffix(
        old_bundle_id: str, nested_bundle_id: str, nested_bundle: str
    ) -> str:
        prefix = f"{old_bundle_id}."
        if nested_bundle_id.startswith(prefix):
            suffix = nested_bundle_id[len(prefix):]
            if suffix:
                return suffix

        # XCTest bundles commonly do not share the runner's full bundle prefix.
        # Use their package name as a stable, valid final identifier segment.
        package_name = Path(nested_bundle).stem
        if package_name:
            return package_name

        nested_suffix = nested_bundle_id.rsplit(".", 1)[-1]
        if nested_suffix:
            return nested_suffix
        raise AppInfoManagerError(
            f"Cannot derive nested bundle ID suffix for {nested_bundle}"
        )

    def _load_plist(self, plist_path: str) -> Dict[str, Any]:
        try:
            with open(plist_path, "rb") as plist_file:
                content = plistlib.load(plist_file)
        except Exception as exc:
            raise AppInfoManagerError(f"Failed to read plist {plist_path}: {exc}") from exc
        if not isinstance(content, dict):
            raise AppInfoManagerError(f"Plist root must be a dictionary: {plist_path}")
        return content

    def _save_plist(self, plist_path: str, content: Dict[str, Any]) -> None:
        temp_path = None
        try:
            with tempfile.NamedTemporaryFile(
                mode="wb",
                dir=os.path.dirname(plist_path),
                prefix=".esign-plist-",
                delete=False,
            ) as temp_file:
                temp_path = temp_file.name
                plistlib.dump(content, temp_file)
                temp_file.flush()
                os.fsync(temp_file.fileno())
            os.replace(temp_path, plist_path)
        except Exception as exc:
            if temp_path and os.path.exists(temp_path):
                os.remove(temp_path)
            raise AppInfoManagerError(f"Failed to write plist {plist_path}: {exc}") from exc

    def _set_plist_value(self, plist_path: str, key: str, value: Any) -> None:
        content = self._load_plist(plist_path)
        content[key] = value
        self._save_plist(plist_path, content)

    def _get_plist_value(self, plist_path: str, key: str) -> Any:
        content = self._load_plist(plist_path)
        if key not in content:
            raise AppInfoManagerError(f"Plist key does not exist: {key} in {plist_path}")
        return content[key]

    def _delete_item_value(self, plist_path: str, key: str) -> None:
        content = self._load_plist(plist_path)
        if key in content:
            del content[key]
            self._save_plist(plist_path, content)
