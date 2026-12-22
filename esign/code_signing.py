import asyncio
import os
import plistlib
import tempfile
from pathlib import Path
from typing import Awaitable, Callable, Dict, List, Optional, Sequence, Tuple

from esign.econfig import ConfigHandler
from esign.elogger import Logger
from esign.exceptions import CodeSigningError


ProcessResult = Tuple[int, bytes, bytes]
ProcessRunner = Callable[[Sequence[str]], Awaitable[ProcessResult]]


class CodeSigning:
    """Sign every nested code object in an app bundle.

    The public interface deliberately hides bundle discovery, dependency order,
    per-bundle entitlements and command execution from callers.
    """

    _BUNDLE_EXTENSIONS = {".app", ".appex", ".xctest", ".framework"}
    _ENTITLEMENT_KEYS_FOR_NESTED_BUNDLES = {
        "application-identifier",
        "com.apple.developer.team-identifier",
        "keychain-access-groups",
        "com.apple.security.application-groups",
        "get-task-allow",
    }

    def __init__(self, config: ConfigHandler, process_runner: Optional[ProcessRunner] = None):
        self.config = config
        self.logger = Logger()
        self._process_runner = process_runner or self._run_process

    async def sign_all(self, app_path: str, identity: str, entitlements_path: str):
        """Sign an app and all nested bundles/dylibs, then verify each signature."""
        try:
            app_path = os.path.abspath(app_path)
            if not os.path.isdir(app_path):
                raise CodeSigningError(f"App bundle does not exist: {app_path}")
            if not identity:
                raise CodeSigningError("Signing identity is empty")
            if not os.path.isfile(entitlements_path):
                raise CodeSigningError(f"Entitlements file does not exist: {entitlements_path}")

            with open(entitlements_path, "rb") as entitlements_file:
                base_entitlements = plistlib.load(entitlements_file)
            if not isinstance(base_entitlements, dict):
                raise CodeSigningError("Entitlements file must contain a dictionary")

            code_objects = self._discover_code_objects(app_path)
            if not code_objects:
                raise CodeSigningError(f"No code objects found in app bundle: {app_path}")

            with tempfile.TemporaryDirectory(prefix="esign-entitlements-") as temp_dir:
                for index, code_object in enumerate(code_objects):
                    bundle_entitlements = self._entitlements_for(
                        code_object, base_entitlements
                    )
                    if bundle_entitlements is None:
                        await self._codesign(code_object, identity, None)
                    else:
                        bundle_entitlements_path = os.path.join(
                            temp_dir, f"entitlements-{index}.plist"
                        )
                        with open(bundle_entitlements_path, "wb") as entitlements_file:
                            plistlib.dump(bundle_entitlements, entitlements_file)
                        await self._codesign(
                            code_object, identity, bundle_entitlements_path
                        )
                    await self._verify(code_object)
        except CodeSigningError:
            raise
        except Exception as exc:
            raise CodeSigningError(f"Code signing failed: {exc}") from exc

    def _discover_code_objects(self, app_path: str) -> List[str]:
        """Return code objects in dependency-first, deterministic order."""
        ordered: List[str] = []

        def visit(directory: str) -> None:
            try:
                entries = sorted(os.scandir(directory), key=lambda entry: entry.name)
            except OSError as exc:
                raise CodeSigningError(f"Cannot scan bundle directory {directory}: {exc}") from exc

            for entry in entries:
                if entry.is_symlink():
                    continue
                if entry.is_dir(follow_symlinks=False):
                    suffix = Path(entry.name).suffix.lower()
                    if suffix in self._BUNDLE_EXTENSIONS:
                        visit(entry.path)
                        ordered.append(entry.path)
                    else:
                        visit(entry.path)
                elif entry.is_file(follow_symlinks=False) and entry.name.lower().endswith(".dylib"):
                    ordered.append(entry.path)

        visit(app_path)
        if Path(app_path).suffix.lower() in self._BUNDLE_EXTENSIONS:
            ordered.append(app_path)
        return ordered

    def _entitlements_for(
        self, code_object: str, base_entitlements: Dict
    ) -> Optional[Dict]:
        suffix = Path(code_object).suffix.lower()
        if suffix not in {".app", ".appex", ".xctest"}:
            return None

        bundle_id = self._get_bundle_id(code_object)
        base_application_id = self._get_base_application_id(base_entitlements)
        application_id = self._application_id_for(base_application_id, bundle_id)
        uses_wildcard_profile = base_application_id.endswith(".*")

        if suffix == ".app":
            entitlements = dict(base_entitlements)
            entitlements["application-identifier"] = application_id
            if uses_wildcard_profile:
                entitlements["keychain-access-groups"] = [application_id]
            return entitlements

        entitlements = {
            key: value
            for key, value in base_entitlements.items()
            if key in self._ENTITLEMENT_KEYS_FOR_NESTED_BUNDLES
        }
        entitlements["application-identifier"] = application_id
        if uses_wildcard_profile:
            entitlements["keychain-access-groups"] = [application_id]
        return entitlements

    def _get_bundle_id(self, bundle_path: str) -> str:
        info_path = os.path.join(bundle_path, "Info.plist")
        try:
            with open(info_path, "rb") as info_file:
                info = plistlib.load(info_file)
        except Exception as exc:
            raise CodeSigningError(f"Cannot read bundle Info.plist {info_path}: {exc}") from exc

        bundle_id = info.get("CFBundleIdentifier")
        if not isinstance(bundle_id, str) or not bundle_id:
            raise CodeSigningError(f"CFBundleIdentifier is missing in {info_path}")
        return bundle_id

    @staticmethod
    def _get_base_application_id(entitlements: Dict) -> str:
        application_id = entitlements.get("application-identifier")
        if not isinstance(application_id, str) or not application_id:
            raise CodeSigningError(
                "Provisioning profile entitlements missing application-identifier"
            )
        return application_id

    def _application_id_for(self, base_application_id: str, bundle_id: str) -> str:
        """Return the application-identifier permitted by the profile.

        A profile with a concrete App ID can only authorize that exact App ID.
        Rewriting it to match the bundle's own identifier produces entitlements
        the profile does not allow. Only wildcard profiles (TEAM.prefix.*) can
        be specialized per bundle, and the bundle ID must stay within the
        wildcard's prefix.
        """
        if not base_application_id.endswith(".*"):
            return base_application_id

        app_id_prefix, pattern = base_application_id.split(".", 1)
        if pattern != "*":
            allowed_prefix = pattern[:-1]
            if not bundle_id.startswith(allowed_prefix) or bundle_id == allowed_prefix:
                raise CodeSigningError(
                    f"Bundle ID '{bundle_id}' is not allowed by provisioning profile "
                    f"App ID '{base_application_id}'"
                )
        return f"{app_id_prefix}.{bundle_id}"

    async def _codesign(
        self, path: str, identity: str, entitlements_path: Optional[str]
    ) -> None:
        command = ["codesign", "-f", "-s", identity]
        if entitlements_path:
            command.extend(["--no-strict", "--entitlements", entitlements_path])
        command.append(path)
        await self._run_command(command, f"sign {path}")

    async def _verify(self, path: str) -> None:
        command = ["codesign", "--verify", "--verbose=2", path]
        await self._run_command(command, f"verify {path}")

    async def _run_command(self, command: List[str], action: str) -> None:
        returncode, stdout, stderr = await self._process_runner(command)
        if returncode != 0:
            error_text = stderr.decode("utf-8", errors="replace").strip()
            if not error_text:
                error_text = stdout.decode("utf-8", errors="replace").strip()
            raise CodeSigningError(
                f"Code signing failed while attempting to {action}: {error_text}"
            )
        self.logger.default(f"Successfully signed and verified: {os.path.basename(command[-1])}")

    @staticmethod
    async def _run_process(command: Sequence[str]) -> ProcessResult:
        process = await asyncio.create_subprocess_exec(
            *command,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        stdout, stderr = await process.communicate()
        return process.returncode, stdout, stderr
