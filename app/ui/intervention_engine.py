"""
intervention_engine.py -- BioType v8
======================================
3-tier fatigue intervention system.

Tier 1  (0.55-0.70, 2+ min):  Dim screen, tray notification, boost sensitivity
Tier 2  (0.70-0.85, 3+ min):  Break suggestion popup with timer
Tier 3  (0.85+,     2+ min):  Critical alert, audio chime, persistent indicator

Core principle: NEVER FORCE ANYTHING.  Every popup has dismiss/snooze.
"""

import time
import threading
from typing import Optional, Callable

# ── Tier thresholds ─────────────────────────────────────────────────────────
TIER1_LO, TIER1_HI = 0.55, 0.70
TIER2_LO, TIER2_HI = 0.70, 0.85
TIER3_LO            = 0.85

TIER1_SUSTAIN_S = 120     # 2 minutes sustained
TIER2_SUSTAIN_S = 180     # 3 minutes sustained
TIER3_SUSTAIN_S = 120     # 2 minutes sustained

DIM_PERCENT       = 20     # dim by 20%
DIM_MIN_BRIGHTNESS = 40    # don't dim below 40%
FLOW_KPM_THRESHOLD = 150   # skip tier1 if typing faster than this

OVERRIDE_COOLDOWN_S = 1800  # 30min reduced frequency after override
OVERRIDE_SUSTAIN_MULT = 2.0 # double sustain time after override

DEFAULT_SNOOZE_1 = 15      # minutes
DEFAULT_SNOOZE_2 = 15
DEFAULT_SNOOZE_3 = 20

TIER2_AUTO_DISMISS_S = 45  # auto-dismiss tier2 card after 45s


