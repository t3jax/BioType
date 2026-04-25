"""
label_collector.py — Smart Experience Sampling
================================================
Collects user self-reported fatigue labels using behavioural triggers
rather than fixed time intervals.

Trigger conditions (any one fires a check-in):
  1. Continuous typing session ≥ 45 minutes
  2. Anomaly score crosses 0.60 and stays above for 2+ minutes
  3. User resumes typing after a pause > 3 minutes (natural break point)
  4. Fallback: no check-in for 90 minutes despite active typing

Labels stored as JSON in data/labels.json:
  [{"timestamp": float, "features": [...], "label": 0|1|2,
    "score": float, "trigger": str}, ...]

Labels:
  0 = Sharp / Focused
  1 = Okay / Mild fatigue
  2 = Tired / Fatigued
"""

import json
import time
import threading
import os
from pathlib import Path
from typing import Callable, Optional

DATA_DIR    = Path(os.getenv('APPDATA', os.path.expanduser('~'))) / 'BioType' / 'data'
LABELS_PATH = DATA_DIR / "labels.json"

# Minimum labels before RF training is attempted
RF_MIN_LABELS           = 15
RF_PREFERRED_LABELS     = 40


class LabelCollector:
    """
    Tracks typing session state and fires check-in callbacks
    when labelling conditions are met.
    """

    def __init__(self, on_checkin_needed: Callable[[str, float, list], None]):
        """
        Args:
            on_checkin_needed: Called with (trigger_reason, current_score, features_snapshot)
                               when a check-in should be shown to the user.
        """
        self._on_checkin = on_checkin_needed
        self._lock       = threading.Lock()

        # Configurable thresholds
        self._session_typing_minutes  = 45.0
        self._fallback_minutes        = 90.0
        self._min_checkin_gap_sec     = 900.0
        self._anomaly_sustained_sec   = 120.0
        self._anomaly_trigger_score   = 0.60
        self._break_resume_sec        = 180.0

        # Session tracking
        self._session_start:     Optional[float] = None   # when typing started this session
        self._last_keystroke:    Optional[float] = None
        self._last_checkin_time: float = 0.0
        self._last_active_time:  Optional[float] = None

        # Anomaly sustained tracking
        self._anomaly_high_since: Optional[float] = None

        # Was user inactive (for break-resume detection)
        self._was_on_break = False

        # Cache last score/features for watchdog fallback
        self._last_score:    float = 0.0
        self._last_features: list  = []

        # Labels store
        self._labels: list = self._load_labels()

        # Background watchdog thread
        self._running = True
        self._watchdog = threading.Thread(
            target=self._watchdog_loop, daemon=True, name="LabelWatchdog"
        )
        self._watchdog.start()

    def update_settings(self, checkin_interval_min: float, alert_threshold: float):
        """Update thresholds based on user settings."""
        with self._lock:
            self._session_typing_minutes = float(checkin_interval_min)
            # Fallback check-in happens if no check-in occurred within 2x interval
            self._fallback_minutes = float(checkin_interval_min) * 2.0
            # Minimum gap between check-ins is 1/3 of the interval
            self._min_checkin_gap_sec = (float(checkin_interval_min) * 60.0) / 3.0
            self._anomaly_trigger_score = float(alert_threshold)

    # ──────────────────────────────────────────────────────────────────
    # Event ingestion (called from biotype_app on each keystroke)
    # ──────────────────────────────────────────────────────────────────

    def on_keystroke(self, score: float, features: list) -> None:
        now = time.time()
        fire_args = None  # Will be set if we need to fire a callback

        with self._lock:
            # Cache for watchdog fallback
            self._last_score    = score
            self._last_features = list(features) if features else []

            prev_last = self._last_keystroke
            self._last_keystroke  = now
            self._last_active_time = now

            # Session start
            if self._session_start is None:
                self._session_start = now

            # Break-resume detection (internal — separate from PresenceMonitor)
            if prev_last is not None:
                gap = now - prev_last
                if gap > self._break_resume_sec:
                    # Mark that a break happened; next keystroke = resume
                    self._was_on_break = True
                    # Reset session clock after a real break
                    self._session_start = now

            if self._was_on_break and prev_last is not None:
                # This keystroke is the one right after the break
                gap = now - prev_last
                if gap <= self._break_resume_sec:
                    # We're now actively typing again after a break
                    self._was_on_break = False
                    if self._can_checkin(now):
                        fire_args = ("break_resume", score, features)
                        self._last_checkin_time = now

            # Sustained anomaly trigger (only if not already firing)
            if not fire_args and score >= self._anomaly_trigger_score:
                if self._anomaly_high_since is None:
                    self._anomaly_high_since = now
                elif (now - self._anomaly_high_since) >= self._anomaly_sustained_sec:
                    if self._can_checkin(now):
                        fire_args = ("anomaly_sustained", score, features)
                        self._last_checkin_time = now
                        self._anomaly_high_since = now  # reset
            elif not fire_args:
                self._anomaly_high_since = None

            # Long session trigger (only if not already firing)
            if not fire_args and self._session_start is not None:
                elapsed_min = (now - self._session_start) / 60
                if elapsed_min >= self._session_typing_minutes:
                    if self._can_checkin(now):
                        fire_args = ("long_session", score, features)
                        self._last_checkin_time = now
                        self._session_start = now   # reset session clock

        # Fire callback OUTSIDE the lock to avoid deadlock/double-release
        if fire_args:
            trigger, cb_score, cb_features = fire_args
            try:
                self._on_checkin(trigger, cb_score, cb_features)
            except Exception as e:
                import traceback
                print(f"[BioType LabelCollector] Check-in callback error ({trigger}): {e}")
                traceback.print_exc()

    def on_idle(self) -> None:
        """Call when keyboard has been silent for >60s — resets session clock."""
        with self._lock:
            self._session_start = None

    # ──────────────────────────────────────────────────────────────────
    # Label storage
    # ──────────────────────────────────────────────────────────────────

    def store_label(self, label: int, score: float, features: list,
                    trigger: str) -> None:
        """Called when user picks an option on the check-in card."""
        entry = {
            "timestamp": time.time(),
            "label":     label,
            "score":     score,
            "features":  features,
            "trigger":   trigger,
        }
        with self._lock:
            self._labels.append(entry)
        self._save_labels()

    def get_labels(self) -> list:
        with self._lock:
            return list(self._labels)

    @property
    def label_count(self) -> int:
        with self._lock:
            return len(self._labels)

    @property
    def rf_ready(self) -> bool:
        return self.label_count >= RF_MIN_LABELS

    @property
    def rf_preferred(self) -> bool:
        return self.label_count >= RF_PREFERRED_LABELS

    # ──────────────────────────────────────────────────────────────────
    # Internal helpers
    # ──────────────────────────────────────────────────────────────────

    def _can_checkin(self, now: float) -> bool:
        return (now - self._last_checkin_time) >= self._min_checkin_gap_sec

    def _watchdog_loop(self) -> None:
        """Background thread: fires fallback check-in if user has been
        typing but not checked in for FALLBACK_MINUTES."""
        while self._running:
            time.sleep(60)  # check every minute
            now = time.time()
            should_fire = False
            with self._lock:
                if self._last_active_time is None:
                    continue
                idle_sec    = now - self._last_active_time
                checkin_gap = now - self._last_checkin_time
                # Only fire fallback if user was recently active (< 5 min ago)
                # and hasn't had a check-in for FALLBACK_MINUTES
                if idle_sec < 300 and checkin_gap >= self._fallback_minutes * 60:
                    if self._can_checkin(now):
                        self._last_checkin_time = now
                        should_fire = True
            # Fire OUTSIDE lock to avoid deadlock
            if should_fire:
                try:
                    self._on_checkin("fallback_timer", self._last_score, self._last_features)
                except Exception as e:
                    print(f"[BioType LabelCollector] Watchdog callback error: {e}")

    def stop(self) -> None:
        self._running = False

    # ──────────────────────────────────────────────────────────────────
    # Persistence
    # ──────────────────────────────────────────────────────────────────

    def can_checkin_now(self) -> bool:
        """Returns True if enough time has passed since the last check-in."""
        with self._lock:
            return self._can_checkin(time.time())

    def record_checkin_time(self):
        """Mark that a check-in was just issued (prevents rapid re-firing)."""
        with self._lock:
            self._last_checkin_time = time.time()

    def reset_session_timer(self):
        """Reset session timer — call after a break or idle return.
        Preserves _last_checkin_time so the fallback watchdog
        doesn't immediately fire a spurious check-in."""
        with self._lock:
            self._session_start      = None
            self._last_keystroke     = None
            self._anomaly_high_since = None
            self._was_on_break       = False
            # DO NOT reset _last_checkin_time — keeps the minimum gap enforced

    def _load_labels(self) -> list:
        if LABELS_PATH.exists():
            try:
                return json.loads(LABELS_PATH.read_text())
            except Exception:
                pass
        return []

    def _save_labels(self) -> None:
        try:
            LABELS_PATH.parent.mkdir(parents=True, exist_ok=True)
            with self._lock:
                data = list(self._labels)
            LABELS_PATH.write_text(json.dumps(data, indent=2))
        except Exception:
            pass
