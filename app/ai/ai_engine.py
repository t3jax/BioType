"""
ai_engine.py — BioType v9
===========================
Accuracy improvements vs v8:

1. DELTA FEATURES — RF now trains on *relative drift* from personal baseline,
   not raw absolute values. "flight_time = 280ms" means nothing;
   "flight_time is 35% above YOUR normal" is the real fatigue signal.

2. LARGER SCORING WINDOW — 20 → 40 keystrokes. Reduces noise from single
   accidental pauses, copy-pastes, phone distractions.

3. EXPONENTIAL SMOOTHING on output score — eliminates score spiking.
   Raw score smoothed with alpha=0.25 so it rises/falls gradually.

4. PERSONAL BASELINE TRACKING — continuously updates rolling baseline of
   YOUR normal typing during focused periods. Delta features computed
   against this live personal baseline.

5. DRIFT DETECTOR — measures how far you've drifted from YOUR calibration
   baseline in the fatigue direction (slow/erratic/errors), not just
   "is this window unusual" (which IF does blindly).

6. LABEL BIAS CORRECTION — users systematically under-report fatigue.
   Applies correction so "Okay" labels near high scores get reduced weight.

7. GRADIENT BOOSTING instead of Random Forest — more accurate for small
   datasets, handles 3-class imbalance better.

8. COLD START HEURISTICS — universally-true rules used before personal
   data accumulates (error spike, session age, late night, KPM drop).
"""

import threading
import time
import os
from pathlib import Path
from typing import Optional
from collections import deque
import joblib

CALIBRATION_TARGET = 500
WINDOW_SIZE        = 40        # was 20 — doubled for noise reduction
MOUSE_BUFFER_SIZE  = 30
DATA_DIR           = Path(os.getenv('APPDATA', os.path.expanduser('~'))) / 'BioType' / 'data'
IF_MODEL           = DATA_DIR / "if_model.joblib"
IF_SCALER          = DATA_DIR / "if_scaler.joblib"
RF_MODEL           = DATA_DIR / "rf_model.joblib"
RF_SCALER          = DATA_DIR / "rf_scaler.joblib"
BASELINE_FILE      = DATA_DIR / "baseline.joblib"
CALIBRATION_PROGRESS = DATA_DIR / "calibration_progress.joblib"
RF_MIN_LABELS      = 15

N_BASE     = 14
N_DELTA    = 14
N_TEMPORAL = 7
N_FEATURES = N_BASE + N_DELTA + N_TEMPORAL   # = 35

SMOOTH_ALPHA = 0.18         # More gradual rise - was 0.25
SMOOTH_ALPHA_FALL = 0.12    # Gentler fall - was 0.25 * 0.6 = 0.15

COLD_START_WEIGHTS = {
    "session_age_60plus": 0.15,
    "late_night":         0.10,
    "error_spike":        0.20,
    "slowdown_pct":       0.30,
    "pause_spike":        0.15,
}


