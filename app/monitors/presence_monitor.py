"""
presence_monitor.py — BioType v8
==================================
Tracks whether the user is actually present and typing.

States
──────
  ACTIVE       last input < 60s ago      — scoring runs normally
  MICRO_BREAK  last input 60s – 3min     — score frozen, session continues
  BREAK        last input 3min – 30min   — score frozen, session paused
  IDLE         last input > 30min        — session ended, score reset

Idle detection uses TWO sources:
  1. Keystroke/mouse gap (cross-platform, from our own capture)
  2. Windows GetLastInputInfo (true OS-level idle, catches video watching etc.)
     Falls back gracefully on non-Windows.

On return from BREAK  → fires "break_resume" check-in trigger
On return from IDLE   → ends old session, starts fresh, no check-in (user is fresh)
On MICRO_BREAK return → seamless resume, no interruption

The class is purely a state machine + timer — it does NOT touch the GUI directly.
It fires callbacks that the orchestrator (biotype_app.py) acts on.
"""

import threading
import time
from typing import Callable, Optional

# ── Thresholds (all in seconds) ───────────────────────────────────────────────
MICRO_BREAK_SEC   =  60      # 1 min without typing → MICRO_BREAK
BREAK_SEC         = 180      # 3 min  → BREAK
IDLE_SEC          = 1800     # 30 min → IDLE (end session)
CHECK_INTERVAL_MS = 5000     # check every 5 seconds

# State constants
S_ACTIVE       = "ACTIVE"
S_MICRO_BREAK  = "MICRO_BREAK"
S_BREAK        = "BREAK"
S_IDLE         = "IDLE"
S_OFFLINE      = "OFFLINE"   # app not monitoring


def _get_windows_idle_ms() -> Optional[float]:
    """
    Returns true system-level idle time in milliseconds using Windows API.
    Returns None if not on Windows or API fails.
    Catches mouse movement, keyboard, touch — anything that resets Windows idle.
    This means watching a video with mouse movement = NOT idle.
    """
    try:
        import ctypes
        class LASTINPUTINFO(ctypes.Structure):
            _fields_ = [("cbSize", ctypes.c_uint), ("dwTime", ctypes.c_uint)]
        lii = LASTINPUTINFO()
        lii.cbSize = ctypes.sizeof(LASTINPUTINFO)
        if ctypes.windll.user32.GetLastInputInfo(ctypes.byref(lii)):
            now_ms   = ctypes.windll.kernel32.GetTickCount()
            idle_ms  = now_ms - lii.dwTime
            return max(0, idle_ms)
    except Exception:
        pass
    return None


