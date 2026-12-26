# -*- mode: python ; coding: utf-8 -*-


from PyInstaller.utils.win32.versioninfo import (
    VSVersionInfo, FixedFileInfo, StringFileInfo, StringTable, StringStruct, VarFileInfo, VarStruct
)

version_info = VSVersionInfo(
    ffi=FixedFileInfo(filevers=(1, 3, 0, 0), prodvers=(1, 3, 0, 0),
                      mask=0x3f, flags=0, OS=0x40004, fileType=1, subtype=0, date=(0, 0)),
    kids=[StringFileInfo([StringTable("080404B0", [
        StringStruct("ProductName", "天科校网"),
        StringStruct("FileDescription", "天津科技大学校园网一键登录"),
        StringStruct("FileVersion", "1.3.0.0"),
        StringStruct("ProductVersion", "1.3"),
    ])]), VarFileInfo([VarStruct("Translation", [2052, 1200])])],
)

a = Analysis(
    ['tust_campus_login_windows.py'],
    pathex=[],
    binaries=[],
    datas=[('assets/desktop/' + name + '*.png', 'assets/desktop')
           for name in ('github', 'eye', 'hidden', 'up', 'down', 'wifi', 'wired', 'logout', 'refresh', 'check')]
          + [('assets/desktop/tust.ico','assets/desktop'), ('assets/desktop/campus.jpg','assets/desktop')],
    hiddenimports=[],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=['PIL', 'numpy'],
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
    name='Windows-tust-net',
    version=version_info,
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=True,
    upx_exclude=[],
    runtime_tmpdir=None,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    icon=['assets/desktop/tust.ico'],
)

