# -*- mode: python ; coding: utf-8 -*-
import re
from PyInstaller.utils.win32.versioninfo import (FixedFileInfo, StringFileInfo, StringStruct, StringTable,
                                                 VarFileInfo, VarStruct, VSVersionInfo)

# File properties shown by Windows Explorer, from VERSION in main.py (the release workflow checks it matches the tag).
VERSION = re.search(r'^VERSION = "(\d+)\.(\d+)\.(\d+)"', open('main.py', encoding='utf-8').read(), re.M)
NUMBERS = tuple(int(n) for n in VERSION.groups()) + (0,)
TEXT = '.'.join(VERSION.groups())
version_info = VSVersionInfo(
    ffi=FixedFileInfo(filevers=NUMBERS, prodvers=NUMBERS),
    kids=[
        StringFileInfo([StringTable('040904B0', [
            StringStruct('CompanyName', 'malvinarum'),
            StringStruct('FileDescription', 'PlexRPC - Discord Rich Presence for Plex'),
            StringStruct('FileVersion', TEXT),
            StringStruct('InternalName', 'PlexRPC'),
            StringStruct('LegalCopyright', 'GPL-3.0 - github.com/malvinarum/Plex-Rich-Presence'),
            StringStruct('OriginalFilename', 'PlexRPC.exe'),
            StringStruct('ProductName', 'PlexRPC'),
            StringStruct('ProductVersion', TEXT),
        ])]),
        VarFileInfo([VarStruct('Translation', [0x0409, 1200])]),
    ],
)


a = Analysis(
    ['main.py'],
    pathex=[],
    binaries=[],
    datas=[('assets', 'assets')],
    hiddenimports=['_overlapped', '_socket', 'asyncio'],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[],
    noarchive=False,
    optimize=0,
)
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.datas,
    [],
    name='PlexRPC',
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,  # UPX-packed exes are a common antivirus false-positive trigger
    upx_exclude=[],
    runtime_tmpdir=None,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    icon=['assets\\icon.ico'],
    version=version_info,
)
