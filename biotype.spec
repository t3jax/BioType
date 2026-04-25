# biotype.spec — PyInstaller build config for BioType
# Place this file in D:\BioType_v8\
# Run with:  pyinstaller biotype.spec

from PyInstaller.utils.hooks import collect_data_files, collect_submodules
import sys

block_cipher = None

a = Analysis(
    ['main.py'],
    pathex=['.'],
    binaries=[],
    datas=[
        # Include the app package
        ('app/*.py', 'app'),
        # Include data folder placeholder (actual data written at runtime)
        ('data/.gitkeep', 'data'),
        # Include any assets if you add an icon later
        # ('assets/icon.ico', 'assets'),
    ],
    hiddenimports=[
        # sklearn internals PyInstaller misses
        'sklearn.ensemble._forest',
        'sklearn.ensemble._gb',
        'sklearn.ensemble._gradient_boosting',
        'sklearn.tree._classes',
        'sklearn.tree._tree',
        'sklearn.utils._cython_blas',
        'sklearn.utils._weight_vector',
        'sklearn.neighbors._dist_metrics',
        'sklearn.utils.sparsetools',
        'sklearn.utils._typedefs',
        # joblib
        'joblib.externals.loky.backend.managers',
        # pynput Windows backend
        'pynput.mouse._win32',
        'pynput.mouse._win32',
        'pynput.keyboard._base',
        'pynput.mouse._base',
        'pynput._util',
        'pynput._util.win32',
        # pystray Windows backend
        'pystray._win32',
        # plyer Windows backend
        'plyer.platforms.win.notification',
        # win32 (pywin32) — needed for activity_detector.py
        'win32gui',
        'win32process',
        'win32api',
        'win32con',
        'pywintypes',
        # psutil — needed for activity_detector.py
        'psutil',
        # tkinter
        'tkinter',
        'tkinter.ttk',
        # pandas / numpy internals
        'pandas._libs.tslibs.timedeltas',
        'pandas._libs.tslibs.np_datetime',
        'pandas._libs.tslibs.nattype',
        'pandas._libs.tslibs.offsets',
        'pandas._libs.tslibs.timestamps',
    ],
    hookspath=[],
    runtime_hooks=[],
    excludes=[
        # Things we definitely don't need — reduces .exe size
        'matplotlib',
        'IPython',
        'jupyter',
        'PyQt5',
        'PyQt6',
        'wx',
        'PIL.ImageTk',   # keep PIL but drop Tk image support (not needed)
        'test',
        'unittest',
    ],
    win_no_prefer_redirects=False,
    win_private_assemblies=False,
    cipher=block_cipher,
    noarchive=False,
)

pyz = PYZ(a.pure, a.zipped_data, cipher=block_cipher)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name='BioType',
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=True,           # compress — reduces size ~30%
    console=False,      # NO console window — runs silently in tray
    # icon='assets/icon.ico',   # uncomment once you have an icon
)

coll = COLLECT(
    exe,
    a.binaries,
    a.zipfiles,
    a.datas,
    strip=False,
    upx=True,
    upx_exclude=[],
    name='BioType',     # output folder: dist/BioType/
)
