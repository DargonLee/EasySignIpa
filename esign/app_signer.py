import asyncio
import datetime
import os
from typing import Dict

from esign.app_preparation import AppPreparation
from esign.code_signing import CodeSigning
from esign.econfig import ConfigHandler
from esign.dylib_injector import DylibInjector
from esign.entitlements_manager import EntitlementsManager
from esign.ipa_packager import IPAPackager
from esign.elogger import Logger
from esign.app_info_manager import AppInfoManager
from esign.app_installer import AppInstaller
from esign.symbol_restorer import SymbolRestorer
from esign.encryption_checker import EncryptionChecker
from esign.eprovision import EProvision
from esign.exceptions import ESignError

class AppSigner:
    def __init__(self, config: ConfigHandler):
        self.config = config
        self.logger = Logger()
        self.app_preparer = AppPreparation(config)
        self.code_signer = CodeSigning(config)
        self.dylib_injector = DylibInjector(config)
        self.entitlements_manager = EntitlementsManager(config)
        self.ipa_packager = IPAPackager(config)
        self.app_installer = AppInstaller(config)
        self.symbol_restorer = SymbolRestorer(config)
        self.encryption_checker = EncryptionChecker(config)

    async def resign(self, app_path: str, options: Dict[str, any]):
        try:
            payload_path, prepared_app_path = await self.app_preparer.prepare(app_path, options.get('no_clear_plugins'))
            app_info_printer = AppInfoManager(prepared_app_path)
            original_bundle_id = app_info_printer.get_bundle_id()
            app_info_printer.delete_support_devices()
            executable_name = app_info_printer.get_executable_name()
            executable_path = os.path.join(prepared_app_path, executable_name)

            # 检查主应用可执行文件是否加密
            await self.encryption_checker.check_encryption(executable_path, prepared_app_path)

            if options.get('bundle_id'):
                app_info_printer.modify_bundle_id(options['bundle_id'])

            if options.get('bundle_name'):
                app_info_printer.modify_bundle_name(options['bundle_name'])

            if options.get('inject_dylibs'):
                await self.dylib_injector.inject(prepared_app_path, options['inject_dylibs'])

            if options.get('restore_symbol'):
                await self.symbol_restorer.restore(executable_path)

            # 获取签名信息
            identity = self.config.get_release_identity() if options.get('release') else self.config.get_debug_identity()
            provisioning_profile = self.config.get_release_mobileprovision_path() if options.get('release') else self.config.get_debug_mobileprovision_path()
            self._validate_bundle_id_change(
                original_bundle_id,
                options.get('bundle_id'),
                provisioning_profile,
                bool(options.get('install') or options.get('reinstall')),
            )
            entitlements_path = await self.entitlements_manager.process(identity, prepared_app_path, provisioning_profile)
            
            # 签名所有文件
            await self.code_signer.sign_all(prepared_app_path, identity, entitlements_path)
            
            if options.get('output_path'):
                await self.ipa_packager.package(payload_path, options['output_path'], executable_name)

            if options.get('print_info'):
                app_info_printer.print_info_plist_content()
            
            app_info_printer.print_app_info()

            if options.get('install') or options.get('reinstall'):
                await self.app_installer.install(prepared_app_path, options.get('install'), options.get('reinstall'), options.get('device_id'))

            self.logger.info(f"Sign ipa done {datetime.datetime.now().strftime('%Y-%m-%d %H:%M:%S')}")
        except Exception as e:
            self.logger.error(f"{str(e)}")
            if isinstance(e, ESignError):
                raise
            raise ESignError(str(e)) from e

    def _validate_bundle_id_change(
        self,
        original_bundle_id: str,
        new_bundle_id: str,
        provisioning_profile: str,
        installing: bool,
    ) -> None:
        if not new_bundle_id or new_bundle_id == original_bundle_id:
            return

        profile_app_id = EProvision(provisioning_profile).app_id()
        if profile_app_id.endswith(".*") or new_bundle_id != profile_app_id:
            return

        message = (
            f"Bundle ID '{new_bundle_id}' equals the provisioning profile App ID "
            f"'{profile_app_id}'. Installing this app would overwrite the existing "
            "app with that bundle ID. Remove --bundle_id to keep the app's original "
            "bundle ID, or use a wildcard/dedicated provisioning profile."
        )
        if installing:
            raise ESignError(message)
        self.logger.warning(message)

    def run(self, app_path: str, options: Dict[str, any]):
        asyncio.run(self.resign(app_path, options))