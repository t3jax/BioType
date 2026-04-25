"""
context_engine.py — BioType v6
================================
Detects typing context and temporal features to reduce noise
from activities that naturally produce slow/error-prone typing
(coding, complex writing) even when the user is focused.

Context Types
─────────────
  PROSE       — steady medium pace, low pauses, moderate flight times
                (emails, chat, documents)
  CODE        — long pauses, short bursts, high modifier rate,
                lots of backspace
  FOCUSED     — very slow, long inter-key gaps, low error rate
                (careful, deliberate writing)
  RAPID       — fast, low dwell, short flight, low errors
                (known text, shortcuts, passwords)

Temporal Features
─────────────────
  hour_sin / hour_cos    — circadian encoding (handles midnight wrap)
  day_sin / day_cos      — weekly cycle encoding
  session_age_min        — minutes since app was started today
  typing_today_min       — cumulative active typing minutes today
  break_recency_min      — minutes since last 3+ min pause

Context-Aware Scoring
─────────────────────
  Instead of scoring raw features, we score deviation from the
  per-context baseline. This means:
    - Slow coding typing is compared to YOUR normal coding speed
    - Fast prose is compared to YOUR normal prose speed
  Result: a focused person writing complex code does NOT look fatigued.
"""

import math
import time
import threading
from collections import deque
from typing import Optional


# ── Context classification thresholds ────────────────────────────────────────
# These are initial defaults; they adapt to the user's personal baseline
# after enough data is collected.

CONTEXT_WINDOW  = 30        # events used to classify context
MIN_KPM_RAPID   = 280       # keys/min threshold for RAPID
MAX_KPM_FOCUSED = 80        # below this = FOCUSED / deliberate
HIGH_MOD_RATE   = 0.08      # modifier key rate → CODE context
HIGH_ERROR_RATE = 0.06      # backspace rate → CODE context
LONG_PAUSE_GAP  = 3000      # ms — pause that suggests deliberate thinking

CONTEXT_LABELS = ("PROSE", "CODE", "FOCUSED", "RAPID")

# Backspace burst detection
BACKSPACE_BURST_COUNT    = 10
BACKSPACE_BURST_WINDOW_S = 4.0
EDITING_MODE_DURATION_S  = 30.0


class TypingContext:
    """Lightweight context snapshot — uses __slots__ for RAM efficiency."""
    __slots__ = ("label", "kpm", "modifier_rate", "error_rate",
                 "pause_rate", "mean_flight", "confidence")

    def __init__(self, label="PROSE", kpm=120.0, modifier_rate=0.02,
                 error_rate=0.02, pause_rate=0.02, mean_flight=120.0,
                 confidence=0.5):
        self.label         = label
        self.kpm           = kpm
        self.modifier_rate = modifier_rate
        self.error_rate    = error_rate
        self.pause_rate    = pause_rate
        self.mean_flight   = mean_flight
        self.confidence    = confidence


class TemporalFeatures:
    """Time-of-day and session features."""
    __slots__ = ("hour_sin", "hour_cos", "day_sin", "day_cos",
                 "session_age_min", "typing_today_min", "break_recency_min")

    def __init__(self):
        now    = time.localtime()
        hour   = now.tm_hour + now.tm_min / 60.0
        dow    = now.tm_wday  # 0=Mon … 6=Sun

        self.hour_sin        = math.sin(2 * math.pi * hour / 24)
        self.hour_cos        = math.cos(2 * math.pi * hour / 24)
        self.day_sin         = math.sin(2 * math.pi * dow  / 7)
        self.day_cos         = math.cos(2 * math.pi * dow  / 7)
        self.session_age_min = 0.0
        self.typing_today_min= 0.0
        self.break_recency_min = 0.0

    def as_list(self) -> list:
        return [self.hour_sin, self.hour_cos, self.day_sin, self.day_cos,
                self.session_age_min, self.typing_today_min,
                self.break_recency_min]


