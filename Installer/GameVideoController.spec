# -*- mode: python ; coding: utf-8 -*-


a = Analysis(
    ['E:/Users/Desktop/GameVideoControllerDev/Installer/manager.py'],
    pathex=[],
    binaries=[],
    datas=[('E:/Users/Desktop/GameVideoControllerDev/Assets/app.ico', 'Assets'), ('E:/Users/Desktop/GameVideoControllerDev/Installer/install.ps1', 'Installer'), ('E:/Users/Desktop/GameVideoControllerDev/Installer/uninstall.ps1', 'Installer'), ('E:/Users/Desktop/GameVideoControllerDev/ChromeExtension', 'ChromeExtension'), ('E:/Users/Desktop/GameVideoControllerDev/Build/native_host.exe', 'Build'), ('E:/Users/Desktop/GameVideoControllerDev/Build/hotkey_worker.exe', 'Build')],
    hiddenimports=['chrome_setup', 'pywinauto', 'comtypes.client'],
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
    icon=['E:/Users/Desktop/GameVideoControllerDev/Assets/app.ico'],
)
