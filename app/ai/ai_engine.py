"""
ai_engine.py — BioType ML Engine (Lightweight Version)
======================================================
This module processes typing and mouse features, manages the personal baseline,
and scores user fatigue using the lightweight light_ml module.
No dependencies on scikit-learn, numpy, pandas, or joblib.
"""

import threading
import time
import os
import pickle
from pathlib import Path
from typing import Optional
from collections import deque

# Import lightweight ML classes from our custom package
from app.ai.light_ml import IsolationForest, StandardScaler, GradientBoostingClassifier

CALIBRATION_TARGET = 500
WINDOW_SIZE        = 40
MOUSE_BUFFER_SIZE  = 30

DATA_DIR           = Path(os.getenv('APPDATA', os.path.expanduser('~'))) / 'BioType' / 'data'
IF_MODEL           = DATA_DIR / "if_model.pkl"
IF_SCALER          = DATA_DIR / "if_scaler.pkl"
RF_MODEL           = DATA_DIR / "rf_model.pkl"
RF_SCALER          = DATA_DIR / "rf_scaler.pkl"
BASELINE_FILE      = DATA_DIR / "baseline.pkl"
CALIBRATION_PROGRESS = DATA_DIR / "calibration_progress.pkl"

RF_MIN_LABELS      = 15

N_BASE     = 14
N_DELTA    = 14
N_TEMPORAL = 7
N_FEATURES = N_BASE + N_DELTA + N_TEMPORAL   # = 35