class InterventionEngine:
    """Thread-safe 3-tier fatigue intervention controller."""

    def __init__(self, db=None):
        self._db = db
        self._lock = threading.Lock()

        # ── Sustained-score tracking per tier ──────────────────────────────
        self._tier1_enter: Optional[float] = None  # monotonic time entered tier1 zone
        self._tier2_enter: Optional[float] = None
        self._tier3_enter: Optional[float] = None

        self._tier1_fired = False
        self._tier2_fired = False
        self._tier3_fired = False

        # ── Snooze timers (monotonic expiry) ───────────────────────────────
        self._snooze_until = {1: 0.0, 2: 0.0, 3: 0.0}

        # ── Override cooldown (monotonic expiry) ───────────────────────────
        self._override_until = {1: 0.0, 2: 0.0, 3: 0.0}

        # ── Brightness state ───────────────────────────────────────────────
        self._original_brightness: Optional[int] = None
        self._is_dimmed = False

        # ── Active break tracking ──────────────────────────────────────────
        self._active_break_id: Optional[int] = None  # DB intervention id
        self._break_tier: Optional[int] = None

        # ── Callbacks (set by biotype_app.py) ──────────────────────────────
        self.on_tier1_trigger: Optional[Callable] = None   # ()
        self.on_tier2_trigger: Optional[Callable] = None   # (break_min, session_age_min)
        self.on_tier3_trigger: Optional[Callable] = None   # (session_age_min)
        self.on_brightness_change: Optional[Callable] = None  # (is_dimmed)

    # ── Main entry point — called every scoring cycle ──────────────────────

    def on_score_update(self, score: float, session_age_min: float, kpm: float):
        """Called every ~6s from the scoring cycle."""
        now = time.monotonic()

        # Determine which tier the score falls in
        in_t1 = TIER1_LO <= score < TIER1_HI
        in_t2 = TIER2_LO <= score < TIER2_HI
        in_t3 = score >= TIER3_LO

        fire_t1 = fire_t2 = fire_t3 = False
        break_min = 0

        with self._lock:
            # ── Tier 3 ─────────────────────────────────────────────────────
            if in_t3:
                if self._tier3_enter is None:
                    self._tier3_enter = now
                sustain = self._get_sustain(3, now)
                if (now - self._tier3_enter >= sustain
                        and not self._tier3_fired
                        and not self._is_snoozed(3, now)):
                    self._tier3_fired = True
                    fire_t3 = True
            else:
                self._tier3_enter = None
                self._tier3_fired = False

            # ── Tier 2 ─────────────────────────────────────────────────────
            if in_t2 or in_t3:
                if self._tier2_enter is None:
                    self._tier2_enter = now
                sustain = self._get_sustain(2, now)
                if (now - self._tier2_enter >= sustain
                        and not self._tier2_fired
                        and not self._is_snoozed(2, now)):
                    self._tier2_fired = True
                    break_min = self._get_break_duration(session_age_min)
                    fire_t2 = True
            else:
                self._tier2_enter = None
                self._tier2_fired = False

            # ── Tier 1 ─────────────────────────────────────────────────────
            if in_t1 or in_t2 or in_t3:
                if self._tier1_enter is None:
                    self._tier1_enter = now
                sustain = self._get_sustain(1, now)
                if (now - self._tier1_enter >= sustain
                        and not self._tier1_fired
                        and not self._is_snoozed(1, now)):
                    # Flow protection: skip if typing fast
                    if kpm <= FLOW_KPM_THRESHOLD:
                        self._tier1_fired = True
                        fire_t1 = True
            else:
                self._tier1_enter = None
                self._tier1_fired = False
                # Restore brightness when score drops below tier1
                if self._is_dimmed:
                    self._restore_brightness_inner()

        # ── Fire callbacks outside the lock ────────────────────────────────
        if fire_t1:
            self._dim_brightness(DIM_PERCENT)
            self._log_action(1, "triggered", score, session_age_min)
            if self.on_tier1_trigger:
                try: self.on_tier1_trigger()
                except Exception: pass

        if fire_t2:
            self._log_action(2, "triggered", score, session_age_min)
            if self.on_tier2_trigger:
                try: self.on_tier2_trigger(break_min, session_age_min)
                except Exception: pass

        if fire_t3:
            self._log_action(3, "triggered", score, session_age_min)
            try:
                import winsound
                winsound.Beep(520, 400)
            except Exception:
                pass
            if self.on_tier3_trigger:
                try: self.on_tier3_trigger(session_age_min)
                except Exception: pass

    # ── User actions ───────────────────────────────────────────────────────

    def snooze(self, tier: int, minutes: int = 15):
        """Snooze a tier for the given number of minutes."""
        now = time.monotonic()
        with self._lock:
            self._snooze_until[tier] = now + minutes * 60
            if tier == 1:
                self._tier1_fired = False
                self._restore_brightness_inner()
            elif tier == 2:
                self._tier2_fired = False
            elif tier == 3:
                self._tier3_fired = False
        self._log_action(tier, "snoozed", 0.0, 0.0)

    def dismiss(self, tier: int):
        """Dismiss a tier popup without snooze."""
        with self._lock:
            if tier == 1:
                self._tier1_fired = False
            elif tier == 2:
                self._tier2_fired = False
            elif tier == 3:
                self._tier3_fired = False
        self._log_action(tier, "dismissed", 0.0, 0.0)

    def override(self, tier: int, score: float = 0.0, session_age_min: float = 0.0):
        """User chose 'I'll keep working' — reduce frequency for 30 min."""
        now = time.monotonic()
        with self._lock:
            self._override_until[tier] = now + OVERRIDE_COOLDOWN_S
            if tier == 1:
                self._tier1_fired = False
                self._restore_brightness_inner()
            elif tier == 2:
                self._tier2_fired = False
            elif tier == 3:
                self._tier3_fired = False
        self._log_action(tier, "overridden", score, session_age_min)

    def start_break(self, tier: int, break_min: int,
                    score: float = 0.0, session_age_min: float = 0.0):
        """User accepted a break suggestion."""
        with self._lock:
            self._break_tier = tier
        # Log to DB and start recovery monitor
        intervention_id = self._log_action(
            tier, "break_started", score, session_age_min, break_min)
        with self._lock:
            self._active_break_id = intervention_id
        # Restore brightness during break
        self.restore_brightness()
        # Start background recovery monitor
        if intervention_id:
            self._start_recovery_monitor(intervention_id, break_min)

    def restore_brightness(self):
        """Public method to restore brightness (e.g. from tray menu)."""
        with self._lock:
            self._restore_brightness_inner()

    def on_idle(self):
        """Called when user goes idle (30+ min). Resets all state."""
        with self._lock:
            self._snooze_until = {1: 0.0, 2: 0.0, 3: 0.0}
            self._override_until = {1: 0.0, 2: 0.0, 3: 0.0}
            self._tier1_enter = None
            self._tier2_enter = None
            self._tier3_enter = None
            self._tier1_fired = False
            self._tier2_fired = False
            self._tier3_fired = False
            self._restore_brightness_inner()

    # ── Properties ─────────────────────────────────────────────────────────

    @property
    def is_critical(self) -> bool:
        with self._lock:
            return self._tier3_fired

    @property
    def is_dimmed(self) -> bool:
        with self._lock:
            return self._is_dimmed

    @property
    def is_any_snoozed(self) -> bool:
        now = time.monotonic()
        with self._lock:
            return any(now < t for t in self._snooze_until.values())

    @property
    def is_any_overridden(self) -> bool:
        now = time.monotonic()
        with self._lock:
            return any(now < t for t in self._override_until.values())

    # ── Internal helpers ───────────────────────────────────────────────────

    def _is_snoozed(self, tier: int, now: float) -> bool:
        """Must be called with self._lock held."""
        return now < self._snooze_until.get(tier, 0.0)

    def _get_sustain(self, tier: int, now: float) -> float:
        """Get sustain time in seconds, doubled if recently overridden.
        Must be called with self._lock held."""
        base = {1: TIER1_SUSTAIN_S, 2: TIER2_SUSTAIN_S, 3: TIER3_SUSTAIN_S}[tier]
        if now < self._override_until.get(tier, 0.0):
            return base * OVERRIDE_SUSTAIN_MULT
        return base

    @staticmethod
    def _get_break_duration(session_age_min: float) -> int:
        """Research-based break duration."""
        if session_age_min < 90:
            return 5
        elif session_age_min <= 240:
            return 10
        return 20

    def _dim_brightness(self, percent_reduction: int):
        """Dim screen brightness by percent_reduction%. Silently fails on desktops."""
        try:
            import wmi
            c = wmi.WMI(namespace='wmi')
            current = c.WmiMonitorBrightness()[0].CurrentBrightness
            if current <= DIM_MIN_BRIGHTNESS:
                return  # already below minimum, don't dim further
            with self._lock:
                if self._original_brightness is None:
                    self._original_brightness = current
            target = max(DIM_MIN_BRIGHTNESS, current - percent_reduction)
            c.WmiMonitorBrightnessMethods()[0].WmiSetBrightness(
                Brightness=target, Timeout=0)
            with self._lock:
                self._is_dimmed = True
            if self.on_brightness_change:
                try: self.on_brightness_change(True)
                except Exception: pass
        except Exception:
            pass  # WMI fails on desktop/external monitors — silent

    def _restore_brightness_inner(self):
        """Restore original brightness. Must be called with self._lock held
        OR from within restore_brightness()."""
        orig = self._original_brightness
        was_dimmed = self._is_dimmed
        self._is_dimmed = False
        self._original_brightness = None
        if orig is not None and was_dimmed:
            # Release lock before WMI call
            def _do():
                try:
                    import wmi
                    c = wmi.WMI(namespace='wmi')
                    c.WmiMonitorBrightnessMethods()[0].WmiSetBrightness(
                        Brightness=orig, Timeout=0)
                except Exception:
                    pass
                if self.on_brightness_change:
                    try: self.on_brightness_change(False)
                    except Exception: pass
            threading.Thread(target=_do, daemon=True).start()

    def _start_recovery_monitor(self, intervention_id: int, break_min: int):
        """After break ends, wait 5 min and measure if score recovered."""
        def _monitor():
            # Wait for break duration + 5 min recovery window
            time.sleep((break_min + 5) * 60)
            if self._db is None:
                return
            try:
                # Read latest score from DB
                rows = self._db.get_score_history(hours=0.5)
                if rows:
                    latest_score = rows[-1][1]
                    # Get the score at intervention time
                    with self._lock:
                        pass  # score_at is already logged in DB
                    # Check if intervention was effective (score dropped > 0.15)
                    self._db.update_intervention_recovery(
                        intervention_id, latest_score)
            except Exception:
                pass

        t = threading.Thread(target=_monitor, daemon=True, name="Recovery-Monitor")
        t.start()

    def _log_action(self, tier: int, action: str, score: float,
                    session_age_min: float, break_duration_min: int = 0) -> Optional[int]:
        """Log intervention to DB. Returns intervention_id if available."""
        if self._db is None:
            return None
        try:
            return self._db.log_intervention(
                tier=tier, score_at=score,
                session_age_min=session_age_min,
                action_taken=action,
                break_duration_min=break_duration_min)
        except Exception:
            return None
