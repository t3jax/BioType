"""tray_notification.py — BioType v3"""
import threading, time
from typing import Callable, Optional
from PIL import Image, ImageDraw
try:
    import pystray; TRAY_OK = True
except ImportError:
    TRAY_OK = False
try:
    from plyer import notification as plyer_notify; PLYER_OK = True
except ImportError:
    PLYER_OK = False

ALERT_DURATION_SECONDS  = 180
ANOMALY_ALERT_THRESHOLD = 0.65
NOTIFICATION_COOLDOWN   = 300

_CYAN   = (0,   240, 255)
_AMBER  = (255, 182, 39)
_RED    = (255, 45,  120)
_GREEN  = (0,   255, 135)
_DARK   = (5,   5,   10)

def _icon(ring, size=64):
    img  = Image.new("RGBA", (size,size), (0,0,0,0))
    d    = ImageDraw.Draw(img)
    d.rectangle([0,0,size,size], fill=(*_DARK,255))
    pad  = 6
    d.ellipse([pad,pad,size-pad,size-pad], outline=(*ring,255), width=4)
    cx = cy = size//2; r = size//8
    d.ellipse([cx-r,cy-r,cx+r,cy+r], fill=(*ring,255))
    return img

class TrayManager:
    def __init__(self, on_toggle: Callable, on_show: Callable, on_quit: Callable,
                 on_restore_brightness: Optional[Callable] = None):
        self._on_toggle = on_toggle
        self._on_show   = on_show
        self._on_quit   = on_quit
        self._on_restore_brightness = on_restore_brightness
        self._icon      = None
        self._thread    = None
        self._alert_start: Optional[float] = None
        self._last_notif: float = 0.0
        self._cur_colour = _CYAN
        self._brightness_dimmed = False

    def start_tray(self):
        if not TRAY_OK: return
        menu = pystray.Menu(
            pystray.MenuItem("Open Dashboard", lambda i,it: self._on_show(), default=True),
            pystray.MenuItem("Restore Brightness",
                             lambda i,it: self._on_restore_brightness() if self._on_restore_brightness else None,
                             visible=lambda i: self._brightness_dimmed),
            pystray.Menu.SEPARATOR,
            pystray.MenuItem("Quit BioType",   lambda i,it: self._on_quit()),
        )
        self._icon = pystray.Icon("BioType", icon=_icon(_CYAN),
                                   title="BioType — Cognitive Fatigue Monitor", menu=menu)
        self._thread = threading.Thread(target=self._icon.run, daemon=True, name="TrayThread")
        self._thread.start()

    def stop_tray(self):
        if self._icon:
            try: self._icon.stop()
            except Exception: pass

    def update_anomaly(self, score: float):
        now = time.time()
        colour = _GREEN if score < 0.40 else _AMBER if score < 0.65 else _RED
        if colour != self._cur_colour:
            self._cur_colour = colour
            if self._icon:
                try: self._icon.icon = _icon(colour)
                except Exception: pass
        if score >= ANOMALY_ALERT_THRESHOLD:
            if self._alert_start is None: self._alert_start = now
            elif (now - self._alert_start) >= ALERT_DURATION_SECONDS:
                if (now - self._last_notif) >= NOTIFICATION_COOLDOWN:
                    self._notify(); self._last_notif = now; self._alert_start = now
        else:
            self._alert_start = None

    def update_icon_state(self, fatigued): pass

    def set_idle(self):
        self._cur_colour = _CYAN
        self._brightness_dimmed = False
        if self._icon:
            try: self._icon.icon = _icon(_CYAN)
            except Exception: pass

    def set_brightness_state(self, is_dimmed: bool):
        """Update internal dimmed flag — controls 'Restore Brightness' menu visibility."""
        self._brightness_dimmed = is_dimmed
        if self._icon:
            try: self._icon.update_menu()
            except Exception: pass

    def _notify(self):
        if not PLYER_OK: return
        try:
            plyer_notify.notify(title="BioType — Take a Break",
                                message="Sustained fatigue detected in your typing. Rest for a few minutes.",
                                app_name="BioType", timeout=12)
        except Exception: pass
