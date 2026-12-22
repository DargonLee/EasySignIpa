import asyncio
import os
import plistlib
import shutil
from esign.econfig import ConfigHandler
from esign.elogger import Logger
from esign.exceptions import DylibInjectionError

class DylibInjector:
    def __init__(self, config: ConfigHandler):
        self.config = config
        self.logger = Logger()

    async def inject(self, app_path: str, paths: list):
        self.logger.info(f"Injecting dynamic libraries: {paths}")
        try:
            executable_path = self._get_executable_path(app_path)
            await self._remove_existing_signature(executable_path)
            for path in paths:
                if path.endswith('.dylib'):
                    await self._inject_dylib(executable_path, path)
                elif path.endswith('.framework'):
                    await self._inject_framework(executable_path, path)
                else:
                    raise DylibInjectionError(f"Unsupported file type: {path}")
        except Exception as e:
            raise DylibInjectionError(f"Failed to inject dynamic library: {str(e)}")
    def _get_executable_path(self, app_path: str) -> str:
        plist_path = os.path.join(app_path, 'Info.plist')
        try:
            with open(plist_path, 'rb') as plist_file:
                info = plistlib.load(plist_file)
        except Exception as exc:
            raise DylibInjectionError(
                f"Failed to read app Info.plist {plist_path}: {exc}"
            ) from exc

        executable_name = info.get('CFBundleExecutable')
        if not isinstance(executable_name, str) or not executable_name:
            raise DylibInjectionError(
                f"CFBundleExecutable is missing in {plist_path}"
            )
        return os.path.join(app_path, executable_name)

    async def _remove_existing_signature(self, executable_path: str) -> None:
        # optool edits load commands in place, which can corrupt an existing
        # embedded code signature and make the later codesign call fail with
        # "object file format unrecognized, invalid, or unsuitable".
        # Strip the old signature first so optool works on a clean Mach-O.
        process = await asyncio.create_subprocess_exec(
            'codesign',
            '--remove-signature',
            executable_path,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        stdout, stderr = await process.communicate()
        if process.returncode != 0:
            self.logger.warning(
                f"Failed to remove existing signature from {executable_path}: "
                f"{stderr.decode(errors='replace').strip()}"
            )

    async def _inject_framework(self, executable_path: str, framework_path: str):
        frameworks_dir = os.path.join(os.path.dirname(executable_path), 'Frameworks')
        if not os.path.exists(frameworks_dir):
            os.makedirs(frameworks_dir)
        
        destination_path = os.path.join(frameworks_dir, os.path.basename(framework_path))
        if os.path.exists(destination_path):
            os.remove(destination_path)
        
        shutil.copytree(framework_path, destination_path)

        optool_path = self.config.get_tool_path('optool')
        framework_name = os.path.basename(framework_path)
        cmd = [
            optool_path,
            'install',
            '-c',
            'load',
            '-p',
            f'@executable_path/Frameworks/{framework_name}/{framework_name[:-10]}',
            '-t',
            executable_path,
        ]
        process = await asyncio.create_subprocess_exec(
            *cmd, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE
        )
        stdout, stderr = await process.communicate()

        if process.returncode != 0:
            error_text = stderr.decode(errors="replace").strip() or stdout.decode(errors="replace").strip()
            raise DylibInjectionError(f"Injection failed for {framework_path}: {error_text}")
        self.logger.info(f"Successfully injected framework: {framework_name}")

    async def _inject_dylib(self, executable_path: str, dylib_path: str):
        dylib_name = os.path.basename(dylib_path)
        destination_path = os.path.join(os.path.dirname(executable_path), dylib_name)
        if os.path.exists(destination_path):
            os.remove(destination_path)
        shutil.copy(dylib_path, destination_path)
        
        optool_path = self.config.get_tool_path('optool')
        cmd = [
            optool_path,
            'install',
            '-c',
            'load',
            '-p',
            f'@executable_path/{os.path.basename(dylib_path)}',
            '-t',
            executable_path,
        ]
        process = await asyncio.create_subprocess_exec(
            *cmd, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE
        )
        stdout, stderr = await process.communicate()
        
        if process.returncode != 0:
            error_text = stderr.decode(errors="replace").strip() or stdout.decode(errors="replace").strip()
            raise DylibInjectionError(f"Injection failed for {dylib_name}: {error_text}")
        self.logger.info(f"Successfully injected dynamic library: {dylib_name}")