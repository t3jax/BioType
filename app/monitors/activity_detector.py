"""
activity_detector.py — BioType v8
===================================
Detects current activity type by inspecting the foreground Windows process.
Polls every 5 seconds using win32gui, win32process, psutil.

Returns WORK, GAMING, or IDLE.

WORK   — chrome, firefox, edge, code, pycharm, notepad, word, excel,
          outlook, slack, teams, discord, cursor, and any unknown process
GAMING — steam, epicgames, riotclient, valorant, fortnite, minecraft,
          csgo, dota, overwatch, apex, pubg, gta, cyberpunk, or any process
          running from Steam/Riot/Epic game directories
IDLE   — (reserved; idle detection remains in PresenceMonitor)

Unknown process  → WORK (safer default)
All errors       → fail silently, default to WORK

Gaming fatigue model
────────────────────
Session duration as base fatigue floor (increment added to carry score):
    < 30 min  →  0.00
   30–60 min  →  0.10
   60–90 min  →  0.20
     90+ min  →  0.30
Plus four live signals:
    mouse speed variance         (weight 0.12)
    click timing consistency     (weight 0.10)
    key rhythm consistency       (weight 0.10)
    KPM drop from session peak   (weight 0.13)

Score is always cumulative:
    WORK → GAMING  : gaming model starts from current work score
    GAMING → WORK  : work model starts from current gaming score
    Score resets only on IDLE (30+ min) or manual RESET MODEL

Callbacks (fire on a daemon thread, no return value expected):
    on_gaming_started()   — first poll that detects a gaming process
    on_gaming_ended()     — gaming → non-gaming transition
    on_work_resumed()     — same transition (convenience alias)
"""

import threading
import time
from collections import deque
from typing import Optional, Callable

# ── State constants ────────────────────────────────────────────────────────────
WORK   = "WORK"
GAMING = "GAMING"
IDLE   = "IDLE"

# ── Poll interval ─────────────────────────────────────────────────────────────
POLL_INTERVAL_S = 5.0

# ── Process name → activity classification ────────────────────────────────────
_WORK_PROCS = frozenset({
    "chrome", "firefox", "msedge", "msedgewebview2",
    "code", "code - insiders", "cursor",
    "pycharm64", "pycharm", "idea64", "devenv", "atom", "sublime_text",
    "notepad", "notepad++", "wordpad",
    "winword", "excel", "powerpnt", "onenote",
    "outlook", "thunderbird",
    "slack", "teams", "discord",
    "explorer",
})

_GAMING_PROCS = frozenset({
    "steam", "steamwebhelper",
    "epicgameslauncher", "epicwebhelper",
    "riotclientservices", "riotclient",
    "valorant", "valorant-win64-shipping",
    "fortnite", "fortniteclient-win64-shipping",
    "minecraft", "minecraftlauncher", "javaw",   # MC via Java
    "csgo", "cs2",
    "dota2",
    "overwatch", "overwatch2",
    "r5apex",                   # Apex Legends
    "tslgame",                  # PUBG
    "gta5", "gtav",
    "cyberpunk2077",
    "witcher3", "sekiro", "eldenring",
    "leagueclient", "leagueclientux",
    "pathofexile", "pathofexile2",
    "destiny2", "d2",
    "warframe",
    "rocketleague",
})

# Substrings in the exe path that indicate a game install directory
_GAMING_PATH_HINTS = (
    r"steam\steamapps",
    r"riot games",
    r"epicgames\launcher",
    r"epic games\launcher",
    r"program files\epic games",
    r"program files (x86)\epic games",
    r"program files\steam",
    r"program files (x86)\steam",
)

# ── Gaming fatigue duration floors ────────────────────────────────────────────
# (upper_bound_min, floor_increment)
_DURATION_FLOORS = (
    (30,         0.00),
    (60,         0.10),
    (90,         0.20),
    (float("inf"), 0.30),
)


