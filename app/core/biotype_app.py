"""
biotype_app.py — BioType v8
==============================
Key additions vs v7:
  - PresenceMonitor wired in — handles all absence/return scenarios
  - Score frozen during MICRO_BREAK and BREAK (don't penalise absence)
  - Session auto-ended on IDLE, fresh session on return
  - Break-resume check-in fires correctly (not on MICRO_BREAK return)
  - Absence duration shown in activity log
  - GUI status badge shows presence state during absence
"""

import threading, time, gc, math

from app.monitors.keystroke_capture import KeystrokeCapture, KeystrokeEvent, MouseCapture, MouseEvent
from app.ai.ai_engine import FatigueEngine, CALIBRATION_TARGET
from app.ai.context_engine import ContextEngine
from app.monitors.presence_monitor import PresenceMonitor, S_ACTIVE, S_MICRO_BREAK, S_BREAK, S_IDLE
from app.monitors.pause_manager import PauseManager
from app.ui.intervention_engine import InterventionEngine
from app.monitors.activity_detector import ActivityDetector
from app.ui.gui import BioTypeGUI
from app.ui.tray_notification import TrayManager
from app.ai.label_collector import LabelCollector, RF_MIN_LABELS
from app.core.database import Database

UI_REFRESH_ACTIVE = 800
UI_REFRESH_IDLE   = 2000
SCORE_LOG_EVERY   = 8
STATS_REFRESH_S   = 60
METRICS_BUF       = 40


