import asyncio
import os
import plistlib
import stat
import tempfile
import zipfile
from pathlib import Path
from typing import Optional

from esign.econfig import ConfigHandler
from esign.elogger import Logger
from esign.exceptions import IPAPackagingError


class IPAPackager:
    """Atomically package a Payload directory as an IPA."""

    def __init__(self, config: ConfigHandler):
        self.config = config
        self.logger = Logger()

    async def package(
        self,
        payload_path: str,
        output_path: str,
        executable_name: Optional[str] = None,
    ) -> str:
        """Package payload_path and return the final IPA path.

        output_path may be either an .ipa file or a directory. Existing output is
        replaced only after a complete archive has been written successfully.
        """
        self.logger.info("Start package ipa")
        try:
            payload_path = os.path.abspath(payload_path)
            if not os.path.isdir(payload_path):
                raise IPAPackagingError(f"Payload directory does not exist: {payload_path}")

            final_path = self._resolve_output_path(
                payload_path, output_path, executable_name
            )
            output_dir = os.path.dirname(final_path)
            os.makedirs(output_dir, exist_ok=True)

            temp_path = None
            try:
                with tempfile.NamedTemporaryFile(
                    mode="wb",
                    dir=output_dir,
                    prefix=".esign-ipa-",
                    suffix=".tmp",
                    delete=False,
                ) as temp_file:
                    temp_path = temp_file.name
                await asyncio.to_thread(self._zip_payload, payload_path, temp_path)
                os.chmod(temp_path, 0o644)
                os.replace(temp_path, final_path)
            finally:
                if temp_path and os.path.exists(temp_path):
                    os.remove(temp_path)

            self.logger.default(f"ipa successfully packaged: {final_path}")
            return final_path
        except IPAPackagingError:
            raise
        except FileNotFoundError as exc:
            raise IPAPackagingError(f"Packaging failed, file not found: {exc}") from exc
        except PermissionError as exc:
            raise IPAPackagingError(f"Packaging failed, cannot write output: {exc}") from exc
        except Exception as exc:
            raise IPAPackagingError(f"ipa packaging failed: {exc}") from exc

    def _resolve_output_path(
        self,
        payload_path: str,
        output_path: str,
        executable_name: Optional[str],
    ) -> str:
        output_path = os.path.abspath(os.path.expanduser(output_path))
        if output_path.lower().endswith(".ipa"):
            return output_path

        if executable_name:
            output_name = f"{executable_name}_signed.ipa"
        else:
            app_name = self._find_app_name(payload_path)
            output_name = f"{app_name}_signed.ipa"
        return os.path.join(output_path, output_name)

    def _find_app_name(self, payload_path: str) -> str:
        candidates = sorted(
            path
            for path in Path(payload_path).glob("*.app")
            if path.is_dir()
        )
        if not candidates:
            raise IPAPackagingError(f"No .app bundle found in payload: {payload_path}")

        app_path = candidates[0]
        info_path = app_path / "Info.plist"
        if info_path.is_file():
            try:
                with info_path.open("rb") as info_file:
                    info = plistlib.load(info_file)
                executable_name = info.get("CFBundleExecutable")
                if isinstance(executable_name, str) and executable_name:
                    return executable_name
            except Exception:
                pass
        return app_path.stem

    def _zip_payload(self, payload_path: str, output_path: str) -> None:
        parent_dir = os.path.dirname(payload_path)
        payload_name = os.path.basename(payload_path)
        if payload_name != "Payload":
            raise IPAPackagingError("Payload directory must be named 'Payload'")

        with zipfile.ZipFile(output_path, "w", zipfile.ZIP_DEFLATED) as ipa_zip:
            for root, dirs, files in os.walk(payload_path, followlinks=False):
                dirs.sort()
                files.sort()
                for directory in list(dirs):
                    directory_path = os.path.join(root, directory)
                    if os.path.islink(directory_path):
                        self._write_symlink(ipa_zip, directory_path, parent_dir)
                        dirs.remove(directory)

                for filename in files:
                    file_path = os.path.join(root, filename)
                    if os.path.islink(file_path):
                        self._write_symlink(ipa_zip, file_path, parent_dir)
                    else:
                        arcname = os.path.relpath(file_path, parent_dir)
                        ipa_zip.write(file_path, arcname)

    @staticmethod
    def _write_symlink(
        archive: zipfile.ZipFile, link_path: str, parent_dir: str
    ) -> None:
        arcname = os.path.relpath(link_path, parent_dir)
        info = zipfile.ZipInfo(arcname)
        info.create_system = 3
        info.external_attr = (stat.S_IFLNK | 0o777) << 16
        archive.writestr(info, os.readlink(link_path).encode("utf-8"))
