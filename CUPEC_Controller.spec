# -*- mode: python ; coding: utf-8 -*-
from PyInstaller.utils.hooks import collect_data_files
from PyInstaller.utils.hooks import collect_submodules

datas = [('c:/Users/16866/Documents/CUPEC_2026/host_app/app', 'app'), ('c:/Users/16866/Documents/CUPEC_2026/host_app/纸飞机.png', '.')]
hiddenimports = ['serial.tools.list_ports', 'numpy', 'numpy._core.multiarray', 'numpy.linalg._linalg', 'app.models.baseline', 'qfluentwidgets', 'OpenGL']
datas += collect_data_files('qfluentwidgets')
datas += collect_data_files('pyqtgraph')
hiddenimports += collect_submodules('pyqtgraph')


a = Analysis(
    ['c:/Users/16866/Documents/CUPEC_2026/host_app/main.py'],
    pathex=[],
    binaries=[],
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=['matplotlib', 'PIL', 'scipy', 'pandas'],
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
    name='CUPEC_Controller',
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
)
