# -*- mode: python ; coding: utf-8 -*-


a = Analysis(
    ['main.py'],
    pathex=[],
    binaries=[('tisgrabber_x64.dll', '.'), ('TIS_UDSHL11_x64.dll', '.'), ('C:\\Users\\tamadate\\anaconda3\\Library\\bin\\liblzma.dll', '.'), ('C:\\Users\\tamadate\\anaconda3\\Library\\bin\\libbz2.dll', '.'), ('C:\\Users\\tamadate\\anaconda3\\Library\\bin\\ffi.dll', '.')],
    datas=[('device.xml', '.')],
    hiddenimports=[],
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
    [],
    exclude_binaries=True,
    name='CameraControlService',
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=True,
    console=True,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
)
coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=True,
    upx_exclude=[],
    name='CameraControlService',
)
