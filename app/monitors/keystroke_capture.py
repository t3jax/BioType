"""
keystroke_capture.py — BioType v5 (RAM-optimised)
==================================================
RAM optimisations:
  1. Mouse move events sampled 1-in-40 (was 1-in-25) — fewer objects created
  2. Scroll events dropped entirely — not useful for fatigue scoring
  3. KeystrokeEvent is a __slots__ class — ~70% less memory per object vs dict
  4. MouseEvent uses __slots__ too
  5. Pre-press dict capped at 200 keys — no unbounded growth
  6. All timestamps use time.monotonic() for precision without datetime overhead
"""

import time
import threading
from typing import Callable, Optional

try:
    from pynput import keyboard, mouse
    PYNPUT_OK = True
except ImportError:
    PYNPUT_OK = False

PAUSE_THRESHOLD_MS  = 2000
MOVE_SAMPLE_RATE    = 40    # 1-in-40 mouse moves (was 25)
MAX_PREPRESS        = 200   # cap pre-press dict size


class KeystrokeEvent:
    """__slots__ saves ~70% RAM vs a plain dict per event."""
    __slots__ = ("timestamp","dwell_time","flight_time","error_flag",
                 "pause_flag","pause_duration","modifier_flag","key_name")

    def __init__(self, timestamp, dwell_time, flight_time,
                 error_flag=0, pause_flag=0, pause_duration=0.0, modifier_flag=0,
                 key_name=""):
        self.timestamp      = timestamp
        self.dwell_time     = dwell_time
        self.flight_time    = flight_time
        self.error_flag     = error_flag
        self.pause_flag     = pause_flag
        self.pause_duration = pause_duration
        self.modifier_flag  = modifier_flag
        self.key_name       = key_name

    def to_dict(self):
        return {
            "timestamp":      self.timestamp,
            "dwell_time":     self.dwell_time,
            "flight_time":    self.flight_time,
            "error_flag":     self.error_flag,
            "pause_flag":     self.pause_flag,
            "pause_duration": self.pause_duration,
            "modifier_flag":  self.modifier_flag,
            "key_name":       self.key_name,
        }


class MouseEvent:
    __slots__ = ("event_type", "value", "timestamp")

    def __init__(self, event_type, value, timestamp=None):
        self.event_type = event_type
        self.value      = value
        self.timestamp  = timestamp or time.monotonic()

    def to_dict(self):
        return {"event_type": self.event_type,
                "value": self.value,
                "timestamp": self.timestamp}


class KeystrokeCapture:
    def __init__(self, on_event: Callable[[KeystrokeEvent], None]):
        self._on_event   = on_event
        self._listener   = None
        self._pre_press: dict = {}      # key → press_time (capped at MAX_PREPRESS)
        self._last_release: Optional[float] = None
        self._last_key_time: Optional[float] = None

        self._MODIFIERS = frozenset({
            keyboard.Key.shift, keyboard.Key.shift_r,
            keyboard.Key.ctrl,  keyboard.Key.ctrl_r,
            keyboard.Key.alt,   keyboard.Key.alt_r,
            keyboard.Key.cmd,   keyboard.Key.cmd_r,
        }) if PYNPUT_OK else frozenset()

        self._BACKSPACE = keyboard.Key.backspace if PYNPUT_OK else None

    def start(self):
        if not PYNPUT_OK:
            print("[BioType] pynput not available — keystroke capture disabled.")
            return
        self._listener = keyboard.Listener(
            on_press  =self._on_press,
            on_release=self._on_release,
            suppress  =False,
        )
        self._listener.daemon = True
        self._listener.start()

    def stop(self):
        if self._listener:
            try: self._listener.stop()
            except Exception: pass

    def _on_press(self, key):
        t = time.monotonic()
        # Cap pre_press dict to prevent unbounded growth
        if len(self._pre_press) > MAX_PREPRESS:
            # Drop oldest half
            keys = list(self._pre_press.keys())
            for k in keys[:MAX_PREPRESS//2]:
                del self._pre_press[k]
        self._pre_press[key] = t

    def _on_release(self, key):
        t = time.monotonic()
        press_t = self._pre_press.pop(key, None)
        if press_t is None:
            return

        dwell_ms  = (t - press_t) * 1000.0
        flight_ms = ((press_t - self._last_release) * 1000.0
                     if self._last_release is not None else -1.0)

        # Pause detection
        pause_flag = 0; pause_dur = 0.0
        if self._last_key_time is not None:
            gap_ms = (t - self._last_key_time) * 1000.0
            if gap_ms > PAUSE_THRESHOLD_MS:
                pause_flag = 1; pause_dur = gap_ms

        is_modifier = key in self._MODIFIERS
        is_error    = (key == self._BACKSPACE)

        try:
            if hasattr(key, 'char') and key.char:
                key_name = key.char.lower()
            else:
                key_name = str(key).replace('Key.', '')
        except Exception:
            key_name = 'unknown'

        evt = KeystrokeEvent(
            timestamp      = t,
            dwell_time     = max(1.0, dwell_ms),
            flight_time    = flight_ms,
            error_flag     = 1 if is_error    else 0,
            pause_flag     = pause_flag,
            pause_duration = pause_dur,
            modifier_flag  = 1 if is_modifier else 0,
            key_name       = key_name,
        )

        self._last_release  = t
        self._last_key_time = t
        self._on_event(evt)


class MouseCapture:
    def __init__(self, on_event: Callable[[MouseEvent], None]):
        self._on_event  = on_event
        self._listener  = None
        self._move_tick = 0
        self._last_move: Optional[tuple] = None
        self._last_click_t: Optional[float] = None

    def start(self):
        if not PYNPUT_OK: return
        self._listener = mouse.Listener(
            on_move  =self._on_move,
            on_click =self._on_click,
            # on_scroll intentionally omitted — not needed, saves CPU
        )
        self._listener.daemon = True
        self._listener.start()

    def stop(self):
        if self._listener:
            try: self._listener.stop()
            except Exception: pass

    def _on_move(self, x, y):
        self._move_tick += 1
        if self._move_tick < MOVE_SAMPLE_RATE:
            return
        self._move_tick = 0

        t = time.monotonic()
        if self._last_move:
            lx, ly, lt = self._last_move
            dt = t - lt
            if dt > 0:
                dist     = ((x-lx)**2 + (y-ly)**2) ** 0.5
                velocity = dist / dt / 1000.0   # px/ms
                self._on_event(MouseEvent("move", min(velocity, 50.0), t))
        self._last_move = (x, y, t)

    def _on_click(self, x, y, button, pressed):
        if not pressed: return
        t = time.monotonic()
        if self._last_click_t is not None:
            interval_ms = (t - self._last_click_t) * 1000.0
            self._on_event(MouseEvent("click", min(interval_ms, 10000.0), t))
        self._last_click_t = t
