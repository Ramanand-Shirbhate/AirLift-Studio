# -*- mode: python ; coding: utf-8 -*-
import os
import sys
from PyInstaller.utils.hooks import collect_data_files, copy_metadata

ROOT_DIR = os.path.abspath(os.path.dirname(SPEC)) if 'SPEC' in globals() else os.getcwd()

datas = [('frontend', 'frontend')]
datas += collect_data_files('botocore')
datas += copy_metadata('botocore')

hiddenimports = [
    'serial.tools.list_ports',
    'keyring',
    'keyring.backends',
    'keyring.backends.Windows',
    'keyring.backends.macOS',
    'keyring.backends.SecretService',
    'cryptography',
    'cryptography.hazmat.primitives.ciphers.aead',
    'cryptography.hazmat.primitives.kdf.pbkdf2',
    'backend',
    'backend.platform_utils',
    'backend.secrets',
    'backend.security',
    'backend.pinggy_mgr',
    'backend.updater',
    'backend.routes',
    'backend.routes.pages',
    'backend.routes.auth_routes',
    'backend.routes.build_routes',
    'backend.routes.ota_routes',
    'backend.routes.serial_routes',
    'backend.routes.library_routes',
    'backend.routes.collab_routes',
    'backend.routes.settings_routes',
    'backend.routes.update_routes',
]

if sys.platform.startswith('linux'):
    hiddenimports.extend([
        'gi',
        'gi.repository.Gtk',
        'gi.repository.WebKit2',
        'gi.repository.GLib',
        'gi.repository.GObject',
        'gi.repository.Gio',
        'webview.platforms.gtk',
    ])

a = Analysis(
    [os.path.join(ROOT_DIR, 'app.py')],
    pathex=[ROOT_DIR],
    binaries=[],
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[],
    noarchive=False,
    optimize=0,
)
pyz = PYZ(a.pure)

if sys.platform == 'darwin':
    exe = EXE(
        pyz,
        a.scripts,
        [],
        exclude_binaries=True,
        name='AirLift_Studio',
        debug=False,
        bootloader_ignore_signals=False,
        strip=False,
        upx=False,
        console=False,
        disable_windowed_traceback=False,
        target_arch=None,
        codesign_identity=None,
        entitlements_file=None,
    )
    coll = COLLECT(
        exe,
        a.binaries,
        a.datas,
        strip=False,
        upx=False,
        name='AirLift_Studio',
    )
    _icns = os.path.join(ROOT_DIR, 'frontend', 'static', 'icons', 'airlift.icns')
    _icon_arg = _icns if os.path.isfile(_icns) else None
    app = BUNDLE(
        coll,
        name='AirLift Studio.app',
        icon=_icon_arg,
        bundle_identifier='studio.airlift.desktop',
        info_plist={
            'CFBundleDisplayName': 'AirLift Studio',
            'CFBundleName': 'AirLift Studio',
            'CFBundleShortVersionString': '2.0.3',
            'CFBundleVersion': '2.0.3',
            'NSHighResolutionCapable': True,
        },
    )
elif sys.platform.startswith('linux'):
    exe = EXE(
        pyz,
        a.scripts,
        a.binaries,
        a.datas,
        [],
        name='AirLift_Studio',
        debug=False,
        bootloader_ignore_signals=False,
        strip=False,
        upx=False,
        runtime_tmpdir=None,
        console=False,
        disable_windowed_traceback=False,
        target_arch=None,
        codesign_identity=None,
        entitlements_file=None,
    )
else:
    exe = EXE(
        pyz,
        a.scripts,
        a.binaries,
        a.datas,
        [],
        name='AirLift_Studio',
        debug=False,
        bootloader_ignore_signals=False,
        strip=False,
        upx=True,
        upx_exclude=[],
        runtime_tmpdir=None,
        console=False,
        icon=os.path.join(ROOT_DIR, 'frontend', 'static', 'icons', 'airlift.ico'),
        disable_windowed_traceback=False,
        argv_emulation=False,
        target_arch=None,
        codesign_identity=None,
        entitlements_file=None,
    )