class BioTypeApp:
    def __init__(self, auth_manager=None):
        self._auth = auth_manager
        self._db      = Database(auth_manager=self._auth)
        self._engine  = FatigueEngine()
        self._context = ContextEngine()
        self._engine.set_context_engine(self._context)

        # ── Activity detector (process-based gaming detection) ─────────────
        self._activity = ActivityDetector()
        self._activity.on_gaming_started = self._on_gaming_started
        self._activity.on_gaming_ended   = self._on_gaming_ended

        # Track gaming session start wall time (for DB logging)
        self._gaming_session_start: float = 0.0

        self._presence = PresenceMonitor(
            on_state_change  = self._on_presence_change,
            on_break_resume  = self._on_break_resume,
            on_idle_detected = self._on_idle_detected,
            on_session_resume= self._on_session_resume,
        )

        self._pause = PauseManager(
            on_session_boundary=self._on_idle_detected,  # reuse existing handler
            on_pause_start=None,                         # optional: could log it
            on_pause_end=None,                           # optional: could log it
        )

        self._intervention = InterventionEngine(db=self._db)
        self._intervention.on_tier1_trigger = self._on_tier1
        self._intervention.on_tier2_trigger = self._on_tier2
        self._intervention.on_tier3_trigger = self._on_tier3
        self._intervention.on_brightness_change = self._on_brightness_change

        self._capture = KeystrokeCapture(on_event=self._on_keystroke_event)
        self._mouse   = MouseCapture(on_event=self._on_mouse_event)
        self._gui     = BioTypeGUI(
            auth_manager=self._auth,
            on_login_success=self.start_app_engines,
            on_start_calibration=self._start_calibration,
            on_start_monitoring =self._start_monitoring,
            on_reset            =self._reset,
            on_quit             =self._quit,
        )
        self._tray = TrayManager(
            on_toggle=self._gui.toggle,
            on_show  =self._gui.show,
            on_quit  =self._quit,
            on_restore_brightness=self._do_restore_brightness,
        )
        self._labels = LabelCollector(on_checkin_needed=self._on_checkin_needed)

        self._gui._get_history  = self._db.get_score_history
        self._gui._get_stats    = self._get_stats_for_gui
        self._gui._get_settings = self._db.get_setting
        
        def _save_setting_wrapper(key, value):
            self._db.set_setting(key, value)
            self._apply_settings_to_components()
            
        self._gui._save_setting = _save_setting_wrapper
        self._gui._export_csv         = self._db.export_csv
        # Wire up GUI functions
        self._gui._export_labels_csv  = self._db.export_labels_csv
        self._gui.set_is_calibrating_func(lambda: self._engine.is_calibrating)
        self._gui._test_checkin_callback = self._trigger_manual_checkin
        
        self._gui._get_profile = self._auth.get_profile
        self._gui._update_profile = self._auth.update_profile
        
        # Apply initial settings from DB
        self._apply_settings_to_components()

    def _apply_settings_to_components(self):
        """Push current DB settings down to components like LabelCollector."""
        interval_min = float(self._db.get_setting("checkin_interval_min", "45"))
        threshold    = float(self._db.get_setting("alert_threshold", "0.65"))
        self._labels.update_settings(interval_min, threshold)

        self._mode            = "idle"
        self._running         = False
        self._engines_started = False
        self._pending_checkin = {}
        self._keystroke_count = 0
        self._score_log_tick  = 0
        self._last_stats_time = 0.0
        self._last_score      = 0.0     # frozen during breaks
        self._score_history   = []      # last 5 scores for trend calculation
        self._training_log_sent = False  # guard: log "training in background" only once

        self._buf_lock   = threading.Lock()
        self._dwells     = []; self._flights    = []
        self._timestamps = []; self._errors     = []
        self._pauses     = []; self._modifiers  = []
        self._clicks     = []; self._velocities = []

    def _get_stats_for_gui(self):
        s = self._db.get_stats()
        s["recent_sessions"] = self._db.get_recent_sessions(8)
        return s

    # ── Lifecycle ──────────────────────────────────────────────────────────────

    def run(self):
        self._running = True
        self._gui.run()
        self._shutdown()

    def start_app_engines(self):
        if self._engine.load_model():
            self._gui.set_monitor_btn_state(True)
            self._start_monitoring()
            self._restore_saved_score()
            self._gui.log("Saved model loaded — monitoring started automatically.")
        else:
            # Check for interrupted calibration progress
            if self._engine.load_calibration_progress():
                count = self._engine.calibration_count
                self._gui.log(f"📋 Calibration resumed from previous session: {count}/500")
                self._gui.update_calibration(count, CALIBRATION_TARGET)
                self._gui.set_calib_btn_state(False)  # Disable since already calibrating
            else:
                # Auto-start calibration — no manual click needed
                self._start_calibration()
                from app.ai.ai_engine import IF_MODEL
                if IF_MODEL.exists():
                    self._gui.log("Old model was incompatible — recalibrating automatically.")
                else:
                    self._gui.log("No model found — calibration started automatically.")

        n = self._labels.label_count
        self._engine.set_label_count(n)
        self._gui.update_ai_status(self._engine.rf_active, n)
        if n >= RF_MIN_LABELS and not self._engine.rf_active:
            self._engine.train_rf(self._db.get_all_labels() or self._labels.get_labels())

        self._update_stats_bar()
        self._capture.start()
        self._mouse.start()
        self._presence.start()
        self._activity.start()
        self._tray.start_tray()
        self._schedule_refresh()

        # First-run: prompt user to enable launch-at-login
        self._maybe_prompt_startup()
        self._engines_started = True

    def _shutdown(self):
        self._running = False
        if self._engines_started:
            if self._mode == "monitoring":
                # Persist current fatigue score for next launch
                self._db.set_setting("last_score", str(round(self._last_score, 4)))
                self._db.set_setting("last_score_time", str(time.time()))
                self._db.end_session(self._keystroke_count)
                self._gui.log("⏹️  MONITORING STOPPED - app shutting down")

            # Save calibration progress if in progress
            if self._engine.is_calibrating:
                self._engine.save_calibration_progress()

            self._intervention.restore_brightness()  # ensure brightness restored on exit
            self._presence.stop()
            self._pause.stop()
            self._activity.stop()
            self._capture.stop()
            self._mouse.stop()
            self._tray.stop_tray()
            self._labels.stop()

        self._db.stop()

    def _quit(self):
        self._shutdown()
        self._gui.destroy()

    def _maybe_prompt_startup(self):
        """On first run, ask user if they want BioType to launch at login."""
        asked = self._db.get_setting("startup_prompt_shown", "")
        if asked == "1":
            return  # already prompted
        try:
            from app.core.startup_manager import is_enabled, enable
            if is_enabled():
                self._db.set_setting("startup_prompt_shown", "1")
                return  # already enabled
        except Exception:
            return  # not on Windows

        def _ask():
            from tkinter import messagebox
            ans = messagebox.askyesno(
                "BioType — Launch at Login",
                "Would you like BioType to start automatically when Windows boots?\n\n"
                "This ensures fatigue monitoring begins as soon as you start working.\n"
                "You can change this later in Settings → App Behaviour.",
                parent=self._gui._root,
            )
            if ans:
                try:
                    from app.core.startup_manager import enable
                    if enable():
                        self._gui.log("✓  Launch at login enabled.")
                    else:
                        self._gui.log("⚠  Could not enable launch at login — check permissions.")
                except Exception as e:
                    self._gui.log(f"⚠  Startup setup failed: {e}")
            else:
                self._gui.log("Launch at login skipped — enable anytime in Settings.")
            self._db.set_setting("startup_prompt_shown", "1")

        # Show after 1.5s so the main window is fully visible
        self._gui._root.after(1500, _ask)

    def _restore_saved_score(self):
        """Restore persisted fatigue score from previous session, with time-based decay."""
        try:
            saved_score = float(self._db.get_setting("last_score", "0.0"))
            saved_time  = float(self._db.get_setting("last_score_time", "0"))
        except (ValueError, TypeError):
            return

        if saved_score <= 0.01 or saved_time <= 0:
            return

        elapsed_min = (time.time() - saved_time) / 60.0
        if elapsed_min < 0 or elapsed_min >= 30:
            return  # clock skew or 30+ min away = fresh start

        # Exponential decay matching REAL break half-life (8 min)
        from app.monitors.pause_manager import REAL_HALF_LIFE_MIN
        decayed = saved_score * math.exp(-math.log(2) * elapsed_min / REAL_HALF_LIFE_MIN)
        decayed = max(0.0, min(1.0, decayed))

        if decayed < 0.02:
            return

        self._last_score = decayed
        self._engine.set_carry_score(decayed)
        self._gui.update_fatigue_score(decayed)
        self._gui.log(f"Previous score restored: {int(decayed * 100)}% (was {int(saved_score * 100)}%, decayed over {int(elapsed_min)}min)")

    # ── Presence callbacks ─────────────────────────────────────────────────────

    def _on_presence_change(self, old_state, new_state, gap_s):
        """Log every state transition to the activity log."""
        def _fmt(s):
            m, sec = divmod(int(s), 60)
            return f"{m}m {sec:02d}s" if m else f"{sec}s"

        msgs = {
            (S_ACTIVE,      S_MICRO_BREAK): lambda g: f"Short break started — score frozen",
            (S_MICRO_BREAK, S_BREAK):       lambda g: f"Break  ({_fmt(g)} away) — session paused",
            (S_ACTIVE,      S_BREAK):       lambda g: f"Break  ({_fmt(g)} away) — session paused",
            (S_BREAK,       S_ACTIVE):      lambda g: f"Back from break  ({_fmt(g)} away) — resuming",
            (S_MICRO_BREAK, S_ACTIVE):      lambda g: f"Back from short break — continuing",
            (S_ACTIVE,      S_IDLE):        lambda g: f"Idle detected  ({_fmt(g)} inactive) — session ended",
            (S_BREAK,       S_IDLE):        lambda g: f"Extended idle  ({_fmt(g)}) — session ended",
            (S_IDLE,        S_ACTIVE):      lambda g: f"Welcome back! Fresh session started.",
        }
        key = (old_state, new_state)
        msg_fn = msgs.get(key, lambda g: f"State: {old_state} → {new_state}")
        self._gui.log(msg_fn(gap_s))
        self._gui.update_presence(new_state, gap_s)

    def _on_break_resume(self, gap_s):
        """
        Fires when user returns from a BREAK (3–30 min).
        Show check-in — they just had a real break, good time to ask.
        BUT: don't use this for MICRO_BREAK (< 1 min) or IDLE — those
        either don't need check-in or need a fresh session.
        """
        if self._mode != "monitoring":
            return

        # ── Apply actual score decay based on break duration ──────────
        if self._last_score > 0.01:
            from app.monitors.pause_manager import SHORT_MAX, SHORT_HALF_LIFE_MIN, REAL_HALF_LIFE_MIN
            elapsed_min = gap_s / 60.0
            half_life = SHORT_HALF_LIFE_MIN if gap_s < SHORT_MAX else REAL_HALF_LIFE_MIN
            decay = math.exp(-math.log(2) * elapsed_min / half_life)
            new_score = self._last_score * decay
            self._last_score = new_score
            self._engine.set_carry_score(new_score)

        # Reset labels session timer so it doesn't immediately re-fire
        self._labels.reset_session_timer()
        # Trigger check-in after a short delay (let them settle)
        def _delayed():
            time.sleep(3.0)
            if self._mode == "monitoring":
                # Respect the minimum gap between check-ins using proper encapsulation
                if not self._labels.can_checkin_now():
                    print(f"[BioType] break_resume check-in suppressed — too soon after last check-in")
                    return
                self._labels.record_checkin_time()
                score    = self._engine.anomaly_score
                features = self._engine.last_features
                self._on_checkin_needed("break_resume", score, features)
        threading.Thread(target=_delayed, daemon=True).start()

    def _on_idle_detected(self, gap_s):
        """
        Fires when user has been absent 30+ min.
        End the current session — it's meaningless.
        Reset score to 0 (fresh state on return).
        """
        if self._mode == "monitoring":
            self._db.end_session(self._keystroke_count)
            self._keystroke_count = 0
            # Don't change self._mode — stay "monitoring" so fresh session starts on return
        m = int(gap_s // 60)
        self._gui.log(f"Idle for {m}+ min — session ended. Score reset.")
        self._gui.update_fatigue_score(0.0)
        self._last_score = 0.0
        self._intervention.on_idle()  # reset all snooze/override/brightness
        self._activity.reset_fatigue_metrics()   # gaming carry-over resets on IDLE
        self._context.set_gaming_state(False, 0.0)
        # Clear metric buffers — stale data from hours ago is useless
        with self._buf_lock:
            for lst in (self._dwells, self._flights, self._timestamps,
                        self._errors, self._pauses, self._modifiers,
                        self._clicks, self._velocities):
                lst.clear()

    def _on_session_resume(self):
        """
        Fires when user returns after IDLE (30+ min away).
        Start a fresh session — don't fire a check-in (they're fresh).
        """
        if self._mode == "monitoring":
            self._db.start_session("monitoring")
            self._labels.reset_session_timer()
            self._gui.log("Fresh session started — returning from idle.")

    # ── Gaming callbacks ───────────────────────────────────────────────────────

    def _on_gaming_started(self):
        """Fires when ActivityDetector detects a gaming process."""
        # Capture the current work score as the gaming fatigue baseline
        carry = self._last_score
        self._activity.set_carry_score(carry)
        self._gaming_session_start = time.time()

        # Tell context engine we're gaming (suppresses IF scoring, sets label=GAMING)
        gaming_total_s = self._activity.gaming_duration_min * 60.0
        self._context.set_gaming_state(True, gaming_total_s)

        self._gui.log("🎮 Gaming detected — work fatigue model paused, break cards still active")

    def _on_gaming_ended(self):
        """Fires when ActivityDetector detects return from gaming."""
        # Get the final gaming fatigue score and hand it to the work engine
        gaming_score = self._activity.compute_gaming_score()
        self._engine.set_carry_score(gaming_score)
        self._last_score = gaming_score

        gaming_min = self._activity.gaming_duration_min

        # Tell context engine gaming is over
        self._context.set_gaming_state(False, gaming_min * 60.0)

        # Log gaming session to DB
        try:
            carry = self._activity._carry_score  # score at gaming start
            self._db.log_gaming_session(
                process_name="gaming",
                start_time=self._gaming_session_start,
                end_time=time.time(),
                duration_min=round(gaming_min, 2),
                peak_score=round(gaming_score, 3),
                carry_over_score=round(carry, 3),
            )
        except Exception:
            pass

        msg = f"🎮 Gaming ended ({gaming_min:.0f} min) — carry score {int(gaming_score*100)}"
        self._gui.log(msg)

        # If gaming was 60+ min, fire a Tier 1 wake-up suggestion on work return
        if gaming_min >= 60:
            def _delayed_tier1():
                time.sleep(4.0)   # let the user settle back at their desk
                if self._mode == "monitoring" and not self._activity.is_gaming:
                    self._on_tier1()
                    self._gui.log("💡 60+ min gaming session — a short break before work is recommended")
            threading.Thread(target=_delayed_tier1, daemon=True).start()

    # ── Mode transitions ───────────────────────────────────────────────────────

    def _start_calibration(self):
        self._mode = "calibrating"
        self._training_log_sent = False
        self._engine.start_calibration()
        self._gui.set_calib_btn_state(False)
        self._gui.set_monitor_btn_state(False)
        self._gui.update_fatigue_score(0.0)
        self._tray.set_idle()
        self._keystroke_count = 0
        self._gui.log("Calibration started \u2014 type naturally in any application.")

    def _start_monitoring(self):
        if not self._engine.is_calibrated:
            self._gui.log("Please complete calibration first."); return
        self._mode = "monitoring"
        self._keystroke_count = 0
        self._db.start_session("monitoring")
        self._gui.log("▶️  MONITORING STARTED — fatigue detection active.")

    def _reset(self):
        if self._mode == "monitoring":
            self._db.end_session(self._keystroke_count)
            self._gui.log("⏹️  MONITORING STOPPED")
        self._mode = "idle"
        self._engine.soft_reset()
        self._last_score = 0.0
        self._intervention.on_idle()  # reset intervention state too
        self._activity.reset_fatigue_metrics()  # reset gaming carry-over on manual reset
        self._context.set_gaming_state(False, 0.0)
        with self._buf_lock:
            for lst in (self._dwells, self._flights, self._timestamps,
                        self._errors, self._pauses, self._modifiers,
                        self._clicks, self._velocities):
                lst.clear()
        self._gui.update_fatigue_score(0.0)
        self._gui.update_calibration(0, CALIBRATION_TARGET)
        self._gui.set_calib_btn_state(True)
        self._gui.set_monitor_btn_state(False)
        self._tray.set_idle()
        self._gui.log("Reset complete — session cleared, calibration preserved.")
        gc.collect()

    # ── Intervention callbacks ────────────────────────────────────────────────

    def _on_tier1(self):
        """Tier 1 triggered: tray notification + brightness dimmed."""
        try:
            from plyer import notification as plyer_notify
            plyer_notify.notify(
                title="BioType \u2014 Focus Dipping",
                message="Your focus is dipping. Consider finishing your "
                        "current thought and taking a short pause.",
                app_name="BioType", timeout=8)
        except Exception:
            pass
        self._gui.log("Tier 1: screen dimmed, sensitivity boosted")

    def _on_tier2(self, break_min, session_age_min):
        """Tier 2 triggered: show break suggestion card."""
        score = self._engine.anomaly_score

        def _start_break(bmin):
            self._intervention.start_break(2, bmin, score, session_age_min)
            self._gui.show_break_timer(
                bmin,
                on_break_end=lambda: self._gui.log(
                    f"Break complete! ({bmin} min) \u2014 welcome back."),
                on_early_end=lambda: self._gui.log("Break ended early \u2014 resuming."),
            )
            self._gui.log(f"Tier 2: {bmin}-min break started")

        def _snooze():
            self._intervention.snooze(2, 15)
            self._gui.log("Tier 2 snoozed for 15 min")

        def _override():
            self._intervention.override(2, score, session_age_min)
            self._gui.log("Tier 2 overridden \u2014 monitoring continues")

        def _ignore():
            self._intervention.dismiss(2)

        try:
            self._gui.show_tier2(
                break_min, session_age_min,
                on_start_break=_start_break,
                on_snooze=_snooze,
                on_override=_override,
                on_ignore=_ignore,
            )
        except Exception as e:
            print(f"[BioType] Tier 2 card error: {e}")

    def _on_tier3(self, session_age_min):
        """Tier 3 triggered: show critical alert card."""
        score = self._engine.anomaly_score

        def _start_break(bmin):
            self._intervention.start_break(3, bmin, score, session_age_min)
            self._gui.show_break_timer(
                bmin,
                on_break_end=lambda: self._gui.log(
                    f"Break complete! ({bmin} min) \u2014 great recovery."),
                on_early_end=lambda: self._gui.log("Break ended early."),
            )
            self._gui.log(f"Tier 3: {bmin}-min break started")

        def _snooze():
            self._intervention.snooze(3, 20)
            self._gui.log("Tier 3 snoozed for 20 min")

        def _override():
            self._intervention.override(3, score, session_age_min)
            self._gui.log("Tier 3 overridden \u2014 monitoring continues")

        try:
            self._gui.show_tier3(
                session_age_min,
                on_start_break=_start_break,
                on_snooze=_snooze,
                on_override=_override,
            )
        except Exception as e:
            print(f"[BioType] Tier 3 card error: {e}")

    def _on_brightness_change(self, is_dimmed):
        """Called when brightness changes — update tray menu state."""
        self._tray.set_brightness_state(is_dimmed)

    def _do_restore_brightness(self):
        """Called from tray menu to restore brightness."""
        self._intervention.restore_brightness()
        self._gui.log("Brightness restored manually")

    # ── Check-in ───────────────────────────────────────────────────────────────

    def _trigger_manual_checkin(self):
        """Manually trigger a check-in popup for testing."""
        with self._buf_lock:
            features = list(self._engine.last_features) if hasattr(self._engine, 'last_features') and self._engine.last_features else [0.0] * 35
        self._on_checkin_needed("manual_test", getattr(self._engine, 'anomaly_score', 0.0), features)

    def _on_checkin_needed(self, trigger, score, features):
        """Called from LabelCollector or break_resume — may be on any thread."""
        # Check-in popups are suppressed during gaming sessions
        if self._activity.is_gaming:
            print(f"[BioType] Check-in suppressed — gaming active (trigger={trigger})")
            return
        print(f"[BioType] Check-in triggered: {trigger}  score={score:.2f}")
        self._gui.log(f"Check-in triggered: {trigger}")
        self._pending_checkin = {"trigger": trigger, "score": score, "features": features}
        try:
            self._gui._root.after(0, self._show_checkin_card)
        except Exception as e:
            print(f"[BioType] Failed to schedule check-in card: {e}")

    def _show_checkin_card(self):
        p = self._pending_checkin
        if not p:
            print("[BioType] _show_checkin_card called but no pending checkin")
            return
        trigger  = p.get("trigger", "fallback_timer")
        score    = p.get("score",    0.0)
        features = p.get("features", [])
        self._pending_checkin = {}
        names = {0: "Sharp", 1: "Okay", 2: "Tired"}

        def on_label(lid):
            suspicious = self._context.flag_suspicious_label(lid, score)
            weight     = self._context.get_label_weight(lid, score)
            if suspicious:
                self._gui.log(
                    f"⚠  Label '{names[lid]}' looks unusual for score "
                    f"{int(score*100)} — saved with weight {weight:.1f}"
                )
            else:
                self._gui.log(f"Label saved: {names[lid]}  ({self._labels.label_count+1} total)")

            self._labels.store_label(lid, score, features, trigger)
            self._db.log_label(lid, names[lid], score, trigger, features, weight)

            n = self._labels.label_count
            self._engine.set_label_count(n)
            self._gui.update_ai_status(self._engine.rf_active, n)

            if n >= RF_MIN_LABELS and not self._engine.rf_active:
                self._gui.log("Training Random Forest in background…")
                self._engine.train_rf(self._db.get_all_labels() or self._labels.get_labels())
                self._gui._root.after(800, gc.collect)
            elif n >= RF_MIN_LABELS and n % 10 == 0:
                self._engine.train_rf(self._db.get_all_labels() or self._labels.get_labels())
            self._update_stats_bar()

        try:
            self._gui.show_checkin(trigger,
                                    on_label=on_label,
                                    on_skip=lambda: self._gui.log("Check-in skipped."))
            print(f"[BioType] Check-in card shown for trigger: {trigger}")
        except Exception as e:
            print(f"[BioType] Error showing check-in card: {e}")
            import traceback; traceback.print_exc()

    # ── Event handlers ─────────────────────────────────────────────────────────

    def _on_keystroke_event(self, event: KeystrokeEvent):
        # Notify presence monitor on every real keystroke
        self._presence.notify_input()

        # Feed keystroke to pause manager for score decay calculation
        self._pause.on_keystroke(self._engine.anomaly_score)

        self._engine.add_event(event.to_dict())
        self._keystroke_count += 1

        # Feed key interval to ActivityDetector gaming fatigue model
        if event.flight_time > 0:
            self._activity.feed_key_interval(event.flight_time)

        if event.flight_time >= 0:
            with self._buf_lock:
                self._dwells.append(event.dwell_time)
                self._flights.append(event.flight_time)
                self._timestamps.append(event.timestamp)
                self._errors.append(event.error_flag)
                self._pauses.append(event.pause_flag)
                self._modifiers.append(event.modifier_flag)
                if len(self._dwells) > METRICS_BUF:
                    self._dwells.pop(0);     self._flights.pop(0)
                    self._timestamps.pop(0); self._errors.pop(0)
                    self._pauses.pop(0);     self._modifiers.pop(0)

            if self._mode == "monitoring" and self._presence.is_active:
                if not self._activity.is_gaming:
                    self._labels.on_keystroke(
                        self._engine.anomaly_score,
                        self._engine.last_features,
                    )

    def _on_mouse_event(self, event: MouseEvent):
        # Mouse activity also counts as presence — prevents false idle
        # during video watching / reading
        self._presence.notify_input()
        self._engine.add_mouse_event(event.to_dict())
        with self._buf_lock:
            if event.event_type == "click":
                self._clicks.append(event.value)
                if len(self._clicks) > 20: self._clicks.pop(0)
                self._activity.feed_click_interval(event.value)
            elif event.event_type == "move":
                self._velocities.append(event.value)
                if len(self._velocities) > 20: self._velocities.pop(0)
                self._activity.feed_mouse_speed(event.value)

    # ── Refresh loop ───────────────────────────────────────────────────────────

    def _schedule_refresh(self):
        if not self._running: return
        self._refresh_ui()
        try:
            state    = self._gui._root.state()
            interval = UI_REFRESH_ACTIVE if state == "normal" else UI_REFRESH_IDLE
        except Exception:
            interval = UI_REFRESH_ACTIVE
        self._gui._root.after(interval, self._schedule_refresh)

    def _refresh_ui(self):
        # ── Calibration phase ─────────────────────────────────────────────────
        if self._mode == "calibrating":
            count = self._engine.calibration_count
            self._gui.update_calibration(count, CALIBRATION_TARGET)
            if count >= CALIBRATION_TARGET and self._engine.is_calibrating:
                if not self._training_log_sent:
                    self._gui.log("Samples collected — training in background…")
                    self._training_log_sent = True
            if self._engine.is_calibrated:
                self._mode = "monitoring"
                self._gui.set_monitor_btn_state(True)
                self._gui.set_calib_btn_state(True)
                self._gui.update_calibration(CALIBRATION_TARGET, CALIBRATION_TARGET)
                self._db.start_session("monitoring")
                self._gui.log("Calibration complete — monitoring started.")
                gc.collect()
            elif count >= CALIBRATION_TARGET and not self._engine.is_calibrating and not self._engine.is_calibrated:
                # Training finished with an error — unblock the UI so the user can retry
                self._mode = "idle"
                self._gui.set_calib_btn_state(True)
                self._gui.set_monitor_btn_state(False)
                self._gui.log("⚠️ Training failed — please click START CALIBRATION to retry.")

        # ── Monitoring phase ──────────────────────────────────────────────────
        if self._mode == "monitoring":
            presence = self._presence.state

            if presence == S_ACTIVE:
                # Check if in warm-up mode first
                if self._pause.is_warmup:
                    remaining = self._pause.warmup_remaining
                    self._gui.update_presence("WARMUP", remaining)
                else:
                    is_gaming = self._activity.is_gaming

                    # Sync context engine gaming state every refresh cycle
                    gaming_total_s = self._activity.gaming_duration_min * 60.0
                    self._context.set_gaming_state(is_gaming, gaming_total_s)

                    if is_gaming:
                        # ── Gaming mode ─────────────────────────────────────
                        # Score comes from gaming fatigue model (always >= carry score)
                        score = self._activity.compute_gaming_score()
                        self._last_score = score

                        self._score_history.append(score)
                        if len(self._score_history) > 5:
                            self._score_history.pop(0)

                        trend = 0
                        if len(self._score_history) >= 3:
                            recent_avg = sum(self._score_history[-3:]) / 3
                            older_avg  = sum(self._score_history[:2]) / 2 if len(self._score_history) >= 5 else self._score_history[0]
                            diff = recent_avg - older_avg
                            if diff > 0.05: trend = 1
                            elif diff < -0.05: trend = -1

                        self._gui.update_fatigue_score(score, trend=trend)
                        self._tray.update_anomaly(score)

                        # Interventions (Tier 1/2/3 + break cards) fire normally
                        tf  = self._context.get_temporal()
                        with self._buf_lock:
                            ts_list = list(self._timestamps)
                            d_list  = list(self._dwells)
                        dur = (ts_list[-1] - ts_list[0]) if len(ts_list) >= 2 else 0
                        kpm = (len(d_list) / dur * 60) if dur > 0 else 0.0
                        self._activity.feed_kpm(kpm)
                        self._intervention.on_score_update(score, tf.session_age_min, kpm)

                    else:
                        # ── Normal work mode ─────────────────────────────────
                        score = self._engine.anomaly_score
                        self._last_score = score

                        # Track score history for trend calculation
                        self._score_history.append(score)
                        if len(self._score_history) > 5:
                            self._score_history.pop(0)

                        # Calculate trend: 0=stable, 1=rising, -1=falling
                        trend = 0
                        if len(self._score_history) >= 3:
                            recent_avg = sum(self._score_history[-3:]) / 3
                            older_avg  = sum(self._score_history[:2]) / 2 if len(self._score_history) >= 5 else self._score_history[0]
                            diff = recent_avg - older_avg
                            if diff > 0.05: trend = 1
                            elif diff < -0.05: trend = -1

                        self._gui.update_fatigue_score(score, trend=trend)
                        self._tray.update_anomaly(score)

                        # Feed intervention engine
                        tf = self._context.get_temporal()
                        with self._buf_lock:
                            ts_list = list(self._timestamps)
                            d_list  = list(self._dwells)
                        dur = (ts_list[-1] - ts_list[0]) if len(ts_list) >= 2 else 0
                        kpm = (len(d_list) / dur * 60) if dur > 0 else 0.0
                        self._activity.feed_kpm(kpm)
                        self._intervention.on_score_update(score, tf.session_age_min, kpm)

                    self._score_log_tick += 1
                    if self._score_log_tick >= SCORE_LOG_EVERY:
                        self._score_log_tick = 0
                        self._db.log_score(score, rf_active=self._engine.rf_active)

                        # Check if typing evolution suggests recalibration (every ~50 cycles)
                        if hasattr(self, '_recalib_check_count'):
                            self._recalib_check_count += 1
                        else:
                            self._recalib_check_count = 1

                        if self._recalib_check_count >= 50:  # Check every ~50 score logs
                            self._recalib_check_count = 0
                            if self._engine.should_suggest_recalibration():
                                drift_info = getattr(self._engine, '_last_drift_check', {})
                                changes = drift_info.get('changes', [])
                                if changes:
                                    change_desc = f"typing speed/patterns"
                                    self._gui.log(f"💡 Your {change_desc} seem to have improved significantly!")
                                    self._gui.log("    Consider recalibrating for better accuracy.")
                                # Reset so we don't spam suggestions
                                self._engine._last_drift_check = {'drift_detected': False}

            elif presence in (S_MICRO_BREAK, S_BREAK):
                # Apply exponential decay during breaks instead of freezing
                decayed_score = self._pause.adjusted_score(self._last_score)
                self._gui.update_fatigue_score(decayed_score)
                # Don't log to DB during break (avoids fake entries)

            elif presence == S_IDLE:
                # Long idle — score was already reset by _on_idle_detected
                pass

        n = self._labels.label_count
        self._gui.update_ai_status(self._engine.rf_active, n)

        now = time.time()
        if now - self._last_stats_time > STATS_REFRESH_S:
            self._last_stats_time = now
            self._update_stats_bar()

        # Only refresh metrics when active (no stale data during breaks)
        if self._presence.is_active:
            self._refresh_metrics()

        # Update context display (gaming state already synced in the monitoring loop above)
        if self._mode == "monitoring" and self._presence.is_active:
            ctx = self._context.get_context()
            self._gui.update_context(ctx.label, ctx.confidence)

    def _update_stats_bar(self):
        stats = self._db.get_stats()
        presence_stats = self._presence.get_stats()
        self._gui.update_stats(
            stats["total_sessions"],
            stats["total_labels"],
            stats["avg_score_today"],
            presence_stats,
        )

    def _refresh_metrics(self):
        with self._buf_lock:
            d=list(self._dwells);   f=list(self._flights); ts=list(self._timestamps)
            er=list(self._errors);  pa=list(self._pauses);  mo=list(self._modifiers)
            cl=list(self._clicks);  ve=list(self._velocities)
        if not d: return
        n=len(d); md=sum(d)/n; mf=sum(f)/n
        sd=(sum((x-md)**2 for x in d)/n)**0.5
        cv=(sd/md) if md>0 else 0.0
        dur=ts[-1]-ts[0] if len(ts)>=2 else 0
        kpm=(n/dur*60) if dur>0 else 0.0
        err=sum(er)/n; pau=sum(pa)/n; mod=sum(mo)/n
        mc=sum(cl)/len(cl) if cl else 0.0
        mv=sum(ve)/len(ve) if ve else 0.0
        alert_str = "—"
        if self._mode == "monitoring":
            from app.ui.tray_notification import ALERT_DURATION_SECONDS, ANOMALY_ALERT_THRESHOLD
            a = self._tray._alert_start
            if a and self._engine.anomaly_score >= ANOMALY_ALERT_THRESHOLD:
                rem  = max(0, ALERT_DURATION_SECONDS - (time.time() - a))
                m, s = divmod(int(rem), 60)
                alert_str = f"{m}m {s:02d}s"
        self._gui.update_metrics({
            "mean_dwell":     f"{md:.0f} ms",
            "mean_flight":    f"{mf:.0f} ms",
            "kpm":            f"{kpm:.0f}",
            "cv_dwell":       f"{cv:.3f}",
            "error_rate":     f"{err*100:.1f}%",
            "pause_rate":     f"{pau*100:.1f}%",
            "modifier_rate":  f"{mod*100:.1f}%",
            "click_interval": f"{mc:.0f} ms" if mc else "—",
            "cursor_vel":     f"{mv:.1f} px" if mv else "—",
            "alert_timer":    alert_str,
        })
