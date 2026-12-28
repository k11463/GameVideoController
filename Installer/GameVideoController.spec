# -*- mode: python ; coding: utf-8 -*-


a = Analysis(
    ['E:\\Users\\Desktop\\GameVideoController\\Installer\\manager.py'],
    pathex=[],
    binaries=[],
    datas=[('E:\\Users\\Desktop\\GameVideoController\\Assets\\app.ico', 'Assets'), ('E:\\Users\\Desktop\\GameVideoController\\Installer\\install.ps1', 'Installer'), ('E:\\Users\\Desktop\\GameVideoController\\Installer\\uninstall.ps1', 'Installer'), ('E:\\Users\\Desktop\\GameVideoController\\ChromeExtension', 'ChromeExtension'), ('E:\\Users\\Desktop\\GameVideoController\\Build\\native_host.exe', 'Build')],
    hiddenimports=[],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[],
    noarchive=False,
)
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.datas,
    [],
    name='GameVideoController',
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
    icon=['E:\\Users\\Desktop\\GameVideoController\\Assets\\app.ico'],
)