class PresenceMonitor:
    """
    Thread-safe presence/absence state machine.

    Callbacks
    ─────────
    on_state_change(old_state, new_state, gap_seconds)
        Called whenever state transitions. gap_seconds = how long the absence was.

    on_break_resume(gap_seconds)
        Shortcut callback — called specifically when returning from BREAK.
        The orchestrator should show the "break_resume" check-in.

    on_idle_detected(gap_seconds)
        Called when entering IDLE. Orchestrator should end the session.

    on_session_resume()
        Called when returning from IDLE. Orchestrator starts a fresh session.
    """

    def __init__(
        self,
        on_state_change:  Optional[Callable] = None,
        on_break_resume:  Optional[Callable] = None,
        on_idle_detected: Optional[Callable] = None,
        on_session_resume:Optional[Callable] = None,
    ):
        self._cb_state   = on_state_change
        self._cb_break   = on_break_resume
        self._cb_idle    = on_idle_detected
        self._cb_resume  = on_session_resume

        self._lock        = threading.Lock()
        self._state       = S_OFFLINE
        self._last_input  = time.monotonic()   # our own last keystroke/click
        self._state_since = time.monotonic()   # when current state started
        self._absent_from: Optional[float] = None  # when absence started

        self._running   = False
        self._thread: Optional[threading.Thread] = None

        # Stats for GUI display
        self._break_count_today = 0
        self._break_total_s     = 0.0

    # ── Public API ────────────────────────────────────────────────────────────

    def start(self):
        self._running = True
        self._last_input = time.monotonic()
        self._set_state(S_ACTIVE)
        self._thread = threading.Thread(
            target=self._monitor_loop, daemon=True, name="Presence"
        )
        self._thread.start()

    def stop(self):
        self._running = False

    def notify_input(self):
        """
        Call this on every keystroke or mouse click.
        This is the primary signal that the user is present.
        """
        now = time.monotonic()
        with self._lock:
            prev_state     = self._state
            self._last_input = now

            if prev_state in (S_MICRO_BREAK, S_BREAK, S_IDLE):
                absent_s = now - (self._absent_from or now)

                # Fire state change callback BEFORE clearing _absent_from
                # so the callback gets the correct gap value.
                self._set_state(S_ACTIVE, _lock=False, override_gap=absent_s)
                self._absent_from = None

                if prev_state == S_BREAK:
                    self._break_count_today += 1
                    self._break_total_s     += absent_s
                    if self._cb_break:
                        threading.Thread(
                            target=self._cb_break,
                            args=(absent_s,), daemon=True
                        ).start()

                elif prev_state == S_IDLE:
                    if self._cb_resume:
                        threading.Thread(
                            target=self._cb_resume, daemon=True
                        ).start()

    @property
    def state(self) -> str:
        with self._lock: return self._state

    @property
    def is_active(self) -> bool:
        with self._lock: return self._state == S_ACTIVE

    @property
    def is_absent(self) -> bool:
        with self._lock: return self._state in (S_MICRO_BREAK, S_BREAK, S_IDLE)

    def seconds_since_input(self) -> float:
        with self._lock:
            return time.monotonic() - self._last_input

    def state_duration(self) -> float:
        with self._lock:
            return time.monotonic() - self._state_since

    def get_stats(self) -> dict:
        with self._lock:
            return {
                "state":             self._state,
                "break_count_today": self._break_count_today,
                "break_total_min":   round(self._break_total_s / 60, 1),
                "seconds_absent":    (time.monotonic() - self._absent_from)
                                      if self._absent_from else 0.0,
            }

    # ── Monitor loop ──────────────────────────────────────────────────────────

    def _monitor_loop(self):
        while self._running:
            time.sleep(CHECK_INTERVAL_MS / 1000.0)
            self._tick()

    def _tick(self):
        now = time.monotonic()

        # Prefer Windows idle time if available (catches video watching etc.)
        win_idle_ms = _get_windows_idle_ms()
        if win_idle_ms is not None:
            gap_s = win_idle_ms / 1000.0
        else:
            with self._lock:
                gap_s = now - self._last_input

        with self._lock:
            cur = self._state

            # IMPORTANT: _tick only handles FORWARD transitions
            # (ACTIVE → MICRO_BREAK → BREAK → IDLE).
            # Return-to-ACTIVE transitions are handled ONLY by notify_input()
            # to ensure break_resume / session_resume callbacks fire correctly.
            # Without this, Windows idle time (which resets instantly on ANY
            # input) can race ahead of notify_input and swallow the callbacks.

            if gap_s < MICRO_BREAK_SEC:
                # User appears active — but do NOT transition back here.
                # Let notify_input() handle the return so callbacks fire.
                pass

            elif gap_s < BREAK_SEC:
                if cur == S_ACTIVE:
                    self._absent_from = now - gap_s
                    self._set_state(S_MICRO_BREAK, _lock=False)

            elif gap_s < IDLE_SEC:
                if cur in (S_ACTIVE, S_MICRO_BREAK):
                    if self._absent_from is None:
                        self._absent_from = now - gap_s
                    self._set_state(S_BREAK, _lock=False)

            else:
                # IDLE — long absence
                if cur != S_IDLE and cur != S_OFFLINE:
                    if self._absent_from is None:
                        self._absent_from = now - gap_s
                    absent_s = gap_s
                    self._set_state(S_IDLE, _lock=False)
                    if self._cb_idle:
                        threading.Thread(
                            target=self._cb_idle,
                            args=(absent_s,), daemon=True
                        ).start()

    def _set_state(self, new_state: str, _lock=True, override_gap=None):
        """Internal — caller must hold lock unless _lock=False."""
        def _do():
            old = self._state
            if old == new_state:
                return
            self._state       = new_state
            self._state_since = time.monotonic()
            if self._cb_state and old != S_OFFLINE:
                if override_gap is not None:
                    gap = override_gap
                else:
                    gap = time.monotonic() - (self._absent_from or time.monotonic())
                threading.Thread(
                    target=self._cb_state,
                    args=(old, new_state, gap), daemon=True
                ).start()
        if _lock:
            with self._lock: _do()
        else:
            _do()
