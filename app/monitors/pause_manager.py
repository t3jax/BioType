"""
pause_manager.py — BioType v8
================================
Classifies typing pauses and applies intelligent score decay.

Pause taxonomy
──────────────
  MICRO    2s – 30s      thinking, sipping water, reading screen
                         → no effect on score or session
  SHORT    30s – 5min    quick break, phone check, stretch
                         → gentle score decay: −5% of current score
  REAL     5min – 30min  video, walk, different app, coffee
                         → moderate decay + warm-up window on return
  LONG     30min+        lunch, meeting, walked away
                         → near-full reset + session boundary

Warm-up window
──────────────
After a REAL or LONG pause, the first WARMUP_KEYSTROKES keystrokes
are treated as warm-up. During warm-up:
  - Score updates are damped (multiplied by WARMUP_DAMP)
  - Context engine resets its rolling window
  - Label collector suppresses check-in triggers

Score decay formula
───────────────────
  decayed = current_score × (1 − decay_rate) ^ minutes_elapsed
  This is exponential decay — score halves every HALF_LIFE_MIN minutes
  of continuous absence.

  SHORT break:  half-life = 20 min  → 5min break decays score ~16%
  REAL break:   half-life = 8 min   → 10min break decays score ~58%
  LONG break:   score resets to 0 after LONG_RESET_SECONDS
"""

import time
import threading
from enum import Enum
from typing import Optional, Callable
import math


# ── Thresholds (seconds) ─────────────────────────────────────────────────────
MICRO_MAX    =  30      # < 30s  → MICRO  (ignore)
SHORT_MAX    = 300      # < 5min → SHORT
REAL_MAX     = 1800     # < 30min→ REAL
# >= 30min             → LONG

WARMUP_KEYSTROKES = 25          # keystrokes before full scoring resumes
WARMUP_DAMP       = 0.35        # score multiplier during warm-up [0–1]

# Exponential decay half-lives
SHORT_HALF_LIFE_MIN = 20.0      # 20 min to halve score during short break
REAL_HALF_LIFE_MIN  = 8.0       # 8 min to halve score during real break

# Session boundary — pauses longer than this trigger a new session
SESSION_BOUNDARY_S = 1800       # 30 min


class PauseType(Enum):
    NONE   = "NONE"
    MICRO  = "MICRO"
    SHORT  = "SHORT"
    REAL   = "REAL"
    LONG   = "LONG"


class PauseState(Enum):
    TYPING   = "TYPING"
    PAUSED   = "PAUSED"
    WARMUP   = "WARMUP"


