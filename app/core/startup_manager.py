"""
startup_manager.py — Windows auto-startup via registry (BioType v8)
Uses HKEY_CURRENT_USER — no admin rights required.
"""
import sys, os, logging

logger = logging.getLogger(__name__)

_REG_PATH = r"Software\Microsoft\Windows\CurrentVersion\Run"
_APP_NAME = "BioType"


def _get_launch_command() -> str:
    if getattr(sys, "frozen", False):
        return f'"{sys.executable}"'
    python_dir = os.path.dirname(sys.executable)
    pythonw = os.path.join(python_dir, "pythonw.exe")
    if not os.path.exists(pythonw):
        pythonw = sys.executable
    main_py = os.path.abspath(
        os.path.join(os.path.dirname(__file__), "..", "..", "main.py")
    )
    return f'"{pythonw}" "{main_py}"'


def is_enabled() -> bool:
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, _REG_PATH, 0,
                            winreg.KEY_READ) as key:
            winreg.QueryValueEx(key, _APP_NAME)
            return True
    except Exception:
        return False


def enable() -> bool:
    try:
        import winreg
        cmd = _get_launch_command()
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, _REG_PATH, 0,
                            winreg.KEY_SET_VALUE) as key:
            winreg.SetValueEx(key, _APP_NAME, 0, winreg.REG_SZ, cmd)
        logger.info(f"[Startup] Enabled: {cmd}")
        return True
    except Exception as e:
        logger.error(f"[Startup] enable() failed: {e}")
        return False


def disable() -> bool:
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, _REG_PATH, 0,
                            winreg.KEY_SET_VALUE) as key:
            winreg.DeleteValue(key, _APP_NAME)
        logger.info("[Startup] Disabled.")
        return True
    except FileNotFoundError:
        return True   # already not registered — that's fine
    except Exception as e:
        logger.error(f"[Startup] disable() failed: {e}")
        return False
