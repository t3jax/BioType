"""
BioType - Cognitive Fatigue Detection via Keystroke Dynamics
============================================================
Entry point for the BioType desktop application.
"""

import sys
import os
import ctypes

# ── Enable Windows DPI awareness BEFORE any tkinter import ──────────────────
# This fixes blurry text on high-DPI displays
try:
    ctypes.windll.shcore.SetProcessDpiAwareness(1)      # Per-monitor DPI aware
except Exception:
    try:
        ctypes.windll.user32.SetProcessDPIAware()        # Fallback for older Windows
    except Exception:
        pass

# Ensure the project root is in the path
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from app.core.biotype_app import BioTypeApp
from app.core.auth_manager import AuthManager
from app.ui.auth_ui import AuthUI

def main():
    """Main entry point."""
    auth = AuthManager()
    
    def start_main_app():
        app = BioTypeApp(auth_manager=auth)
        app.run()
        
    auth_ui = AuthUI(auth_manager=auth, on_login_success=start_main_app)
    auth_ui.run()


if __name__ == "__main__":
    main()