class PauseManager:
    """
    Thread-safe pause classifier and score decay engine.

    Usage:
        pm = PauseManager(on_session_boundary=callback)

        # Call on every keystroke:
        pm.on_keystroke()

        # Call every UI tick to get score multiplier:
        multiplier = pm.score_multiplier(raw_score)

        # Query current state:
        pm.state         → PauseState
        pm.pause_type    → PauseType (if paused)
        pm.pause_seconds → float
        pm.warmup_remaining → int (keystrokes left in warm-up)
        pm.status_text   → str for UI display
    """

    def __init__(self,
                 on_session_boundary: Optional[Callable] = None,
                 on_pause_start: Optional[Callable[[PauseType], None]] = None,
                 on_pause_end:   Optional[Callable[[PauseType, float], None]] = None):

        self._lock = threading.Lock()

        self._on_session_boundary = on_session_boundary
        self._on_pause_start      = on_pause_start
        self._on_pause_end        = on_pause_end

        self._last_keystroke: Optional[float] = None
        self._pause_start:    Optional[float] = None
        self._state           = PauseState.TYPING
        self._pause_type      = PauseType.NONE
        self._warmup_remaining = 0
        self._score_at_pause   = 0.0
        self._session_boundary_fired = False

        # Background watchdog — detects pause onset
        self._running = True
        self._watchdog = threading.Thread(
            target=self._watchdog_loop, daemon=True, name="Pause-Watchdog"
        )
        self._watchdog.start()

    # ── Public API ────────────────────────────────────────────────────────────

    def on_keystroke(self, current_score: float = 0.0):
        """Call this on every keystroke event."""
        now = time.monotonic()
        with self._lock:
            prev_last = self._last_keystroke
            self._last_keystroke = now

            if self._state == PauseState.PAUSED:
                # Coming back from a pause
                gap = now - (self._pause_start or now)
                ptype = self._classify_pause(gap)
                self._state = PauseState.WARMUP if ptype in (PauseType.REAL, PauseType.LONG) else PauseState.TYPING
                self._warmup_remaining = WARMUP_KEYSTROKES if self._state == PauseState.WARMUP else 0
                self._session_boundary_fired = False

                cb = self._on_pause_end
                pt = ptype; ps = gap
                self._pause_type = PauseType.NONE
                self._pause_start = None

            elif self._state == PauseState.WARMUP:
                self._warmup_remaining -= 1
                if self._warmup_remaining <= 0:
                    self._state = PauseState.TYPING
                    self._warmup_remaining = 0
                cb = None; pt = PauseType.NONE; ps = 0
            else:
                cb = None; pt = PauseType.NONE; ps = 0

        if cb:
            try: cb(pt, ps)
            except Exception: pass

    def score_multiplier(self, raw_score: float, current_time: Optional[float] = None) -> float:
        """
        Returns a multiplier [0.0 – 1.0] to apply to the raw score.
        Call this every UI refresh tick.
          - TYPING:  1.0  (no modification)
          - WARMUP:  WARMUP_DAMP  (damped scoring)
          - PAUSED:  exponential decay based on pause duration
        """
        now = current_time or time.monotonic()
        with self._lock:
            state  = self._state
            ptype  = self._pause_type
            pstart = self._pause_start
            score_at_pause = self._score_at_pause

        if state == PauseState.TYPING:
            return 1.0

        if state == PauseState.WARMUP:
            return WARMUP_DAMP

        # PAUSED — compute decay
        if pstart is None:
            return 1.0

        elapsed_min = (now - pstart) / 60.0

        if ptype == PauseType.MICRO:
            return 1.0  # no decay during micro-pause

        if ptype == PauseType.SHORT:
            decay = math.exp(-math.log(2) * elapsed_min / SHORT_HALF_LIFE_MIN)
            return max(decay, 0.0)

        if ptype == PauseType.REAL:
            decay = math.exp(-math.log(2) * elapsed_min / REAL_HALF_LIFE_MIN)
            return max(decay, 0.0)

        if ptype == PauseType.LONG:
            # After SESSION_BOUNDARY_S, score is 0 — full reset
            elapsed_s = elapsed_min * 60
            if elapsed_s >= SESSION_BOUNDARY_S:
                return 0.0
            # Linear decay to 0 over SESSION_BOUNDARY_S seconds
            return max(1.0 - elapsed_s / SESSION_BOUNDARY_S, 0.0)

        return 1.0

    def adjusted_score(self, raw_score: float) -> float:
        """Returns raw_score × multiplier, clamped to [0, 1]."""
        return max(0.0, min(1.0, raw_score * self.score_multiplier(raw_score)))

    @property
    def state(self) -> PauseState:
        with self._lock: return self._state

    @property
    def pause_type(self) -> PauseType:
        with self._lock: return self._pause_type

    @property
    def pause_seconds(self) -> float:
        with self._lock:
            if self._pause_start is None: return 0.0
            return time.monotonic() - self._pause_start

    @property
    def warmup_remaining(self) -> int:
        with self._lock: return self._warmup_remaining

    @property
    def is_paused(self) -> bool:
        with self._lock: return self._state == PauseState.PAUSED

    @property
    def is_warmup(self) -> bool:
        with self._lock: return self._state == PauseState.WARMUP

    @property
    def status_text(self) -> str:
        """Short string for UI display."""
        with self._lock:
            state = self._state
            ptype = self._pause_type
            pstart= self._pause_start
            wr    = self._warmup_remaining

        if state == PauseState.WARMUP:
            return f"WARMING UP  {wr} keys"

        if state == PauseState.PAUSED and pstart is not None:
            elapsed = time.monotonic() - pstart
            m, s    = divmod(int(elapsed), 60)
            dur_str = f"{m}m {s:02d}s" if m > 0 else f"{s}s"
            labels  = {
                PauseType.MICRO: f"READING  {dur_str}",
                PauseType.SHORT: f"SHORT BREAK  {dur_str}",
                PauseType.REAL:  f"ON BREAK  {dur_str}",
                PauseType.LONG:  f"AWAY  {dur_str}",
            }
            return labels.get(ptype, f"PAUSED  {dur_str}")

        return ""  # typing — caller shows normal status

    @property
    def should_suppress_checkin(self) -> bool:
        """True during warm-up or micro-pause — don't show check-in."""
        with self._lock:
            return self._state in (PauseState.WARMUP,) or \
                   self._pause_type == PauseType.MICRO

    # ── Watchdog — detects pause onset ───────────────────────────────────────

    def _watchdog_loop(self):
        """Runs every 500ms, detects when typing has stopped."""
        while self._running:
            time.sleep(0.5)
            try:
                self._check_pause()
            except Exception:
                pass

    def _check_pause(self):
        now = time.monotonic()
        with self._lock:
            if self._state != PauseState.TYPING:
                # Already paused/warmup — check if LONG threshold crossed
                if (self._state == PauseState.PAUSED and
                        self._pause_type != PauseType.LONG and
                        self._pause_start is not None):
                    elapsed = now - self._pause_start
                    new_type = self._classify_pause(elapsed)
                    if new_type != self._pause_type:
                        # Upgrade pause type
                        self._pause_type = new_type
                        if (new_type == PauseType.LONG and
                                not self._session_boundary_fired):
                            self._session_boundary_fired = True
                            cb = self._on_session_boundary
                            boundary_gap = elapsed
                        else:
                            cb = None
                    else:
                        cb = None
                else:
                    cb = None
            else:
                if self._last_keystroke is None:
                    cb = None
                else:
                    gap = now - self._last_keystroke
                    if gap < MICRO_MAX:
                        cb = None
                    else:
                        # Pause just started
                        ptype = self._classify_pause(gap)
                        if ptype != PauseType.MICRO:
                            # Only register non-micro pauses officially
                            pass
                        self._pause_type  = ptype
                        self._pause_start = self._last_keystroke
                        self._state       = PauseState.PAUSED
                        cb = self._on_pause_start
                        pt = ptype

        if self._running and cb and cb is self._on_pause_start:
            try: cb(pt)
            except Exception: pass
        elif self._running and cb and cb is self._on_session_boundary:
            try: cb(boundary_gap)
            except Exception: pass

    @staticmethod
    def _classify_pause(seconds: float) -> PauseType:
        if seconds < MICRO_MAX:  return PauseType.MICRO
        if seconds < SHORT_MAX:  return PauseType.SHORT
        if seconds < REAL_MAX:   return PauseType.REAL
        return PauseType.LONG

    def stop(self):
        self._running = False