class PersonalBaseline:
    """
    Tracks rolling statistics of YOUR normal typing.
    Updated only during FOCUSED/fresh periods (score < 0.35).
    """
    def __init__(self):
        self.means = {}
        self.stds  = {}
        self._n    = 0
        self._lock = threading.Lock()
        self.NAMES = [
            "mean_dwell","std_dwell","mean_flight","std_flight","kpm",
            "dwell_range","cv_dwell","error_rate","error_burst","pause_rate",
            "mean_pause_dur","modifier_rate","mean_click_interval","cursor_velocity"
        ]

    def update(self, base_vec: list, current_score: float):
        if current_score > 0.35:
            return
        with self._lock:
            for i, name in enumerate(self.NAMES):
                if i >= len(base_vec): break
                v = base_vec[i]
                if name not in self.means:
                    self.means[name] = v
                    self.stds[name]  = 0.0
                else:
                    alpha    = max(0.05, 1.0 / (self._n + 1))
                    old_mean = self.means[name]
                    self.means[name] = old_mean + alpha * (v - old_mean)
                    self.stds[name]  = self.stds[name] + alpha * (
                        abs(v - old_mean) - self.stds[name]
                    )
            self._n += 1

    def compute_deltas(self, base_vec: list) -> list:
        with self._lock:
            deltas = []
            for i, name in enumerate(self.NAMES):
                if i >= len(base_vec):
                    deltas.append(0.0)
                    continue
                v     = base_vec[i]
                mean  = self.means.get(name, v)
                std   = max(self.stds.get(name, 1.0), 0.001)
                delta = max(-3.0, min(3.0, (v - mean) / std))
                deltas.append(float(delta))
            return deltas

    def is_ready(self) -> bool:
        with self._lock:
            return self._n >= 50

    def check_major_drift(self, base_vec: list) -> dict:
        """Check if typing has changed significantly, suggesting recalibration."""
        with self._lock:
            if not self.is_ready() or len(base_vec) == 0:
                return {"drift_detected": False, "reason": "insufficient_data"}

            # Key metrics to check for major changes
            key_metrics = ["kmp", "mean_dwell", "error_rate"]
            major_changes = []

            for i, name in enumerate(self.NAMES):
                if i >= len(base_vec) or name not in key_metrics:
                    continue

                v = base_vec[i]
                mean = self.means.get(name, v)
                std = max(self.stds.get(name, 1.0), 0.001)
                z_score = abs(v - mean) / std

                # Detect major improvement/change (>2.5 std deviations)
                if z_score > 2.5:
                    change_type = "faster" if name == "kmp" and v > mean else "different"
                    major_changes.append({
                        "metric": name,
                        "z_score": round(z_score, 2),
                        "change": change_type
                    })

            # Suggest recalibration if multiple major changes detected
            drift_detected = len(major_changes) >= 2
            return {
                "drift_detected": drift_detected,
                "changes": major_changes,
                "samples": self._n,
                "reason": "typing_improvement" if drift_detected else "normal_variation"
            }

    def to_dict(self) -> dict:
        with self._lock:
            return {"means": dict(self.means), "stds": dict(self.stds), "n": self._n}

    def from_dict(self, d: dict):
        with self._lock:
            self.means = d.get("means", {})
            self.stds  = d.get("stds",  {})
            self._n    = d.get("n", 0)