class ActivityDetector:
    """
    Detects foreground process every 5 seconds to classify activity.
    Computes a gaming fatigue score that carries over from the work score.
    Thread-safe.
    """

    def __init__(self):
        self._lock    = threading.Lock()
        self._state   = WORK
        self._running = False
        self._thread: Optional[threading.Thread] = None

        # ── Callbacks ─────────────────────────────────────────────────────────
        self.on_gaming_started: Optional[Callable] = None
        self.on_gaming_ended:   Optional[Callable] = None
        self.on_work_resumed:   Optional[Callable] = None

        # ── Gaming session bookkeeping ────────────────────────────────────────
        self._gaming_started_at:   Optional[float] = None  # monotonic
        self._gaming_duration_min: float = 0.0             # accumulated excl. current

        # ── Carry-over score (set by biotype_app before gaming starts) ────────
        self._carry_score: float = 0.0

        # ── Fatigue signal buffers ─────────────────────────────────────────────
        self._mouse_speeds:    deque = deque(maxlen=120)
        self._click_intervals: deque = deque(maxlen=60)
        self._key_intervals:   deque = deque(maxlen=120)
        self._peak_kpm:   float = 0.0
        self._current_kpm: float = 0.0

    # ── Lifecycle ─────────────────────────────────────────────────────────────

    def start(self):
        self._running = True
        self._thread = threading.Thread(
            target=self._poll_loop, daemon=True, name="ActivityDetector"
        )
        self._thread.start()

    def stop(self):
        self._running = False

    # ── External score handoff ────────────────────────────────────────────────

    def set_carry_score(self, score: float):
        """Capture the current work score as the starting point for gaming fatigue."""
        with self._lock:
            self._carry_score = float(max(0.0, min(1.0, score)))

    def reset_fatigue_metrics(self):
        """
        Reset gaming fatigue inputs and accumulated duration.
        Called on IDLE or manual RESET MODEL.
        """
        with self._lock:
            self._mouse_speeds.clear()
            self._click_intervals.clear()
            self._key_intervals.clear()
            self._peak_kpm    = 0.0
            self._current_kpm = 0.0
            self._carry_score = 0.0
            self._gaming_duration_min = 0.0
            self._gaming_started_at   = None

    # ── Live signal feeds (call from biotype_app event handlers) ──────────────

    def feed_mouse_speed(self, velocity: float):
        """px/ms from MouseCapture move events."""
        with self._lock:
            self._mouse_speeds.append(float(velocity))

    def feed_click_interval(self, interval_ms: float):
        """Inter-click interval in ms from MouseCapture click events."""
        with self._lock:
            self._click_intervals.append(float(interval_ms))

    def feed_key_interval(self, flight_ms: float):
        """Key flight time in ms from KeystrokeCapture release events."""
        if flight_ms > 0:
            with self._lock:
                self._key_intervals.append(float(flight_ms))

    def feed_kpm(self, kpm: float):
        """Current KPM from the scoring refresh loop."""
        if kpm <= 0:
            return
        with self._lock:
            self._current_kpm = float(kpm)
            if kpm > self._peak_kpm:
                self._peak_kpm = float(kpm)

    # ── State queries ─────────────────────────────────────────────────────────

    @property
    def state(self) -> str:
        with self._lock:
            return self._state

    @property
    def is_gaming(self) -> bool:
        with self._lock:
            return self._state == GAMING

    @property
    def gaming_duration_min(self) -> float:
        """Total gaming minutes including the current session (live)."""
        with self._lock:
            total = self._gaming_duration_min
            if self._state == GAMING and self._gaming_started_at is not None:
                total += (time.monotonic() - self._gaming_started_at) / 60.0
            return total

    def compute_gaming_score(self) -> float:
        """
        Current gaming fatigue score = carry_score + fatigue_increment.
        Always >= carry_score. Clamped to [0, 1].
        """
        with self._lock:
            return self._compute_inner()

    # ── Internal computation ──────────────────────────────────────────────────

    def _compute_inner(self) -> float:
        """Must be called with self._lock held."""
        dur = self._gaming_duration_min
        if self._state == GAMING and self._gaming_started_at is not None:
            dur += (time.monotonic() - self._gaming_started_at) / 60.0

        # Duration-based floor
        floor = 0.0
        for upper, f in _DURATION_FLOORS:
            if dur < upper:
                floor = f
                break

        # Mouse speed variance (high CV → erratic movement → tired)
        mouse_score = 0.0
        speeds = list(self._mouse_speeds)
        if len(speeds) > 10:
            avg = sum(speeds) / len(speeds)
            std = (sum((x - avg) ** 2 for x in speeds) / len(speeds)) ** 0.5
            cv = std / max(avg, 1e-6)
            mouse_score = min(1.0, cv / 2.0) * 0.12

        # Click timing consistency (high CV → irregular → tired)
        click_score = 0.0
        clicks = list(self._click_intervals)
        if len(clicks) > 5:
            avg = sum(clicks) / len(clicks)
            std = (sum((x - avg) ** 2 for x in clicks) / len(clicks)) ** 0.5
            cv = std / max(avg, 1e-6)
            click_score = min(1.0, cv / 3.0) * 0.10

        # Key rhythm consistency (high CV → irregular → tired)
        rhythm_score = 0.0
        intervals = list(self._key_intervals)
        if len(intervals) > 10:
            avg = sum(intervals) / len(intervals)
            std = (sum((x - avg) ** 2 for x in intervals) / len(intervals)) ** 0.5
            cv = std / max(avg, 1e-6)
            rhythm_score = min(1.0, cv / 2.0) * 0.10

        # KPM drop from session peak (>20% drop contributes)
        kpm_drop_score = 0.0
        if self._peak_kpm > 0 and self._current_kpm > 0:
            drop = max(0.0, (self._peak_kpm - self._current_kpm) / self._peak_kpm)
            if drop > 0.20:
                kpm_drop_score = min(1.0, (drop - 0.20) / 0.30) * 0.13

        # Combined increment — at least the duration floor
        increment = max(floor, mouse_score + click_score + rhythm_score + kpm_drop_score)
        return float(min(1.0, self._carry_score + increment))

    # ── Poll loop ─────────────────────────────────────────────────────────────

    def _poll_loop(self):
        while self._running:
            try:
                self._tick()
            except Exception:
                pass   # fail silently
            time.sleep(POLL_INTERVAL_S)

    def _tick(self):
        new_state = self._detect_state()
        gaming_started = False
        gaming_ended   = False

        with self._lock:
            old_state = self._state
            if new_state != old_state:
                if new_state == GAMING:
                    self._gaming_started_at = time.monotonic()
                    gaming_started = True
                elif old_state == GAMING:
                    # Accumulate completed gaming session
                    if self._gaming_started_at is not None:
                        self._gaming_duration_min += (
                            (time.monotonic() - self._gaming_started_at) / 60.0
                        )
                    self._gaming_started_at = None
                    gaming_ended = True
                self._state = new_state

        if gaming_started:
            self._fire(self.on_gaming_started)

        if gaming_ended:
            self._fire(self.on_gaming_ended)
            self._fire(self.on_work_resumed)

    @staticmethod
    def _fire(cb: Optional[Callable]):
        if cb is None:
            return
        try:
            threading.Thread(target=cb, daemon=True).start()
        except Exception:
            pass

    # ── Process inspection ────────────────────────────────────────────────────

    def _detect_state(self) -> str:
        """
        Inspect the foreground process; return WORK, GAMING, or IDLE.
        All errors return WORK (safer default).
        """
        try:
            import win32gui
            import win32process
            import psutil

            hwnd = win32gui.GetForegroundWindow()
            if not hwnd:
                return WORK

            _, pid = win32process.GetWindowThreadProcessId(hwnd)
            if pid <= 0:
                return WORK

            try:
                proc     = psutil.Process(pid)
                raw_name = proc.name().lower()
                exe_path = ""
                try:
                    exe_path = proc.exe().lower()
                except (psutil.AccessDenied, Exception):
                    pass
            except (psutil.NoSuchProcess, psutil.AccessDenied, Exception):
                return WORK

            # Normalise: strip .exe suffix
            name = raw_name.replace(".exe", "").strip()

            # 1. Explicit gaming process name
            if name in _GAMING_PROCS:
                return GAMING

            # 2. Game install directory in exe path
            if exe_path:
                for hint in _GAMING_PATH_HINTS:
                    if hint in exe_path:
                        return GAMING

            # 3. Explicit work process name
            if name in _WORK_PROCS:
                return WORK

            # 4. Unknown process → WORK (safer default)
            return WORK

        except Exception:
            return WORK   # win32gui/psutil not available → default to WORK
