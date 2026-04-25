"""database.py — BioType v6 (adds context columns)"""
import sqlite3, threading, time, queue, os
from pathlib import Path
from typing import Optional

DATA_DIR = Path(os.getenv('APPDATA', os.path.expanduser('~'))) / 'BioType' / 'data'
DB_PATH = DATA_DIR / "biotype.db"
_INS_SCORE = ("INSERT INTO scores(session_id,timestamp,score,raw_score,"
               "rf_active,app_bucket,tod_segment) VALUES(?,?,?,?,?,?,?)")
_INS_LABEL = ("INSERT INTO labels(session_id,timestamp,label,label_name,"
               "score_at,trigger,features,weight) VALUES(?,?,?,?,?,?,?,?)")
_INS_INTERVENTION = ("INSERT INTO interventions(timestamp,tier,score_at,"
                      "session_age_min,action_taken,break_duration_min) "
                      "VALUES(?,?,?,?,?,?)")
BATCH_SIZE = 20; BATCH_TIMEOUT = 5.0

class Database:
    def __init__(self, auth_manager=None):
        self._auth = auth_manager
        self._lock  = threading.Lock()
        self._queue: queue.Queue = queue.Queue()
        self._conn: Optional[sqlite3.Connection] = None
        self._session_id: Optional[int] = None
        self._session_start: Optional[float] = None
        self._score_sum = 0.0; self._score_count = 0
        DB_PATH.parent.mkdir(parents=True, exist_ok=True)
        self._init_db()
        self._running = True
        self._writer  = threading.Thread(target=self._write_loop, daemon=True, name="DB-Writer")
        self._writer.start()

    def _init_db(self):
        conn = sqlite3.connect(str(DB_PATH), check_same_thread=False)
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA synchronous=NORMAL")
        conn.execute("PRAGMA cache_size=-2000")
        conn.execute("PRAGMA temp_store=MEMORY")
        conn.executescript("""
            CREATE TABLE IF NOT EXISTS sessions (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                started_at REAL NOT NULL, ended_at REAL,
                duration_s REAL, avg_score REAL, max_score REAL,
                keystrokes INTEGER DEFAULT 0, mode TEXT DEFAULT 'monitoring'
            );
            CREATE TABLE IF NOT EXISTS scores (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                session_id INTEGER REFERENCES sessions(id),
                timestamp REAL NOT NULL,
                score REAL NOT NULL,
                raw_score REAL,
                rf_active INTEGER DEFAULT 0,
                app_bucket TEXT,
                tod_segment TEXT
            );
            CREATE TABLE IF NOT EXISTS labels (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                session_id INTEGER REFERENCES sessions(id),
                timestamp REAL NOT NULL,
                label INTEGER NOT NULL, label_name TEXT,
                score_at REAL, raw_score_at REAL,
                trigger TEXT, features TEXT, app_bucket TEXT,
                weight REAL DEFAULT 1.0
            );
            CREATE TABLE IF NOT EXISTS settings (
                key TEXT PRIMARY KEY, value TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS interventions (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                timestamp REAL,
                tier INTEGER,
                score_at REAL,
                session_age_min REAL,
                action_taken TEXT,
                break_duration_min INTEGER,
                recovery_score REAL,
                was_effective INTEGER
            );
            CREATE TABLE IF NOT EXISTS gaming_sessions (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                process_name TEXT,
                start_time REAL NOT NULL,
                end_time REAL,
                duration_min REAL,
                peak_score REAL,
                carry_over_score REAL
            );
            CREATE INDEX IF NOT EXISTS idx_scores_ts  ON scores(timestamp);
            CREATE INDEX IF NOT EXISTS idx_scores_sid ON scores(session_id);
            CREATE INDEX IF NOT EXISTS idx_scores_bucket ON scores(app_bucket);
            CREATE INDEX IF NOT EXISTS idx_interventions_ts ON interventions(timestamp);
        """)
        conn.commit()
        # Migration: add weight column to existing labels tables that predate it
        try:
            conn.execute("ALTER TABLE labels ADD COLUMN weight REAL DEFAULT 1.0")
            conn.commit()
        except Exception:
            pass  # column already exists — that's fine
        self._conn = conn
        for k,v in [("checkin_interval_min","45"),("alert_threshold","0.65"),
                    ("alert_duration_min","3"),("notification_cooldown","300")]:
            conn.execute("INSERT OR IGNORE INTO settings(key,value) VALUES(?,?)",(k,v))
        conn.commit()

    def start_session(self, mode="monitoring") -> int:
        now = time.time()
        with self._lock:
            cur = self._conn.execute("INSERT INTO sessions(started_at,mode) VALUES(?,?)",(now,mode))
            self._conn.commit()
            self._session_id=cur.lastrowid; self._session_start=now
            self._score_sum=0.0; self._score_count=0
        return self._session_id

    def end_session(self, keystrokes=0):
        with self._lock:
            if self._session_id is None: return
            now=time.time(); dur=now-(self._session_start or now)
            avg=self._score_sum/self._score_count if self._score_count else 0.0
            self._conn.execute(
                "UPDATE sessions SET ended_at=?,duration_s=?,avg_score=?,keystrokes=? WHERE id=?",
                (now,dur,avg,keystrokes,self._session_id))
            self._conn.commit(); self._session_id=None

    @property
    def current_session_id(self):
        with self._lock: return self._session_id

    def log_score(self, score: float, raw_score: float=0.0, rf_active=False,
                  app_bucket="casual", tod_segment="morning"):
        with self._lock:
            sid=self._session_id; self._score_sum+=score; self._score_count+=1
        self._queue.put(("score",(sid,time.time(),score,raw_score,
                                   1 if rf_active else 0,app_bucket,tod_segment)))

    def log_label(self, label:int, label_name:str, score:float,
                  trigger:str, features:list, weight:float=1.0,
                  raw_score:float=0.0, app_bucket:str="casual"):
        import json
        with self._lock: sid=self._session_id
        self._queue.put(("label",(sid,time.time(),label,label_name,score,
                                   trigger,json.dumps(features) if features else None,
                                   weight)))

    def get_score_history(self, hours=8) -> list:
        cutoff=time.time()-hours*3600
        with self._lock:
            return self._conn.execute(
                "SELECT timestamp,score,app_bucket FROM scores WHERE timestamp>? ORDER BY timestamp",
                (cutoff,)).fetchall()

    def get_recent_sessions(self, limit=10) -> list:
        with self._lock:
            return self._conn.execute("""
                SELECT id,started_at,duration_s,avg_score,keystrokes,mode
                FROM sessions WHERE ended_at IS NOT NULL
                ORDER BY started_at DESC LIMIT ?""",(limit,)).fetchall()

    def get_all_labels(self) -> list:
        import json
        with self._lock:
            rows=self._conn.execute(
                "SELECT label,features,COALESCE(weight,1.0) FROM labels WHERE features IS NOT NULL"
            ).fetchall()
        result=[]
        for label,feat_json,weight in rows:
            try:
                f=json.loads(feat_json)
                if f: result.append({"label":label,"features":f,"weight":weight})
            except Exception: pass
        return result

    def get_setting(self,key,default="")->str:
        with self._lock:
            row=self._conn.execute("SELECT value FROM settings WHERE key=?",(key,)).fetchone()
        return row[0] if row else default

    def set_setting(self,key,value):
        with self._lock:
            self._conn.execute("INSERT OR REPLACE INTO settings(key,value) VALUES(?,?)",(key,value))
            self._conn.commit()

    def get_stats(self)->dict:
        with self._lock:
            ts=self._conn.execute("SELECT COUNT(*) FROM sessions WHERE ended_at IS NOT NULL").fetchone()[0]
            tl=self._conn.execute("SELECT COUNT(*) FROM labels").fetchone()[0]
            avg=self._conn.execute("SELECT AVG(score) FROM scores WHERE timestamp>?",(time.time()-86400,)).fetchone()[0]
            # Per-bucket average today
            bucket_rows=self._conn.execute("""
                SELECT app_bucket, AVG(score), COUNT(*)
                FROM scores WHERE timestamp>? AND app_bucket IS NOT NULL
                GROUP BY app_bucket""",(time.time()-86400,)).fetchall()
        buckets={row[0]:{"avg":round(row[1],3),"count":row[2]} for row in bucket_rows}
        return {"total_sessions":ts,"total_labels":tl,
                "avg_score_today":round(avg or 0.0,3),"buckets_today":buckets}

    def export_csv(self,path=None)->str:
        if path is None: path = str(DATA_DIR / "export.csv")
        import csv
        with self._lock:
            rows=self._conn.execute(
                "SELECT timestamp,score,raw_score,app_bucket,tod_segment,rf_active FROM scores ORDER BY timestamp"
            ).fetchall()
        with open(path,"w",newline="") as f:
            w=csv.writer(f)
            w.writerow(["timestamp","score","raw_score","app_bucket","tod_segment","rf_active"])
            w.writerows(rows)
        return path

    def export_labels_csv(self, path=None) -> str:
        if path is None: path = str(DATA_DIR / "export_labels.csv")
        import csv
        with self._lock:
            rows = self._conn.execute(
                "SELECT timestamp,label,label_name,score_at,trigger,weight,features FROM labels ORDER BY timestamp"
            ).fetchall()
        with open(path, "w", newline="") as f:
            w = csv.writer(f)
            w.writerow(["timestamp", "label", "label_name", "score_at", "trigger", "weight", "features"])
            w.writerows(rows)
        return path

    def log_gaming_session(self, process_name: str, start_time: float,
                           end_time: float, duration_min: float,
                           peak_score: float, carry_over_score: float):
        """Record a completed gaming session."""
        with self._lock:
            self._conn.execute(
                "INSERT INTO gaming_sessions"
                "(process_name,start_time,end_time,duration_min,peak_score,carry_over_score)"
                " VALUES(?,?,?,?,?,?)",
                (process_name, start_time, end_time, duration_min,
                 peak_score, carry_over_score))
            self._conn.commit()

    # ── Intervention methods ───────────────────────────────────────────────

    def log_intervention(self, tier: int, score_at: float,
                         session_age_min: float, action_taken: str,
                         break_duration_min: int = 0) -> Optional[int]:
        """Log an intervention event. Returns the row id."""
        with self._lock:
            cur = self._conn.execute(
                _INS_INTERVENTION,
                (time.time(), tier, score_at, session_age_min,
                 action_taken, break_duration_min))
            self._conn.commit()
            return cur.lastrowid

    def update_intervention_recovery(self, intervention_id: int,
                                     recovery_score: float):
        """Update recovery data after a break. was_effective=1 if score dropped >0.15."""
        with self._lock:
            row = self._conn.execute(
                "SELECT score_at FROM interventions WHERE id=?",
                (intervention_id,)).fetchone()
            if row is None:
                return
            score_at = row[0]
            drop = (score_at or 0.0) - recovery_score
            effective = 1 if drop > 0.15 else 0
            self._conn.execute(
                "UPDATE interventions SET recovery_score=?, was_effective=? WHERE id=?",
                (recovery_score, effective, intervention_id))
            self._conn.commit()

    def get_intervention_stats(self) -> dict:
        """Return intervention statistics."""
        with self._lock:
            total = self._conn.execute(
                "SELECT COUNT(*) FROM interventions").fetchone()[0]
            breaks = self._conn.execute(
                "SELECT COUNT(*) FROM interventions WHERE action_taken='break_started'"
            ).fetchone()[0]
            effective = self._conn.execute(
                "SELECT COUNT(*) FROM interventions WHERE was_effective=1"
            ).fetchone()[0]
            overridden = self._conn.execute(
                "SELECT COUNT(*) FROM interventions WHERE action_taken='overridden'"
            ).fetchone()[0]
            by_tier = self._conn.execute(
                "SELECT tier, COUNT(*) FROM interventions GROUP BY tier"
            ).fetchall()
        eff_rate = (effective / breaks) if breaks > 0 else 0.0
        return {
            "total": total,
            "breaks_taken": breaks,
            "effective_breaks": effective,
            "effectiveness_rate": round(eff_rate, 2),
            "overridden": overridden,
            "by_tier": {r[0]: r[1] for r in by_tier},
        }

    def _write_loop(self):
        batch=[]; last_flush=time.time()
        while self._running:
            try:
                item=self._queue.get(timeout=0.5); batch.append(item)
            except queue.Empty: pass
            now=time.time()
            if batch and (len(batch)>=BATCH_SIZE or now-last_flush>=BATCH_TIMEOUT):
                self._flush_batch(batch); batch.clear(); last_flush=now
        if batch: self._flush_batch(batch)

    def _flush_batch(self,batch):
        try:
            with self._lock:
                sb_scores = []
                sb_labels = []
                for kind,data in batch:
                    if kind=="score": 
                        self._conn.execute(_INS_SCORE,data)
                        if self._auth and self._auth.is_authenticated:
                            sb_scores.append({
                                "session_id": data[0], "timestamp": data[1], "score": data[2],
                                "raw_score": data[3], "rf_active": data[4], "app_bucket": data[5], "tod_segment": data[6]
                            })
                    elif kind=="label": 
                        self._conn.execute(_INS_LABEL,data)
                        if self._auth and self._auth.is_authenticated:
                            sb_labels.append({
                                "session_id": data[0], "timestamp": data[1], "label": data[2], "label_name": data[3],
                                "score_at": data[4], "trigger": data[5], "features": data[6], "weight": data[7]
                            })
                self._conn.commit()
                
            # Push to supabase outside the lock to avoid blocking local inserts
            if self._auth and self._auth.is_authenticated:
                if sb_scores:
                    try: self._auth.supabase.table("scores").insert(sb_scores).execute()
                    except Exception as e: print(f"[Supabase Sync] Score Error: {e}")
                if sb_labels:
                    try: self._auth.supabase.table("labels").insert(sb_labels).execute()
                    except Exception as e: print(f"[Supabase Sync] Label Error: {e}")
                    
        except Exception as e: print(f"[BioType DB] {e}")

    def stop(self):
        self._running=False; self._writer.join(timeout=3.0)
        batch=[]
        while not self._queue.empty():
            try: batch.append(self._queue.get_nowait())
            except Exception: break
        if batch: self._flush_batch(batch)
        if self._conn:
            try: self._conn.close()
            except Exception: pass