class FatigueEngine:
    def __init__(self):
        self._calib_lock   = threading.Lock()
        self._model_lock   = threading.Lock()
        self._mouse_lock   = threading.Lock()
        self._monitor_lock = threading.Lock()

        self._calib_buffer:      list  = []
        self._monitor_buffer:    deque = deque(maxlen=WINDOW_SIZE)
        self._click_intervals:   deque = deque(maxlen=MOUSE_BUFFER_SIZE)
        self._cursor_velocities: deque = deque(maxlen=MOUSE_BUFFER_SIZE)

        self._if_model  = None; self._if_scaler = None
        self._rf_model  = None; self._rf_scaler = None

        self._anomaly_score  = 0.0
        self._smoothed_score = 0.0
        self._is_calibrated  = False
        self._is_calibrating = False
        self._rf_active      = False
        self._train_thread: Optional[threading.Thread] = None
        self._last_features: list = []
        self._label_count   = 0

        self._baseline             = PersonalBaseline()
        self._session_start_time   = time.time()
        self._session_kpm_history: deque = deque(maxlen=20)
        self._context_engine       = None

    def set_context_engine(self, ctx):
        self._context_engine = ctx

    # ── Properties ────────────────────────────────────────────────────────

    @property
    def anomaly_score(self):
        with self._model_lock: return self._smoothed_score

    @property
    def is_calibrated(self):
        with self._calib_lock: return self._is_calibrated

    @property
    def is_calibrating(self):
        with self._calib_lock: return self._is_calibrating

    @property
    def calibration_count(self):
        with self._calib_lock: return len(self._calib_buffer)

    @property
    def rf_active(self):
        with self._model_lock: return self._rf_active

    @property
    def last_features(self):
        with self._model_lock: return list(self._last_features)

    def set_label_count(self, n):
        with self._model_lock: self._label_count = n

    def set_carry_score(self, score: float):
        """
        Force the smoothed score to a specific value (carry-over from gaming).
        Ensures work scoring resumes from the correct baseline rather than 0.
        """
        with self._model_lock:
            v = float(max(0.0, min(1.0, score)))
            self._smoothed_score = v
            self._anomaly_score  = v

    # ── Mouse ──────────────────────────────────────────────────────────────

    def add_mouse_event(self, event_dict: dict):
        etype = event_dict.get("event_type"); val = event_dict.get("value", 0.0)
        with self._mouse_lock:
            if etype == "click":  self._click_intervals.append(val)
            elif etype == "move": self._cursor_velocities.append(val)

    # ── Calibration ────────────────────────────────────────────────────────

    def start_calibration(self):
        # Try to restore any existing calibration progress first
        progress_restored = self.load_calibration_progress()

        if not progress_restored:
            with self._calib_lock:
                self._calib_buffer.clear()
                self._is_calibrating = True; self._is_calibrated = False
        # If progress was restored, we're already in calibrating state

        with self._model_lock:
            self._anomaly_score = 0.0; self._smoothed_score = 0.0

    def add_event(self, event_dict: dict) -> Optional[float]:
        if self._context_engine:
            self._context_engine.add_event(event_dict)

        # Gaming mode — freeze score, skip all scoring and baseline updates
        if self._context_engine and self._context_engine.is_gaming:
            self._was_gaming = True
            with self._model_lock:
                return self._smoothed_score

        # Exiting gaming — clear stale buffer so gaming data doesn't affect scores
        if getattr(self, '_was_gaming', False):
            self._was_gaming = False
            with self._monitor_lock:
                self._monitor_buffer.clear()

        with self._calib_lock:
            calibrating = self._is_calibrating; calibrated = self._is_calibrated

        if calibrating:
            with self._calib_lock:
                self._calib_buffer.append(event_dict); count = len(self._calib_buffer)

            # Save progress every 25 events to prevent loss on crash/close
            if count % 25 == 0:
                self.save_calibration_progress()

            if count >= CALIBRATION_TARGET:
                self._launch_if_training()
            return None

        if calibrated:
            with self._monitor_lock:
                self._monitor_buffer.append(event_dict)
                snapshot = list(self._monitor_buffer)
            if len(snapshot) >= WINDOW_SIZE:
                raw_score = self._score_window(snapshot)
                with self._model_lock:
                    prev  = self._smoothed_score
                    alpha = SMOOTH_ALPHA if raw_score >= prev else SMOOTH_ALPHA_FALL
                    self._smoothed_score = round(prev + alpha * (raw_score - prev), 4)
                    self._anomaly_score  = self._smoothed_score
                base_vec = self._last_features[:N_BASE] if self._last_features else []
                if base_vec:
                    self._baseline.update(base_vec, self._smoothed_score)
                return self._smoothed_score
        return None

    # ── IF Training ────────────────────────────────────────────────────────

    def _launch_if_training(self):
        with self._calib_lock:
            if self._train_thread and self._train_thread.is_alive(): return
            snapshot = list(self._calib_buffer)
        t = threading.Thread(target=self._if_train_worker, args=(snapshot,),
                             daemon=True, name="IF-Train")
        with self._calib_lock: self._train_thread = t
        t.start()

    def _if_train_worker(self, data: list):
        try:
            import numpy as np
            import pandas as pd
            from sklearn.ensemble import IsolationForest
            from sklearn.preprocessing import StandardScaler

            df       = pd.DataFrame(data)
            features = self._extract_features_rolling(df, data)
            if len(features) < 10:
                with self._calib_lock: self._is_calibrating = False; return

            X_base = np.array([f[:N_BASE] for f in features], dtype=np.float32)
            scaler = StandardScaler()
            X_sc   = scaler.fit_transform(X_base)
            model  = IsolationForest(n_estimators=150, contamination=0.05,
                                     random_state=42, n_jobs=1,
                                     max_samples=min(256, len(X_base)))
            model.fit(X_sc)

            for f in features:
                self._baseline.update(f[:N_BASE], 0.0)

            with self._model_lock:
                self._if_model = model; self._if_scaler = scaler
            with self._calib_lock:
                self._is_calibrated = True; self._is_calibrating = False
                self._calib_buffer.clear()

            DATA_DIR.mkdir(parents=True, exist_ok=True)
            joblib.dump(model,  IF_MODEL,  compress=3)
            joblib.dump(scaler, IF_SCALER, compress=3)
            joblib.dump(self._baseline.to_dict(), BASELINE_FILE, compress=3)

            # Clear calibration progress since we're now calibrated
            self._clear_calibration_progress()

        except Exception as e:
            print(f"[BioType] IF error: {e}")
            with self._calib_lock: self._is_calibrating = False

    # ── RF / Gradient Boosting Training ────────────────────────────────────

    def train_rf(self, labels_data: list):
        t = threading.Thread(target=self._rf_train_worker, args=(labels_data,),
                             daemon=True, name="RF-Train")
        t.start()

    def _rf_train_worker(self, labels_data: list):
        try:
            import numpy as np
            from sklearn.ensemble import GradientBoostingClassifier
            from sklearn.preprocessing import StandardScaler

            valid = [d for d in labels_data if d.get("features")]
            if len(valid) < RF_MIN_LABELS: return

            raw_features = [d["features"] for d in valid]
            labels       = [d["label"]    for d in valid]
            weights      = [d.get("weight", 1.0) for d in valid]

            # Label bias correction
            adjusted_weights = []
            for i, (lbl, w) in enumerate(zip(labels, weights)):
                score_at = valid[i].get("score_at", 0.5) if isinstance(valid[i], dict) else 0.5
                if lbl == 1 and score_at > 0.60:
                    adjusted_weights.append(w * 0.5)
                elif lbl == 0 and score_at > 0.50:
                    adjusted_weights.append(w * 0.4)
                else:
                    adjusted_weights.append(w)

            X_raw = np.array(raw_features, dtype=np.float32)
            y     = np.array(labels)
            w_arr = np.array(adjusted_weights, dtype=np.float32)

            if X_raw.shape[1] < N_FEATURES:
                pad   = np.zeros((X_raw.shape[0], N_FEATURES - X_raw.shape[1]), dtype=np.float32)
                X_raw = np.hstack([X_raw, pad])
            else:
                X_raw = X_raw[:, :N_FEATURES]

            # Features already include base + delta + temporal (35 columns total)
            # No need to recompute deltas - they were computed at label capture time
            X_full = X_raw

            scaler = StandardScaler()
            X_sc   = scaler.fit_transform(X_full)

            model = GradientBoostingClassifier(
                n_estimators=100, learning_rate=0.08,
                max_depth=3, min_samples_leaf=2,
                random_state=42, subsample=0.8,
            )
            model.fit(X_sc, y, sample_weight=w_arr)

            if len(valid) >= 30:
                try:
                    from sklearn.model_selection import cross_val_score
                    cv = cross_val_score(model, X_sc, y, cv=3, scoring="accuracy")
                    print(f"[BioType] GB cross-val: {cv.mean():.1%} ± {cv.std():.1%}")
                except Exception:
                    pass

            with self._model_lock:
                self._rf_model = model; self._rf_scaler = scaler; self._rf_active = True

            DATA_DIR.mkdir(parents=True, exist_ok=True)
            joblib.dump(model,  RF_MODEL,  compress=3)
            joblib.dump(scaler, RF_SCALER, compress=3)
            print(f"[BioType] Gradient Boosting trained on {len(labels)} labels.")

        except Exception as e:
            print(f"[BioType] RF/GB error: {e}")
            import traceback; traceback.print_exc()

    # ── Scoring ────────────────────────────────────────────────────────────

    def _score_window(self, snapshot: list) -> float:
        with self._model_lock:
            if_model  = self._if_model;  if_scaler = self._if_scaler
            rf_model  = self._rf_model;  rf_scaler = self._rf_scaler
            rf_active = self._rf_active; n_labels  = self._label_count

        base_vec = self._window_to_feature_fast(snapshot)
        if base_vec is None:
            return self._smoothed_score

        temporal_vec = self._context_engine.get_temporal().as_list() if self._context_engine else [0.0] * N_TEMPORAL
        delta_vec    = self._baseline.compute_deltas(base_vec) if self._baseline.is_ready() else [0.0] * N_BASE
        full_vec     = base_vec + delta_vec + temporal_vec

        with self._model_lock:
            self._last_features = full_vec

        import numpy as np

        # IF score (base features only)
        if_score = 0.0
        if if_model is not None and if_scaler is not None:
            try:
                X_if     = if_scaler.transform(np.array([base_vec[:N_BASE]], dtype=np.float32))
                raw_if   = if_model.decision_function(X_if)[0]
                if_score = float(1.0 - min(max((raw_if + 0.5) / 1.0, 0.0), 1.0))
                if self._context_engine:
                    if_score *= self._context_engine.get_context_adjustment(base_vec)
            except Exception:
                if_score = 0.0

        # Drift score (directional, personalised)
        drift_score = 0.0
        if self._baseline.is_ready():
            FATIGUE_DIR     = [1, 1, 1, 1, -1, 1, 1, 1, 1, 1, 1, 0, 0, 0]
            FEAT_WEIGHTS    = [2.0, 1.0, 2.0, 1.0, 2.5, 1.0, 1.5, 3.0, 2.0, 2.5, 1.5, 0.5, 0.3, 0.3]
            weighted_drift  = 0.0; total_weight = 0.0
            for delta, direction, weight in zip(delta_vec[:N_BASE], FATIGUE_DIR, FEAT_WEIGHTS):
                if direction == 0: continue
                fatigue_delta  = delta * direction
                weighted_drift += max(0.0, fatigue_delta) * weight
                total_weight   += weight
            if total_weight > 0:
                drift_score = min(1.0, weighted_drift / (total_weight * 1.5))

        # RF / GB score
        rf_score = 0.0
        if rf_active and rf_model is not None and rf_scaler is not None:
            try:
                arr      = np.array([full_vec], dtype=np.float32)
                expected = rf_scaler.n_features_in_ if hasattr(rf_scaler, 'n_features_in_') else arr.shape[1]
                if arr.shape[1] < expected:
                    arr = np.hstack([arr, np.zeros((1, expected - arr.shape[1]), dtype=np.float32)])
                elif arr.shape[1] > expected:
                    arr = arr[:, :expected]
                proba   = rf_model.predict_proba(rf_scaler.transform(arr))[0]
                classes = rf_model.classes_
                rf_score = sum((cls / 2.0) * proba[i] for i, cls in enumerate(classes))
            except Exception:
                rf_score = 0.0

        # Blend
        baseline_ready = self._baseline.is_ready()
        if rf_active and n_labels >= RF_MIN_LABELS:
            w_rf    = min(0.50 + (n_labels - RF_MIN_LABELS) * 0.012, 0.75)
            w_drift = 0.15 if baseline_ready else 0.0
            w_if    = max(0.0, 1.0 - w_rf - w_drift)
            score   = w_rf * rf_score + w_drift * drift_score + w_if * if_score
        elif baseline_ready:
            score = 0.55 * drift_score + 0.45 * if_score
        else:
            cold  = self._cold_start_score(base_vec)
            score = 0.6 * if_score + 0.4 * cold

        score = float(max(0.0, min(1.0, score)))

        # Periodic drift checking (every ~100 score calculations)
        if hasattr(self, '_score_count'):
            self._score_count += 1
        else:
            self._score_count = 1

        if self._score_count % 100 == 0 and base_vec:
            self._last_drift_check = self._baseline.check_major_drift(base_vec)

        return score

    # ── Cold start heuristics ──────────────────────────────────────────────

    def _cold_start_score(self, base_vec: list) -> float:
        if not base_vec or len(base_vec) < N_BASE:
            return 0.0
        kpm, error_rate, pause_rate = base_vec[4], base_vec[7], base_vec[9]
        score = 0.0
        if error_rate > 0.08:
            score += COLD_START_WEIGHTS["error_spike"] * min(error_rate / 0.15, 1.0)
        if pause_rate > 0.10:
            score += COLD_START_WEIGHTS["pause_spike"] * min(pause_rate / 0.20, 1.0)
        session_age_min = (time.time() - self._session_start_time) / 60
        if session_age_min > 60:
            score += COLD_START_WEIGHTS["session_age_60plus"] * min((session_age_min - 60) / 60, 1.0)
        hour = time.localtime().tm_hour
        if hour >= 22 or hour < 5:
            score += COLD_START_WEIGHTS["late_night"]
        if kpm > 0:
            self._session_kpm_history.append(kpm)

        # Use sliding percentile instead of just first 5 readings for more accurate peak detection
        if len(self._session_kpm_history) > 10:
            sorted_kpm = sorted(self._session_kpm_history, reverse=True)
            # Use 80th percentile as "personal peak" (top 20% of observed KPM values)
            peak_idx = max(1, len(sorted_kpm) // 5)
            peak_kpm = sorted_kpm[peak_idx - 1]
            if peak_kpm > 0:
                slowdown = max(0, (peak_kpm - kpm) / peak_kpm)
                if slowdown > 0.25:
                    score += COLD_START_WEIGHTS["slowdown_pct"] * min(slowdown / 0.5, 1.0)
        return min(1.0, score)

    # ── Feature extraction ─────────────────────────────────────────────────

    def _extract_features_rolling(self, df, raw_data: list) -> list:
        df     = df[df["flight_time"] >= 0].reset_index(drop=True)
        result = []
        for i in range(WINDOW_SIZE, len(df) + 1):
            base = self._window_to_feature_pd(df.iloc[i-WINDOW_SIZE:i])
            temporal = self._context_engine.get_temporal().as_list() if self._context_engine else [0.0] * N_TEMPORAL
            result.append(base + temporal)
        return result

    def _window_to_feature_pd(self, window) -> list:
        import numpy as np
        import pandas as pd
        dwell  = window["dwell_time"]; flight = window["flight_time"]; ts = window["timestamp"]
        md, sd = float(dwell.mean()), float(dwell.std(ddof=0))
        mf, sf = float(flight.mean()), float(flight.std(ddof=0))
        dur    = ts.iloc[-1] - ts.iloc[0]; n = len(window)
        kpm    = (n / dur * 60) if dur > 0 else 0.0
        dr     = float(dwell.max() - dwell.min()); cv = (sd / md) if md > 0 else 0.0
        ef     = window.get("error_flag",    pd.Series([0] * n)); er = float(ef.mean())
        mx = cr = 0
        for v in ef: cr = cr + 1 if v else 0; mx = max(mx, cr)
        eb     = mx / WINDOW_SIZE
        pf     = window.get("pause_flag",    pd.Series([0] * n))
        pdur   = window.get("pause_duration", pd.Series([0.0] * n))
        pr     = float(pf.mean())
        only   = pdur[pdur > 0]; mpd = float(only.mean()) if len(only) > 0 else 0.0
        if np.isnan(mpd): mpd = 0.0
        mf2    = window.get("modifier_flag", pd.Series([0] * n)); mr = float(mf2.mean())
        with self._mouse_lock:
            ci = list(self._click_intervals); cv2 = list(self._cursor_velocities)
        mc = sum(ci) / len(ci) if ci else 0.0; mv = sum(cv2) / len(cv2) if cv2 else 0.0
        return [md, sd, mf, sf, kpm, dr, cv, er, eb, pr, mpd, mr, mc, mv]

    def _window_to_feature_fast(self, snapshot: list) -> Optional[list]:
        valid   = [e for e in snapshot if e.get("flight_time", -1) >= 0]
        if len(valid) < WINDOW_SIZE: return None
        dwells  = [e["dwell_time"]            for e in valid]
        flights = [e["flight_time"]           for e in valid]
        ts      = [e["timestamp"]             for e in valid]
        errors  = [e.get("error_flag",    0)    for e in valid]
        pauses  = [e.get("pause_flag",    0)    for e in valid]
        pdurs   = [e.get("pause_duration", 0.0) for e in valid]
        mods    = [e.get("modifier_flag", 0)    for e in valid]
        n       = len(dwells)
        md      = sum(dwells) / n
        sd      = (sum((x - md) ** 2 for x in dwells) / n) ** 0.5
        mf      = sum(flights) / n
        sf      = (sum((x - mf) ** 2 for x in flights) / n) ** 0.5
        dur     = ts[-1] - ts[0]; kpm = (n / dur * 60) if dur > 0 else 0.0
        dr      = max(dwells) - min(dwells); cv = (sd / md) if md > 0 else 0.0
        er      = sum(errors) / n
        # Apply editing mode multiplier from context engine
        if self._context_engine:
            er *= self._context_engine.get_error_rate_multiplier()
        mx = cr = 0
        for v in errors: cr = cr + 1 if v else 0; mx = max(mx, cr)
        eb      = mx / WINDOW_SIZE
        pr      = sum(pauses) / n
        pd_pos  = [pdurs[i] for i in range(n) if pauses[i]]
        mpd     = sum(pd_pos) / len(pd_pos) if pd_pos else 0.0
        mr      = sum(mods) / n
        with self._mouse_lock:
            ci = list(self._click_intervals); cv2 = list(self._cursor_velocities)
        mc = sum(ci) / len(ci) if ci else 0.0; mv = sum(cv2) / len(cv2) if cv2 else 0.0
        return [md, sd, mf, sf, kpm, dr, cv, er, eb, pr, mpd, mr, mc, mv]

    # ── Persistence ────────────────────────────────────────────────────────

    def load_model(self) -> bool:
        loaded = False
        if IF_MODEL.exists() and IF_SCALER.exists():
            try:
                with self._model_lock:
                    scaler = joblib.load(IF_SCALER)
                    if hasattr(scaler, 'n_features_in_') and scaler.n_features_in_ != N_BASE:
                        raise ValueError(f"Stale IF scaler: {scaler.n_features_in_} features, need {N_BASE}")
                    self._if_model  = joblib.load(IF_MODEL)
                    self._if_scaler = scaler
                with self._calib_lock:
                    self._is_calibrated = True
                loaded = True
            except Exception as e:
                print(f"[BioType] Discarding old IF model ({e}) — please recalibrate.")
                for p in (IF_MODEL, IF_SCALER):
                    try:
                        if p.exists(): p.unlink()
                    except Exception: pass
                with self._model_lock:
                    self._if_model = self._if_scaler = None
                with self._calib_lock:
                    self._is_calibrated = False

        if BASELINE_FILE.exists():
            try:
                self._baseline.from_dict(joblib.load(BASELINE_FILE))
                print(f"[BioType] Personal baseline loaded ({self._baseline._n} samples).")
            except Exception as e:
                print(f"[BioType] Baseline load failed: {e}")

        if RF_MODEL.exists() and RF_SCALER.exists():
            try:
                with self._model_lock:
                    self._rf_model  = joblib.load(RF_MODEL)
                    self._rf_scaler = joblib.load(RF_SCALER)
                    self._rf_active = True
            except Exception as e:
                print(f"[BioType] Discarding RF model ({e}).")
                for p in (RF_MODEL, RF_SCALER):
                    try:
                        if p.exists(): p.unlink()
                    except Exception: pass
                with self._model_lock:
                    self._rf_model = self._rf_scaler = None; self._rf_active = False
        return loaded

    def save_calibration_progress(self):
        """Save current calibration progress to disk."""
        with self._calib_lock:
            if self._is_calibrating and self._calib_buffer:
                try:
                    DATA_DIR.mkdir(parents=True, exist_ok=True)
                    progress_data = {
                        'buffer': list(self._calib_buffer),
                        'is_calibrating': self._is_calibrating,
                        'timestamp': time.time()
                    }
                    joblib.dump(progress_data, CALIBRATION_PROGRESS, compress=3)
                    print(f"[BioType] Calibration progress saved: {len(self._calib_buffer)}/500")
                except Exception as e:
                    print(f"[BioType] Failed to save calibration progress: {e}")

    def load_calibration_progress(self) -> bool:
        """Load calibration progress from disk if available."""
        if not CALIBRATION_PROGRESS.exists():
            return False

        try:
            progress_data = joblib.load(CALIBRATION_PROGRESS)
            buffer = progress_data.get('buffer', [])
            was_calibrating = progress_data.get('is_calibrating', False)
            timestamp = progress_data.get('timestamp', 0)

            # Only restore if saved recently (within 24 hours) and was actually calibrating
            if was_calibrating and buffer and (time.time() - timestamp) < 86400:
                with self._calib_lock:
                    self._calib_buffer.clear()
                    self._calib_buffer.extend(buffer)
                    self._is_calibrating = True
                    self._is_calibrated = False
                print(f"[BioType] Calibration progress restored: {len(buffer)}/500")
                return True
        except Exception as e:
            print(f"[BioType] Failed to load calibration progress: {e}")

        # Clear stale progress file
        self._clear_calibration_progress()
        return False

    def _clear_calibration_progress(self):
        """Remove calibration progress file."""
        try:
            if CALIBRATION_PROGRESS.exists():
                CALIBRATION_PROGRESS.unlink()
        except Exception:
            pass

    def check_typing_evolution(self, base_vec: list) -> dict:
        """Check if user's typing has evolved significantly."""
        return self._baseline.check_major_drift(base_vec)

    def should_suggest_recalibration(self) -> bool:
        """Check if recalibration should be suggested based on recent drift."""
        return hasattr(self, '_last_drift_check') and self._last_drift_check.get('drift_detected', False)

    def get_performance_summary(self) -> dict:
        """Get current performance vs baseline for user feedback."""
        if not self._baseline.is_ready():
            return {"ready": False, "message": "Baseline still learning your patterns..."}

        # Calculate current vs baseline metrics
        summary = {"ready": True, "baseline_samples": self._baseline._n}

        # Get key metrics from baseline
        if self._baseline.means:
            kpm_baseline = self._baseline.means.get('kpm', 0)
            error_baseline = self._baseline.means.get('error_rate', 0)
            summary.update({
                "baseline_kpm": round(kpm_baseline, 1),
                "baseline_error_rate": round(error_baseline * 100, 2)
            })

        return summary

    def soft_reset(self):
        """Reset session data while preserving calibration and trained models."""
        # Only clear session-specific buffers, keep calibration and models
        with self._monitor_lock: self._monitor_buffer.clear()
        with self._mouse_lock:
            self._click_intervals.clear(); self._cursor_velocities.clear()
        self._session_kpm_history.clear()
        # Reset scores but keep models loaded
        with self._model_lock:
            self._anomaly_score = 0.0; self._smoothed_score = 0.0

    def reset(self):
        """Complete reset - clears calibration, models, and all session data."""
        with self._calib_lock:
            self._calib_buffer.clear(); self._is_calibrated = self._is_calibrating = False
        with self._model_lock:
            self._if_model = self._if_scaler = self._rf_model = self._rf_scaler = None
            self._rf_active = False; self._anomaly_score = 0.0; self._smoothed_score = 0.0
        with self._monitor_lock: self._monitor_buffer.clear()
        with self._mouse_lock:
            self._click_intervals.clear(); self._cursor_velocities.clear()
        self._baseline = PersonalBaseline()
        self._session_kpm_history.clear()
        for p in (IF_MODEL, IF_SCALER, RF_MODEL, RF_SCALER, BASELINE_FILE, CALIBRATION_PROGRESS):
            try:
                if p.exists(): p.unlink()
            except Exception: pass