class ContextEngine:
    """
    Tracks typing context and computes per-context baselines.
    Thread-safe; designed to be called from the keystroke callback thread.
    """

    def __init__(self):
        self._lock = threading.Lock()

        # Rolling window for context classification
        self._window: deque = deque(maxlen=CONTEXT_WINDOW)

        # Per-context baselines  {label: {feature: (mean, std)}}
        self._baselines: dict = {}
        self._baseline_counts: dict = {c: 0 for c in CONTEXT_LABELS}

        # Current context
        self._context = TypingContext()

        # Session timing
        self._session_start    = time.monotonic()  # Use monotonic for duration calculations
        self._typing_start: Optional[float] = None
        self._typing_today_s   = 0.0
        self._last_active: Optional[float] = None
        self._last_long_pause: Optional[float] = None

        # Label noise tracker  {session_date: [labels]}
        self._today_labels: list = []

        # Backspace burst tracking
        self._consecutive_backspaces = 0
        self._burst_start_time = 0.0
        self._in_editing_mode = False
        self._editing_mode_start = 0.0

        # Gaming state — set externally by ActivityDetector via biotype_app
        self._is_gaming = False
        self._gaming_total_s = 0.0

    # ── Public API ────────────────────────────────────────────────────────

    def add_event(self, event_dict: dict):
        """Call this for every keystroke event."""
        now = event_dict.get("timestamp", time.monotonic())

        with self._lock:
            self._window.append(event_dict)

            # ── Backspace burst detection ─────────────────────────────
            is_error = event_dict.get("error_flag", 0)
            if is_error:
                if self._consecutive_backspaces == 0:
                    self._burst_start_time = now
                self._consecutive_backspaces += 1
                elapsed = now - self._burst_start_time
                if (self._consecutive_backspaces >= BACKSPACE_BURST_COUNT
                        and elapsed <= BACKSPACE_BURST_WINDOW_S):
                    self._in_editing_mode = True
                    self._editing_mode_start = now
            else:
                self._consecutive_backspaces = 0

            # Reset editing mode after duration of normal typing
            if (self._in_editing_mode
                    and not is_error
                    and (now - self._editing_mode_start) > EDITING_MODE_DURATION_S):
                self._in_editing_mode = False

            # ── Track active typing time ──────────────────────────────
            if self._typing_start is None:
                self._typing_start = now
            else:
                gap = (now - self._last_active) * 1000 if self._last_active else 0
                if gap > LONG_PAUSE_GAP:
                    self._typing_today_s += (self._last_active - self._typing_start)
                    self._typing_start = now
                    self._last_long_pause = now

            self._last_active = now

            # ── Classify context ──────────────────────────────────────
            if len(self._window) >= CONTEXT_WINDOW:
                ctx = self._classify(list(self._window))
                if self._is_gaming:
                    ctx.label = "GAMING"
                    ctx.confidence = 1.0
                self._context = ctx

    def get_context(self) -> TypingContext:
        with self._lock:
            return self._context

    @property
    def is_gaming(self) -> bool:
        with self._lock:
            return self._is_gaming

    def set_gaming_state(self, is_gaming: bool, gaming_total_s: float = 0.0):
        """
        Set gaming state from the external ActivityDetector.
        gaming_total_s: total gaming seconds elapsed (including current session),
                        used to exclude gaming time from session_age_min.
        """
        with self._lock:
            self._is_gaming = is_gaming
            self._gaming_total_s = gaming_total_s

    def get_error_rate_multiplier(self) -> float:
        """Returns multiplier for error_rate feature: 0.0 during burst, 0.5 in
        editing mode cooldown, 1.0 otherwise."""
        with self._lock:
            if not self._in_editing_mode:
                return 1.0
            if self._consecutive_backspaces >= BACKSPACE_BURST_COUNT:
                return 0.0
            return 0.5

    def get_temporal(self) -> TemporalFeatures:
        tf = TemporalFeatures()
        now_mono = time.monotonic()  # Use monotonic for duration calculations
        with self._lock:
            # Exclude gaming time from session age.
            # _gaming_total_s is updated by set_gaming_state() from ActivityDetector,
            # which already includes the elapsed time of the current gaming session.
            tf.session_age_min = max(0.0, (now_mono - self._session_start - self._gaming_total_s) / 60.0)

            # Include current active typing span in total typing time
            active_span_s = 0.0
            if self._typing_start is not None and self._last_active is not None:
                active_span_s = self._last_active - self._typing_start
            tf.typing_today_min = (self._typing_today_s + active_span_s) / 60.0

            if self._last_long_pause:
                tf.break_recency_min = (now_mono - self._last_long_pause) / 60.0
            else:
                tf.break_recency_min = tf.session_age_min
        return tf

    def get_context_adjustment(self, raw_features: list) -> float:
        """
        Returns a multiplier [0.6 – 1.0] that reduces the fatigue score
        when the user is in a context that naturally produces slow/error typing.

        Examples:
          CODE context   → 0.75  (25% reduction — coding looks like fatigue)
          FOCUSED context→ 0.70  (30% reduction — deliberate slow typing)
          PROSE context  → 1.00  (no adjustment — baseline context)
          RAPID context  → 0.95  (slight reduction — very fast is normal for this person)
        """
        with self._lock:
            ctx = self._context

        adjustments = {
            "PROSE":   1.00,
            "CODE":    0.75,
            "FOCUSED": 0.70,
            "RAPID":   0.95,
            "GAMING":  0.00,  # scoring paused during gaming
        }
        base = adjustments.get(ctx.label, 1.00)

        # Blend by confidence — low confidence means partial adjustment
        adj = 1.0 - ctx.confidence * (1.0 - base)
        return max(0.6, min(1.0, adj))

    def update_baseline(self, features: list, context_label: str):
        """
        Incrementally update the per-context baseline using
        Welford's online algorithm (constant memory, no history needed).
        """
        with self._lock:
            if context_label not in self._baselines:
                self._baselines[context_label] = {
                    "mean": list(features),
                    "M2":   [0.0] * len(features),
                    "n":    0,
                }
            b = self._baselines[context_label]
            b["n"] += 1
            n = b["n"]
            for i, x in enumerate(features):
                delta  = x - b["mean"][i]
                b["mean"][i] += delta / n
                delta2 = x - b["mean"][i]
                b["M2"][i]   += delta * delta2

    def flag_suspicious_label(self, label: int, if_score: float) -> bool:
        """
        Returns True if a label looks suspicious (likely noise).
        Logic:
          - User says SHARP (0) but IF score is very high (>0.75) → suspicious
          - User says TIRED (2) but IF score is very low (<0.20) → suspicious
          - User has given 3+ contradictory labels today → suspicious
        """
        suspicious = False
        if label == 0 and if_score > 0.75:   suspicious = True
        if label == 2 and if_score < 0.20:   suspicious = True

        with self._lock:
            self._today_labels.append((label, if_score, time.time()))
            # Check for pattern of contradictions in last 5 labels
            recent = self._today_labels[-5:]
            if len(recent) >= 3:
                sharp_with_high = sum(1 for l,s,_ in recent if l==0 and s>0.60)
                tired_with_low  = sum(1 for l,s,_ in recent if l==2 and s<0.30)
                if sharp_with_high + tired_with_low >= 2:
                    suspicious = True

        return suspicious

    def get_label_weight(self, label: int, if_score: float) -> float:
        """
        Returns a weight [0.3 – 1.0] for an RF training sample.
        Contradictory labels get low weight rather than being discarded.
        This implements soft label noise handling.

        Weight = 1.0 means "trust this label fully"
        Weight = 0.3 means "use this label but with low confidence"
        """
        # Agreement: IF score and label point the same direction
        if label == 0 and if_score < 0.40:  return 1.0   # Sharp + low score = perfect
        if label == 1 and 0.35 < if_score < 0.70: return 1.0  # Okay + medium
        if label == 2 and if_score > 0.60:  return 1.0   # Tired + high score = perfect

        # Partial agreement
        if label == 0 and if_score < 0.60:  return 0.8
        if label == 2 and if_score > 0.40:  return 0.8

        # Contradiction — keep but low weight
        return 0.3

    # ── Context classification ─────────────────────────────────────────────

    def _classify(self, window: list) -> TypingContext:
        """Classify the current typing context from the event window."""
        n = len(window)
        if n < 10:
            return TypingContext()

        dwells   = [e.get("dwell_time",  100) for e in window]
        flights  = [e.get("flight_time",  80) for e in window if e.get("flight_time",0) >= 0]
        errors   = [e.get("error_flag",    0) for e in window]
        mods     = [e.get("modifier_flag", 0) for e in window]
        pauses   = [e.get("pause_flag",    0) for e in window]
        ts       = [e.get("timestamp",     0) for e in window]

        mf  = sum(flights)/len(flights) if flights else 120.0
        er  = sum(errors)/n
        mr  = sum(mods)/n
        pr  = sum(pauses)/n

        # Editing mode: suppress error_rate from backspace bursts
        if self._in_editing_mode:
            if self._consecutive_backspaces >= BACKSPACE_BURST_COUNT:
                er = 0.0   # active burst — zero out
            else:
                er *= 0.5  # post-burst 30s cooldown

        dur = ts[-1] - ts[0] if ts[-1] > ts[0] else 1.0
        kpm = (n / dur * 60) if dur > 0 else 0.0

        # Rule-based classification with confidence scoring
        scores = {"PROSE": 0.0, "CODE": 0.0, "FOCUSED": 0.0, "RAPID": 0.0}

        # RAPID: very fast typing
        if kpm > MIN_KPM_RAPID:
            scores["RAPID"] += 0.7
        elif kpm > 200:
            scores["RAPID"] += 0.3

        # CODE: high modifier + error rate, bursty pauses
        if mr > HIGH_MOD_RATE:   scores["CODE"] += 0.4
        if er > HIGH_ERROR_RATE: scores["CODE"] += 0.3
        if pr > 0.10:            scores["CODE"] += 0.2
        if mf > 200:             scores["CODE"] += 0.1  # long inter-key gaps

        # FOCUSED: very slow but low errors
        if kpm < MAX_KPM_FOCUSED and er < 0.03:
            scores["FOCUSED"] += 0.5
            if mf > 300:
                scores["FOCUSED"] += 0.3

        # Editing mode: boost FOCUSED to prevent misclassification as CODE
        if self._in_editing_mode:
            scores["FOCUSED"] += 0.4

        # PROSE: steady medium pace (default — gets points if others are low)
        if 80 <= kpm <= 260 and mr < 0.05 and er < 0.05:
            scores["PROSE"] += 0.5
        scores["PROSE"] += 0.1  # small prior toward PROSE

        # Pick winner
        label      = max(scores, key=scores.__getitem__)
        confidence = min(scores[label], 1.0)

        return TypingContext(
            label         = label,
            kpm           = kpm,
            modifier_rate = mr,
            error_rate    = er,
            pause_rate    = pr,
            mean_flight   = mf,
            confidence    = confidence,
        )
