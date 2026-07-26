# biotype.spec — PyInstaller build config for BioType (Optimized)
# Run with:  pyinstaller biotype.spec

from PyInstaller.utils.hooks import collect_data_files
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
    ],
    hiddenimports=[
        # pynput Windows backend
        'pynput.keyboard._win32',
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
        # wmi
        'wmi',
    ],
    hookspath=[],
    runtime_hooks=[],
    excludes=[
        # Things we definitely don't need — reduces .exe size significantly
        'matplotlib',
        'IPython',
        'jupyter',
        'PyQt5',
        'PyQt6',
        'wx',
        'PIL.ImageTk',
        'test',
        'unittest',
        'numpy',
        'pandas',
        'scipy',
        'sklearn',
        'joblib',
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