SMOOTH_ALPHA = 0.18
SMOOTH_ALPHA_FALL = 0.12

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

            key_metrics = ["kmp", "mean_dwell", "error_rate"]
            major_changes = []

            for i, name in enumerate(self.NAMES):
                if i >= len(base_vec) or name not in key_metrics:
                    continue

                v = base_vec[i]
                mean = self.means.get(name, v)
                std = max(self.stds.get(name, 1.0), 0.001)
                z_score = abs(v - mean) / std

                if z_score > 2.5:
                    change_type = "faster" if name == "kmp" and v > mean else "different"
                    major_changes.append({
                        "metric": name,
                        "z_score": round(z_score, 2),
                        "change": change_type
                    })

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
        with self._model_lock:
            v = float(max(0.0, min(1.0, score)))
            self._smoothed_score = v
            self._anomaly_score  = v

    def add_mouse_event(self, event_dict: dict):
        etype = event_dict.get("event_type"); val = event_dict.get("value", 0.0)
        with self._mouse_lock:
            if etype == "click":  self._click_intervals.append(val)
            elif etype == "move": self._cursor_velocities.append(val)

    # ── Calibration ────────────────────────────────────────────────────────

    def start_calibration(self):
        progress_restored = self.load_calibration_progress()
        if not progress_restored:
            with self._calib_lock:
                self._calib_buffer.clear()
                self._is_calibrating = True; self._is_calibrated = False
        with self._model_lock:
            self._anomaly_score = 0.0; self._smoothed_score = 0.0

    def add_event(self, event_dict: dict) -> Optional[float]:
        if self._context_engine:
            self._context_engine.add_event(event_dict)

        if self._context_engine and self._context_engine.is_gaming:
            self._was_gaming = True
            with self._model_lock:
                return self._smoothed_score

        if getattr(self, '_was_gaming', False):
            self._was_gaming = False
            with self._monitor_lock:
                self._monitor_buffer.clear()

        with self._calib_lock:
            calibrating = self._is_calibrating; calibrated = self._is_calibrated

        if calibrating:
            with self._calib_lock:
                self._calib_buffer.append(event_dict); count = len(self._calib_buffer)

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
            features = self._extract_features_rolling(data)
            if len(features) < 10:
                with self._calib_lock: self._is_calibrating = False; return

            X_base = [f[:N_BASE] for f in features]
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
            with open(IF_MODEL, "wb") as f_out:
                pickle.dump(model, f_out)
            with open(IF_SCALER, "wb") as f_out:
                pickle.dump(scaler, f_out)
            with open(BASELINE_FILE, "wb") as f_out:
                pickle.dump(self._baseline.to_dict(), f_out)

            self._clear_calibration_progress()

        except Exception as e:
            print(f"[BioType] IF error: {e}")
            with self._calib_lock: self._is_calibrating = False

    # ── RF Training ────────────────────────────────────────────────────────

    def train_rf(self, labels_data: list):
        t = threading.Thread(target=self._rf_train_worker, args=(labels_data,),
                             daemon=True, name="RF-Train")
        t.start()

    def _rf_train_worker(self, labels_data: list):
        try:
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

            # Ensure all feature vectors are padded or truncated to N_FEATURES
            X_full = []
            for feat in raw_features:
                if len(feat) < N_FEATURES:
                    feat = feat + [0.0] * (N_FEATURES - len(feat))
                else:
                    feat = feat[:N_FEATURES]
                X_full.append(feat)

            scaler = StandardScaler()
            X_sc   = scaler.fit_transform(X_full)

            model = GradientBoostingClassifier(
                n_estimators=25, max_depth=4,
                min_samples_leaf=2, random_state=42,
                learning_rate=0.08, subsample=0.8,
            )
            model.fit(X_sc, labels, sample_weight=adjusted_weights)

            with self._model_lock:
                self._rf_model = model; self._rf_scaler = scaler; self._rf_active = True

            DATA_DIR.mkdir(parents=True, exist_ok=True)
            with open(RF_MODEL, "wb") as f_out:
                pickle.dump(model, f_out)
            with open(RF_SCALER, "wb") as f_out:
                pickle.dump(scaler, f_out)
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

        # IF score (base features only)
        if_score = 0.0
        if if_model is not None and if_scaler is not None:
            try:
                X_if     = if_scaler.transform([base_vec[:N_BASE]])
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
                arr      = list(full_vec)
                expected = rf_scaler.n_features_in_ if hasattr(rf_scaler, 'n_features_in_') else len(arr)
                if len(arr) < expected:
                    arr = arr + [0.0] * (expected - len(arr))
                else:
                    arr = arr[:expected]
                proba   = rf_model.predict_proba(rf_scaler.transform([arr]))[0]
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

        if len(self._session_kpm_history) > 10:
            sorted_kpm = sorted(self._session_kpm_history, reverse=True)
            peak_idx = max(1, len(sorted_kpm) // 5)
            peak_kpm = sorted_kpm[peak_idx - 1]
            if peak_kpm > 0:
                slowdown = max(0, (peak_kpm - kpm) / peak_kpm)
                if slowdown > 0.25:
                    score += COLD_START_WEIGHTS["slowdown_pct"] * min(slowdown / 0.5, 1.0)
        return min(1.0, score)

    # ── Feature extraction ─────────────────────────────────────────────────

    def _extract_features_rolling(self, raw_data: list) -> list:
        valid = [e for e in raw_data if e.get("flight_time", -1) >= 0]
        result = []
        for i in range(WINDOW_SIZE, len(valid) + 1):
            sub_window = valid[i-WINDOW_SIZE:i]
            base = self._window_to_feature_fast(sub_window)
            if base is None:
                continue
            temporal = self._context_engine.get_temporal().as_list() if self._context_engine else [0.0] * N_TEMPORAL
            result.append(base + temporal)
        return result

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
        
        dur     = ts[-1] - ts[0]
        kpm     = (n / dur * 60) if dur > 0 else 0.0
        dr      = max(dwells) - min(dwells)
        cv      = (sd / md) if md > 0 else 0.0
        er      = sum(errors) / n
        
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
            
        mc = sum(ci) / len(ci) if ci else 0.0
        mv = sum(cv2) / len(cv2) if cv2 else 0.0
        return [md, sd, mf, sf, kpm, dr, cv, er, eb, pr, mpd, mr, mc, mv]

    # ── Persistence ────────────────────────────────────────────────────────

    def load_model(self) -> bool:
        loaded = False
        if IF_MODEL.exists() and IF_SCALER.exists():
            try:
                with self._model_lock:
                    with open(IF_SCALER, "rb") as f_in:
                        scaler = pickle.load(f_in)
                    if hasattr(scaler, 'n_features_in_') and scaler.n_features_in_ != N_BASE:
                        raise ValueError(f"Stale IF scaler: {scaler.n_features_in_} features, need {N_BASE}")
                    with open(IF_MODEL, "rb") as f_in:
                        self._if_model  = pickle.load(f_in)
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
                with open(BASELINE_FILE, "rb") as f_in:
                    self._baseline.from_dict(pickle.load(f_in))
                print(f"[BioType] Personal baseline loaded ({self._baseline._n} samples).")
            except Exception as e:
                print(f"[BioType] Baseline load failed: {e}")

        if RF_MODEL.exists() and RF_SCALER.exists():
            try:
                with self._model_lock:
                    with open(RF_MODEL, "rb") as f_in:
                        self._rf_model  = pickle.load(f_in)
                    with open(RF_SCALER, "rb") as f_in:
                        self._rf_scaler = pickle.load(f_in)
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
        with self._calib_lock:
            if self._is_calibrating and self._calib_buffer:
                try:
                    DATA_DIR.mkdir(parents=True, exist_ok=True)
                    progress_data = {
                        'buffer': list(self._calib_buffer),
                        'is_calibrating': self._is_calibrating,
                        'timestamp': time.time()
                    }
                    with open(CALIBRATION_PROGRESS, "wb") as f_out:
                        pickle.dump(progress_data, f_out)
                    print(f"[BioType] Calibration progress saved: {len(self._calib_buffer)}/500")
                except Exception as e:
                    print(f"[BioType] Failed to save calibration progress: {e}")

    def load_calibration_progress(self) -> bool:
        if not CALIBRATION_PROGRESS.exists():
            return False
        try:
            with open(CALIBRATION_PROGRESS, "rb") as f_in:
                progress_data = pickle.load(f_in)
            buffer = progress_data.get('buffer', [])
            was_calibrating = progress_data.get('is_calibrating', False)
            timestamp = progress_data.get('timestamp', 0)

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

        self._clear_calibration_progress()
        return False

    def _clear_calibration_progress(self):
        try:
            if CALIBRATION_PROGRESS.exists():
                CALIBRATION_PROGRESS.unlink()
        except Exception:
            pass

    def check_typing_evolution(self, base_vec: list) -> dict:
        return self._baseline.check_major_drift(base_vec)

    def should_suggest_recalibration(self) -> bool:
        return hasattr(self, '_last_drift_check') and self._last_drift_check.get('drift_detected', False)

    def get_performance_summary(self) -> dict:
        if not self._baseline.is_ready():
            return {"ready": False, "message": "Baseline still learning your patterns..."}
        summary = {"ready": True, "baseline_samples": self._baseline._n}
        if self._baseline.means:
            kpm_baseline = self._baseline.means.get('kpm', 0)
            error_baseline = self._baseline.means.get('error_rate', 0)
            summary.update({
                "baseline_kpm": round(kpm_baseline, 1),
                "baseline_error_rate": round(error_baseline * 100, 2)
            })
        return summary

    def soft_reset(self):
        with self._monitor_lock: self._monitor_buffer.clear()
        with self._mouse_lock:
            self._click_intervals.clear(); self._cursor_velocities.clear()
        self._session_kpm_history.clear()
        with self._model_lock:
            self._anomaly_score = 0.0; self._smoothed_score = 0.0

    def reset(self):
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
