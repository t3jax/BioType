"""
gui.py  --  BioType v8
"""

import math, time, tkinter as tk, base64, io
from tkinter import ttk, filedialog, messagebox
from typing import Callable, Optional
from PIL import Image, ImageTk

# ── Palette ───────────────────────────────────────────────────────────────────
BG        = "#05050A"
SURF      = "#0A0A14"
SURF2     = "#0E0E1A"
SURF3     = "#161622"
BORDER    = "#1E1E2E"
BORDER2   = "#2A2A3E"
CYAN      = "#00F0FF"
CYAN2     = "#00C8E0"
CYAN_DIM  = "#0B3545"
AMBER     = "#FFB627"
AMBER_DIM = "#3D2D0A"
CRIMSON   = "#FF2D78"
CRIM_DIM  = "#3D0A24"
GREEN     = "#00FF87"
GREEN_DIM = "#0B3D22"
VIOLET    = "#BF5AF2"
TEXT1     = "#E0E0F0"
TEXT2     = "#8888AA"
TEXT3     = "#505070"

_MONO = "Consolas"
_UI   = "Segoe UI"

MAIN_W, MAIN_H = 1020, 700
LEFT_W          = 310
FLY_W,  FLY_H  = 370, 540
TIER2_AUTO_DISMISS_S = 45


def _sc(s): return GREEN if s < .40 else AMBER if s < .65 else CRIMSON
def _sd(s): return GREEN_DIM if s < .40 else AMBER_DIM if s < .65 else CRIM_DIM
def _sl(s): return "FOCUSED" if s < .40 else "TIRING" if s < .65 else "FATIGUED"

def _tod():
    h = time.localtime().tm_hour
    if h < 6:   return "NIGHT"
    if h < 12:  return "MORNING"
    if h < 17:  return "AFTERNOON"
    if h < 21:  return "EVENING"
    return "NIGHT"


# ── ArcGauge ──────────────────────────────────────────────────────────────────
class ArcGauge(tk.Canvas):
    def __init__(self, parent, size=150, **kw):
        super().__init__(parent, width=size, height=size,
                         bg=parent["bg"], highlightthickness=0, **kw)
        self._size = size; self._val = 0.0; self._tgt = 0.0
        self._draw(0.0)

    def animate_to(self, v):
        self._tgt = max(0.0, min(1.0, v)); self._step()

    def _step(self):
        d = self._tgt - self._val
        if abs(d) < 0.004:
            self._val = self._tgt; self._draw(self._val); return
        self._val += d * 0.16; self._draw(self._val)
        self.after(16, self._step)

    def _draw(self, v):
        self.delete("all")
        s = self._size; cx = cy = s // 2; r = s // 2 - 16
        col = _sc(v); dim = _sd(v)
        for i in range(31):
            a  = math.radians(-210 - i * (300 / 30))
            r1 = r + 4; r2 = r + (10 if i % 5 == 0 else 5)
            self.create_line(cx + r1*math.cos(a), cy - r1*math.sin(a),
                             cx + r2*math.cos(a), cy - r2*math.sin(a),
                             fill=BORDER2 if i%5==0 else BORDER,
                             width=2 if i%5==0 else 1)
        self.create_arc(cx-r, cy-r, cx+r, cy+r, start=-210, extent=-300,
                        outline=BORDER2, width=11, style="arc")
        if v > 0.005:
            ext = -int(300 * v)
            self.create_arc(cx-r, cy-r, cx+r, cy+r, start=-210, extent=ext,
                            outline=dim, width=18, style="arc")
            self.create_arc(cx-r, cy-r, cx+r, cy+r, start=-210, extent=ext,
                            outline=col, width=11, style="arc")
        ri = r - 20
        self.create_oval(cx-ri, cy-ri, cx+ri, cy+ri, fill=dim, outline="")
        self.create_text(cx, cy - 10, text=f"{int(v*100):02d}",
                         font=(_MONO, 28, "bold"), fill=col, anchor="center")
        self.create_text(cx, cy + 14, text="/ 100",
                         font=(_MONO, 8), fill=TEXT3, anchor="center")
        self.create_text(cx, cy + 28, text=_sl(v),
                         font=(_MONO, 9, "bold"), fill=col, anchor="center")


# ── DataCell ──────────────────────────────────────────────────────────────────
class DataCell(tk.Frame):
    def __init__(self, parent, label, accent=CYAN, **kw):
        super().__init__(parent, bg=SURF2, **kw)
        tk.Frame(self, bg=accent, height=2).pack(fill="x")
        body = tk.Frame(self, bg=SURF2)
        body.pack(fill="both", expand=True, padx=12, pady=10)
        tk.Label(body, text=label, bg=SURF2, fg=TEXT2,
                 font=(_MONO, 9, "bold"), anchor="w").pack(anchor="w")
        self._var = tk.StringVar(value="\u2014")
        self._val = tk.Label(body, textvariable=self._var,
                              bg=SURF2, fg=TEXT1,
                              font=(_MONO, 18, "bold"), anchor="w")
        self._val.pack(anchor="w", pady=(2, 0))

    def set(self, v, colour=TEXT1):
        self._var.set(v); self._val.config(fg=colour)


# ── ThinBar ───────────────────────────────────────────────────────────────────
class ThinBar(tk.Canvas):
    def __init__(self, parent, fill=CYAN, height=4, bg=SURF, **kw):
        super().__init__(parent, height=height, bg=bg,
                         highlightthickness=0, **kw)
        self._fill = fill; self._p = 0.0
        self.bind("<Configure>", self._draw)

    def set_progress(self, v):
        self._p = max(0.0, min(1.0, v)); self._draw()

    def _draw(self, _=None):
        self.delete("all")
        w = self.winfo_width() or 260; h = self.winfo_height() or 4
        self.create_rectangle(0, 0, w, h, fill=BORDER, outline="")
        fw = int(w * self._p)
        if fw > 1:
            self.create_rectangle(0, 0, fw, h, fill=self._fill, outline="")


# ── ScoreChart ────────────────────────────────────────────────────────────────
class ScoreChart(tk.Canvas):
    def __init__(self, parent, **kw):
        super().__init__(parent, bg=SURF2, highlightthickness=0, **kw)
        self._data = []
        self.bind("<Configure>", self._draw)

    def update_data(self, data):
        self._data = data; self._draw()

    def _draw(self, _=None):
        self.delete("all")
        w = self.winfo_width() or 500; h = self.winfo_height() or 160
        px, py = 46, 14
        self.create_rectangle(0, 0, w, h, fill=SURF2, outline="")
        for pct in [0, 0.4, 0.65, 1.0]:
            y   = h - py - int((h - 2*py) * pct)
            col = AMBER_DIM if pct==0.4 else CRIM_DIM if pct==0.65 else BORDER
            self.create_line(px, y, w-10, y, fill=col, dash=(3, 4))
            self.create_text(px-4, y, text=f"{int(pct*100):3d}",
                             font=(_MONO, 8), fill=TEXT3, anchor="e")
        y40 = h - py - int((h-2*py)*0.4)
        y65 = h - py - int((h-2*py)*0.65)
        self.create_text(w-14, y40-7, text="TIRING",   font=(_MONO,7,"bold"), fill=AMBER,   anchor="e")
        self.create_text(w-14, y65-7, text="FATIGUED", font=(_MONO,7,"bold"), fill=CRIMSON, anchor="e")
        if not self._data:
            self.create_text(w//2, h//2, text="NO DATA YET \u2014 START MONITORING",
                             font=(_MONO, 10), fill=TEXT3, anchor="center")
            return
        now = time.time(); t_min = now - 8*3600; t_range = now - t_min
        def tx(t): return px + int((t-t_min)/t_range*(w-px-10))
        def ty(s): return h - py - int(s*(h-2*py))
        pts = [(tx(row[0]), ty(row[1])) for row in self._data if row[0] >= t_min]
        if len(pts) >= 2:
            for i in range(len(pts)-1):
                self.create_line(pts[i][0], pts[i][1], pts[i+1][0], pts[i+1][1],
                                 fill=_sc(self._data[i][1]), width=2)
        for h_ago in [6, 4, 2, 0]:
            t_mark = now - h_ago*3600
            if t_mark < t_min: continue
            x = tx(t_mark)
            self.create_line(x, h-py, x, h-py+4, fill=BORDER2)
            self.create_text(x, h-py+9, text="NOW" if h_ago==0 else f"-{h_ago}h",
                             font=(_MONO,7), fill=TEXT3, anchor="center")


def _sep(parent, px=14, py=(4,4)):
    tk.Frame(parent, bg=BORDER, height=1).pack(fill="x", padx=px, pady=py)

def _lbl(parent, text, size=9, fg=TEXT2, weight="bold", bg=None):
    tk.Label(parent, text=text, bg=bg or parent["bg"], fg=fg,
             font=(_MONO, size, weight), anchor="w").pack(anchor="w", padx=16)

def _mkbtn(parent, text, cmd, primary=False, danger=False, small=False):
    if primary: bg, fg, hbg = CYAN,    "#000000", CYAN2
    elif danger:bg, fg, hbg = CRIMSON, TEXT1,     "#CC1A5E"
    else:       bg, fg, hbg = SURF3,   TEXT2,     BORDER2
    sz = 10 if small else 11
    b  = tk.Label(parent, text=text, bg=bg, fg=fg,
                  font=(_UI, sz, "bold"), pady=10, cursor="hand2", anchor="center")
    b.bind("<Button-1>", lambda e: cmd())
    b.bind("<Enter>",    lambda e: b.config(bg=hbg, fg="#000" if primary else TEXT1))
    b.bind("<Leave>",    lambda e: b.config(bg=bg,  fg=fg))
    return b


# ── CheckInCard ───────────────────────────────────────────────────────────────
class CheckInCard:
    OPTIONS = [
        (0, "SHARP",  "Fully focused, clear thinking",  GREEN,   GREEN_DIM),
        (1, "OKAY",   "Normal pace, mild tiredness",     AMBER,   AMBER_DIM),
        (2, "TIRED",  "Fatigued, foggy, slow",           CRIMSON, CRIM_DIM),
    ]
    REASONS = {
        "long_session":      "45+ min continuous typing",
        "anomaly_sustained": "Unusual pattern detected",
        "break_resume":      "Back from a break",
        "fallback_timer":    "Scheduled check-in",
    }

    def __init__(self, root, trigger, on_label, on_skip):
        self._on_label = on_label; self._on_skip = on_skip
        self._cd = 30; self._after_id = None
        self._w  = tk.Toplevel(root)
        self._w.overrideredirect(True)
        self._w.attributes("-topmost", True)
        self._w.configure(bg=SURF)
        self._build(trigger); self._place(); self._tick()

    def _build(self, trigger):
        w = self._w
        tk.Frame(w, bg=CYAN, height=2).pack(fill="x")
        hdr = tk.Frame(w, bg=SURF); hdr.pack(fill="x", padx=14, pady=(12,6))
        tk.Label(hdr, text="\u25C8  QUICK CHECK-IN", bg=SURF, fg=CYAN,
                 font=(_UI, 11, "bold")).pack(side="left")
        xb = tk.Label(hdr, text="\u2715", bg=SURF, fg=TEXT3, font=(_UI,12), cursor="hand2")
        xb.pack(side="right")
        xb.bind("<Button-1>", lambda e: self._skip())
        xb.bind("<Enter>",    lambda e: xb.config(fg=CRIMSON))
        xb.bind("<Leave>",    lambda e: xb.config(fg=TEXT3))
        tk.Label(w, text=self.REASONS.get(trigger,"Check-in"), bg=SURF, fg=TEXT2,
                 font=(_UI,9), anchor="w").pack(anchor="w", padx=14)
        _sep(w, 14, (8,8))
        tk.Label(w, text="HOW IS YOUR FOCUS RIGHT NOW?", bg=SURF, fg=TEXT1,
                 font=(_UI,11,"bold"), anchor="w").pack(anchor="w", padx=14, pady=(0,10))
        for lid, name, desc, col, dim in self.OPTIONS:
            row = tk.Frame(w, bg=SURF2, cursor="hand2")
            row.pack(fill="x", padx=10, pady=3)
            tk.Frame(row, bg=col, width=4).pack(side="left", fill="y")
            inner = tk.Frame(row, bg=SURF2)
            inner.pack(side="left", fill="both", expand=True, padx=12, pady=11)
            nl = tk.Label(inner, text=name, bg=SURF2, fg=col,
                           font=(_UI,13,"bold"), anchor="w"); nl.pack(anchor="w")
            dl = tk.Label(inner, text=desc, bg=SURF2, fg=TEXT2,
                           font=(_UI,9), anchor="w"); dl.pack(anchor="w")
            for wg in (row, inner, nl, dl):
                wg.bind("<Button-1>", lambda e, l=lid: self._pick(l))
                wg.bind("<Enter>", lambda e, r2=row, d2=dim, i=inner, n=nl, d=dl:
                    [x.config(bg=d2) for x in (r2, i, n, d)])
                wg.bind("<Leave>", lambda e, r2=row, i=inner, n=nl, d=dl:
                    [x.config(bg=SURF2) for x in (r2, i, n, d)])
        _sep(w, 14, (8,0))
        bot = tk.Frame(w, bg=SURF); bot.pack(fill="x", padx=14, pady=10)
        self._cd_var = tk.StringVar(value="Skip  (30s)")
        sk = tk.Label(bot, textvariable=self._cd_var, bg=SURF, fg=TEXT3,
                       font=(_UI,9), cursor="hand2"); sk.pack(side="left")
        sk.bind("<Button-1>", lambda e: self._skip())
        sk.bind("<Enter>",    lambda e: sk.config(fg=TEXT2))
        sk.bind("<Leave>",    lambda e: sk.config(fg=TEXT3))

    def _place(self):
        self._w.update_idletasks()
        sw = self._w.winfo_screenwidth(); sh = self._w.winfo_screenheight()
        rw = self._w.winfo_reqwidth() or 360; rh = self._w.winfo_reqheight() or 300
        self._w.geometry(f"+{sw-rw-14}+{sh-rh-64}")

    def _tick(self):
        self._cd -= 1; self._cd_var.set(f"Skip  ({self._cd}s)")
        if self._cd <= 0: self._skip(); return
        self._after_id = self._w.after(1000, self._tick)

    def _pick(self, lid):
        if self._after_id:
            try: self._w.after_cancel(self._after_id)
            except: pass
        try: self._w.destroy()
        except: pass
        self._on_label(lid)

    def _skip(self):
        if self._after_id:
            try: self._w.after_cancel(self._after_id)
            except: pass
        try: self._w.destroy()
        except: pass
        self._on_skip()


# ── BreakTimerWindow ─────────────────────────────────────────────────────
class BreakTimerWindow:
    """Small always-on-top moveable break timer with 4-7-8 breathing guide."""

    BREATH_CYCLE = [
        ("Inhale...",  4),
        ("Hold...",    7),
        ("Exhale...",  8),
    ]

    def __init__(self, root, break_min, on_break_end, on_early_end):
        self._on_break_end = on_break_end
        self._on_early_end = on_early_end
        self._remaining = break_min * 60  # seconds
        self._after_id = None
        self._breath_phase = 0   # 0=inhale, 1=hold, 2=exhale
        self._breath_count = 0
        self._closed = False

        self._w = tk.Toplevel(root)
        self._w.overrideredirect(True)
        self._w.attributes("-topmost", True)
        self._w.configure(bg=SURF)
        self._w.protocol("WM_DELETE_WINDOW", self._early_end)

        # Enable dragging
        self._drag_x = 0
        self._drag_y = 0

        self._build(break_min)
        self._place()
        self._tick()

    def _build(self, break_min):
        w = self._w

        # Title bar (draggable)
        tk.Frame(w, bg=GREEN, height=2).pack(fill="x")
        hdr = tk.Frame(w, bg=SURF)
        hdr.pack(fill="x", padx=14, pady=(10, 6))
        title = tk.Label(hdr, text=f"\u25C8  BREAK TIMER  \u2014  {break_min} min",
                         bg=SURF, fg=GREEN, font=(_UI, 11, "bold"))
        title.pack(side="left")

        # Make header draggable
        for wg in (hdr, title):
            wg.bind("<Button-1>", self._drag_start)
            wg.bind("<B1-Motion>", self._drag_move)

        _sep(w, 14, (0, 4))

        # Timer display
        self._timer_var = tk.StringVar(value=f"{break_min:02d}:00")
        tk.Label(w, textvariable=self._timer_var, bg=SURF, fg=TEXT1,
                 font=(_MONO, 36, "bold")).pack(pady=(4, 2))

        # Breathing guide
        self._breath_var = tk.StringVar(value="Inhale...  1")
        self._breath_lbl = tk.Label(w, textvariable=self._breath_var,
                                     bg=SURF, fg=CYAN,
                                     font=(_UI, 12), pady=4)
        self._breath_lbl.pack()

        _sep(w, 14, (8, 4))

        # Early end button
        btn_frame = tk.Frame(w, bg=SURF)
        btn_frame.pack(fill="x", padx=14, pady=(0, 10))
        eb = tk.Label(btn_frame, text="I'm back early", bg=SURF3, fg=TEXT2,
                      font=(_UI, 10, "bold"), pady=8, cursor="hand2",
                      anchor="center")
        eb.pack(fill="x")
        eb.bind("<Button-1>", lambda e: self._early_end())
        eb.bind("<Enter>", lambda e: eb.config(bg=BORDER2, fg=TEXT1))
        eb.bind("<Leave>", lambda e: eb.config(bg=SURF3, fg=TEXT2))

    def _place(self):
        self._w.update_idletasks()
        sw = self._w.winfo_screenwidth()
        rw = self._w.winfo_reqwidth() or 260
        rh = self._w.winfo_reqheight() or 220
        self._w.geometry(f"+{sw - rw - 14}+{14}")

    def _drag_start(self, e):
        self._drag_x = e.x
        self._drag_y = e.y

    def _drag_move(self, e):
        x = self._w.winfo_x() + (e.x - self._drag_x)
        y = self._w.winfo_y() + (e.y - self._drag_y)
        self._w.geometry(f"+{x}+{y}")

    def _tick(self):
        if self._closed:
            return
        self._remaining -= 1
        if self._remaining <= 0:
            self._timer_var.set("00:00")
            self._breath_var.set("Break complete!")
            self._breath_lbl.config(fg=GREEN)
            # Auto-close after 3s
            self._w.after(3000, self._finish)
            return

        m, s = divmod(self._remaining, 60)
        self._timer_var.set(f"{m:02d}:{s:02d}")

        # Update breathing cycle
        phase_name, phase_max = self.BREATH_CYCLE[self._breath_phase]
        self._breath_count += 1
        if self._breath_count > phase_max:
            self._breath_count = 1
            self._breath_phase = (self._breath_phase + 1) % 3
            phase_name, phase_max = self.BREATH_CYCLE[self._breath_phase]

        colours = [CYAN, AMBER, GREEN]
        self._breath_var.set(f"{phase_name}  {self._breath_count}")
        self._breath_lbl.config(fg=colours[self._breath_phase])

        self._after_id = self._w.after(1000, self._tick)

    def _finish(self):
        if self._closed:
            return
        self._closed = True
        if self._after_id:
            try: self._w.after_cancel(self._after_id)
            except: pass
        try: self._w.destroy()
        except: pass
        self._on_break_end()

    def _early_end(self):
        if self._closed:
            return
        self._closed = True
        if self._after_id:
            try: self._w.after_cancel(self._after_id)
            except: pass
        try: self._w.destroy()
        except: pass
        self._on_early_end()

    def close(self):
        """External close."""
        if not self._closed:
            self._early_end()


# ── Tier2Card — Break suggestion popup ───────────────────────────────────
class Tier2Card:
    """Non-blocking break suggestion card (bottom-right corner)."""

    def __init__(self, root, break_min, session_age_min,
                 on_start_break, on_snooze, on_override, on_ignore):
        self._on_start_break = on_start_break
        self._on_snooze = on_snooze
        self._on_override = on_override
        self._on_ignore = on_ignore
        self._break_min = break_min
        self._cd = TIER2_AUTO_DISMISS_S
        self._after_id = None
        self._closed = False

        self._w = tk.Toplevel(root)
        self._w.overrideredirect(True)
        self._w.attributes("-topmost", True)
        self._w.configure(bg=SURF)
        self._build(break_min, session_age_min)
        self._place()
        self._tick()

    def _build(self, break_min, session_age_min):
        w = self._w
        tk.Frame(w, bg=AMBER, height=2).pack(fill="x")

        hdr = tk.Frame(w, bg=SURF)
        hdr.pack(fill="x", padx=14, pady=(12, 6))
        tk.Label(hdr, text="\u25C8  TIME FOR A BREAK", bg=SURF, fg=AMBER,
                 font=(_UI, 11, "bold")).pack(side="left")
        xb = tk.Label(hdr, text="\u2715", bg=SURF, fg=TEXT3,
                      font=(_UI, 12), cursor="hand2")
        xb.pack(side="right")
        xb.bind("<Button-1>", lambda e: self._do_dismiss())
        xb.bind("<Enter>", lambda e: xb.config(fg=CRIMSON))
        xb.bind("<Leave>", lambda e: xb.config(fg=TEXT3))

        # Message
        mins_txt = int(session_age_min)
        msg = (f"You've been working for {mins_txt} minutes. Your typing "
               f"patterns show mental fatigue building. A {break_min}-minute "
               f"break now will restore focus better than pushing through.")
        msg_lbl = tk.Label(w, text=msg, bg=SURF, fg=TEXT2,
                           font=(_UI, 9), wraplength=320, justify="left",
                           anchor="w")
        msg_lbl.pack(padx=14, pady=(2, 10))

        _sep(w, 14, (0, 8))

        # Buttons
        btn_frame = tk.Frame(w, bg=SURF)
        btn_frame.pack(fill="x", padx=14, pady=(0, 4))

        start_btn = tk.Label(btn_frame, text=f"Start {break_min}-min Break",
                             bg=GREEN, fg="#000000",
                             font=(_UI, 10, "bold"), pady=9, cursor="hand2",
                             anchor="center")
        start_btn.pack(fill="x", pady=2)
        start_btn.bind("<Button-1>", lambda e: self._do_start())
        start_btn.bind("<Enter>", lambda e: start_btn.config(bg="#00CC6A"))
        start_btn.bind("<Leave>", lambda e: start_btn.config(bg=GREEN))

        snooze_btn = tk.Label(btn_frame, text="Snooze 15 min",
                              bg=SURF3, fg=TEXT2,
                              font=(_UI, 10, "bold"), pady=8, cursor="hand2",
                              anchor="center")
        snooze_btn.pack(fill="x", pady=2)
        snooze_btn.bind("<Button-1>", lambda e: self._do_snooze())
        snooze_btn.bind("<Enter>", lambda e: snooze_btn.config(bg=BORDER2, fg=TEXT1))
        snooze_btn.bind("<Leave>", lambda e: snooze_btn.config(bg=SURF3, fg=TEXT2))

        override_btn = tk.Label(btn_frame, text="I'll keep working",
                                bg=SURF, fg=TEXT3,
                                font=(_UI, 9), pady=6, cursor="hand2",
                                anchor="center")
        override_btn.pack(fill="x", pady=2)
        override_btn.bind("<Button-1>", lambda e: self._do_override())
        override_btn.bind("<Enter>", lambda e: override_btn.config(fg=TEXT2))
        override_btn.bind("<Leave>", lambda e: override_btn.config(fg=TEXT3))

        # Countdown
        self._cd_var = tk.StringVar(value=f"Auto-dismiss in {self._cd}s")
        tk.Label(w, textvariable=self._cd_var, bg=SURF, fg=TEXT3,
                 font=(_MONO, 8)).pack(pady=(4, 8))

    def _place(self):
        self._w.update_idletasks()
        sw = self._w.winfo_screenwidth()
        sh = self._w.winfo_screenheight()
        rw = self._w.winfo_reqwidth() or 360
        rh = self._w.winfo_reqheight() or 340
        self._w.geometry(f"+{sw - rw - 14}+{sh - rh - 64}")

    def _tick(self):
        if self._closed:
            return
        self._cd -= 1
        self._cd_var.set(f"Auto-dismiss in {self._cd}s")
        if self._cd <= 0:
            self._close()
            self._on_ignore()
            return
        self._after_id = self._w.after(1000, self._tick)

    def _do_start(self):
        self._close()
        self._on_start_break(self._break_min)

    def _do_snooze(self):
        self._close()
        self._on_snooze()

    def _do_override(self):
        self._close()
        self._on_override()

    def _do_dismiss(self):
        self._close()
        self._on_ignore()

    def _close(self):
        if self._closed:
            return
        self._closed = True
        if self._after_id:
            try: self._w.after_cancel(self._after_id)
            except: pass
        try: self._w.destroy()
        except: pass

    def close(self):
        self._close()


# ── Tier3Card — Critical fatigue alert ───────────────────────────────────

class Tier3Card:
    """Prominent center-screen always-on-top critical alert. Does NOT auto-dismiss."""

    def __init__(self, root, session_age_min,
                 on_start_break, on_snooze, on_override):
        self._on_start_break = on_start_break
        self._on_snooze = on_snooze
        self._on_override = on_override
        self._closed = False

        self._w = tk.Toplevel(root)
        self._w.overrideredirect(True)
        self._w.attributes("-topmost", True)
        self._w.configure(bg=SURF)
        self._build(session_age_min)
        self._place()

    def _build(self, session_age_min):
        w = self._w

        # Thick red accent bar
        tk.Frame(w, bg=CRIMSON, height=4).pack(fill="x")

        hdr = tk.Frame(w, bg=SURF)
        hdr.pack(fill="x", padx=18, pady=(14, 8))
        tk.Label(hdr, text="\u26A0  HIGH FATIGUE DETECTED", bg=SURF, fg=CRIMSON,
                 font=(_UI, 14, "bold")).pack(side="left")

        mins_txt = int(session_age_min)
        msg = (f"Your cognitive load has been critically high for "
               f"{mins_txt} minutes of work. Continuing in this state "
               f"increases errors and reduces output quality. "
               f"A 20-minute break is strongly recommended.")
        msg_lbl = tk.Label(w, text=msg, bg=SURF, fg=TEXT1,
                           font=(_UI, 10), wraplength=380, justify="left",
                           anchor="w")
        msg_lbl.pack(padx=18, pady=(0, 12))

        _sep(w, 18, (0, 8))

        # Buttons
        btn_frame = tk.Frame(w, bg=SURF)
        btn_frame.pack(fill="x", padx=18, pady=(0, 6))

        start_btn = tk.Label(btn_frame, text="Take a 20-min break",
                             bg=GREEN, fg="#000000",
                             font=(_UI, 11, "bold"), pady=10, cursor="hand2",
                             anchor="center")
        start_btn.pack(fill="x", pady=3)
        start_btn.bind("<Button-1>", lambda e: self._do_start())
        start_btn.bind("<Enter>", lambda e: start_btn.config(bg="#00CC6A"))
        start_btn.bind("<Leave>", lambda e: start_btn.config(bg=GREEN))

        snooze_btn = tk.Label(btn_frame, text="Snooze 20 min",
                              bg=SURF3, fg=TEXT2,
                              font=(_UI, 10, "bold"), pady=9, cursor="hand2",
                              anchor="center")
        snooze_btn.pack(fill="x", pady=3)
        snooze_btn.bind("<Button-1>", lambda e: self._do_snooze())
        snooze_btn.bind("<Enter>", lambda e: snooze_btn.config(bg=BORDER2, fg=TEXT1))
        snooze_btn.bind("<Leave>", lambda e: snooze_btn.config(bg=SURF3, fg=TEXT2))

        override_btn = tk.Label(btn_frame, text="I know, keep working",
                                bg=SURF, fg=TEXT3,
                                font=(_UI, 10), pady=7, cursor="hand2",
                                anchor="center")
        override_btn.pack(fill="x", pady=3)
        override_btn.bind("<Button-1>", lambda e: self._do_override())
        override_btn.bind("<Enter>", lambda e: override_btn.config(fg=CRIMSON))
        override_btn.bind("<Leave>", lambda e: override_btn.config(fg=TEXT3))

        # Red bottom accent
        tk.Frame(w, bg=CRIMSON, height=2).pack(fill="x", side="bottom")

    def _place(self):
        self._w.update_idletasks()
        sw = self._w.winfo_screenwidth()
        sh = self._w.winfo_screenheight()
        rw = self._w.winfo_reqwidth() or 420
        rh = self._w.winfo_reqheight() or 300
        x = (sw - rw) // 2
        y = (sh - rh) // 2
        self._w.geometry(f"+{x}+{y}")

    def _do_start(self):
        self._close()
        self._on_start_break(20)

    def _do_snooze(self):
        self._close()
        self._on_snooze()

    def _do_override(self):
        self._close()
        self._on_override()

    def _close(self):
        if self._closed:
            return
        self._closed = True
        try: self._w.destroy()
        except: pass

    def close(self):
        self._close()


# ── FlyoutCard ────────────────────────────────────────────────────────────────
class FlyoutCard:
    def __init__(self, root, on_open_main):
        self._root = root; self._open_main = on_open_main
        self._win  = tk.Toplevel(root)
        self._win.withdraw()
        self._win.overrideredirect(True)
        self._win.attributes("-topmost", True)
        self._win.configure(bg=SURF)
        self._visible = False
        self._cells   = {}
        self._score_lbl = self._status_lbl = self._ring = None
        self._ai_lbl = self._lbl_lbl = None
        self._build()

    def _build(self):
        w = self._win
        tk.Frame(w, bg=CYAN, height=2).pack(fill="x")
        hdr = tk.Frame(w, bg=SURF); hdr.pack(fill="x", padx=14, pady=(12,8))
        tk.Label(hdr, text="\u25C8  BIOTYPE", bg=SURF, fg=CYAN,
                 font=(_UI,12,"bold")).pack(side="left")
        for sym, cmd, hc in [("\u229E", self._do_open, CYAN), ("\u2715", self.hide, CRIMSON)]:
            b = tk.Label(hdr, text=sym, bg=SURF, fg=TEXT3, font=(_UI,12),
                         cursor="hand2", padx=5); b.pack(side="right")
            b.bind("<Button-1>", lambda e, c=cmd: c())
            b.bind("<Enter>",    lambda e, b2=b, c=hc: b2.config(fg=c))
            b.bind("<Leave>",    lambda e, b2=b: b2.config(fg=TEXT3))
        _sep(w, 14, (0,0))
        sr = tk.Frame(w, bg=SURF); sr.pack(fill="x", padx=14, pady=12)
        left = tk.Frame(sr, bg=SURF); left.pack(side="left", expand=True, fill="both")
        tk.Label(left, text="FATIGUE SCORE", bg=SURF, fg=TEXT2,
                 font=(_MONO,9,"bold")).pack(anchor="w")
        self._score_lbl = tk.Label(left, text="00", bg=SURF, fg=GREEN,
                                    font=(_MONO,48,"bold")); self._score_lbl.pack(anchor="w")
        self._status_lbl = tk.Label(left, text="FOCUSED", bg=GREEN_DIM, fg=GREEN,
                                     font=(_UI,10,"bold"), padx=8, pady=4)
        self._status_lbl.pack(anchor="w", pady=(4,0))
        self._ring = ArcGauge(sr, size=100); self._ring.pack(side="right")
        _sep(w, 14, (0,0))
        grid = tk.Frame(w, bg=SURF); grid.pack(fill="x", padx=10, pady=8)
        grid.columnconfigure(0, weight=1); grid.columnconfigure(1, weight=1)
        for key, lbl, r, c, acc in [
            ("fly_dwell","AVG DWELL",0,0,CYAN),("fly_kpm","KEYS/MIN",0,1,CYAN),
            ("fly_err","ERRORS",1,0,CRIMSON),("fly_pause","PAUSES",1,1,AMBER),
        ]:
            cell = DataCell(grid, lbl, accent=acc)
            cell.grid(row=r, column=c, padx=4, pady=3, sticky="ew")
            self._cells[key] = cell
        _sep(w, 14, (0,0))
        self._ai_lbl  = tk.Label(w, text="AI  \u25E6  ISOLATION FOREST",
                                   bg=SURF, fg=TEXT2, font=(_MONO,9,"bold"))
        self._ai_lbl.pack(anchor="w", padx=14, pady=(8,2))
        self._lbl_lbl = tk.Label(w, text="0 labels  \u00B7  RF needs 15",
                                  bg=SURF, fg=TEXT3, font=(_MONO,9))
        self._lbl_lbl.pack(anchor="w", padx=14)
        _sep(w, 14, (8,0))
        ob = tk.Label(w, text="OPEN FULL DASHBOARD  \u2192", bg=SURF, fg=TEXT2,
                       font=(_UI,10), pady=11, cursor="hand2"); ob.pack()
        ob.bind("<Button-1>", lambda e: self._do_open())
        ob.bind("<Enter>",    lambda e: ob.config(fg=CYAN))
        ob.bind("<Leave>",    lambda e: ob.config(fg=TEXT2))

    def _do_open(self): self.hide(); self._open_main()

    def update_score(self, s):
        c = _sc(s); d = _sd(s)
        if self._score_lbl:
            self._score_lbl.config(text=f"{int(s*100):02d}", fg=c)
            self._status_lbl.config(text=_sl(s), fg=c, bg=d)
            self._ring.animate_to(s)

    def update_cell(self, key, val, colour=TEXT1):
        if key in self._cells: self._cells[key].set(val, colour)

    def update_ai(self, rf_active, n):
        from app.ai.label_collector import RF_MIN_LABELS
        if self._ai_lbl:
            self._ai_lbl.config(
                text="AI  \u25C8  HYBRID  IF + RF" if rf_active else "AI  \u25E6  ISOLATION FOREST",
                fg=CYAN if rf_active else TEXT2)
        if self._lbl_lbl:
            if rf_active:        self._lbl_lbl.config(text=f"{n} labels  \u00B7  RF active", fg=GREEN)
            elif n>=RF_MIN_LABELS: self._lbl_lbl.config(text=f"{n} labels  \u00B7  RF ready", fg=AMBER)
            else:                self._lbl_lbl.config(text=f"{n} labels  \u00B7  need {RF_MIN_LABELS-n} more", fg=TEXT3)

    def toggle(self):
        if self._visible: self.hide()
        else:             self.show()

    def show(self):
        sw = self._win.winfo_screenwidth(); sh = self._win.winfo_screenheight()
        self._win.update_idletasks()
        h = self._win.winfo_reqheight() or FLY_H
        self._win.geometry(f"{FLY_W}x{h}+{sw-FLY_W-14}+{sh-h-58}")
        self._win.deiconify(); self._win.lift(); self._visible = True

    def hide(self): self._win.withdraw(); self._visible = False


# ── BioTypeGUI — main window ──────────────────────────────────────────────────
class BioTypeGUI:
    def __init__(self, auth_manager, on_login_success, on_start_calibration, on_start_monitoring, on_reset, on_quit):
        self._auth_manager = auth_manager
        self._cb_login_success = on_login_success
        self._cb_calib   = on_start_calibration
        self._cb_monitor = on_start_monitoring
        self._cb_reset   = on_reset
        self._cb_quit    = on_quit
        self._monitor_ok = False
        self._blink      = False
        self._checkin    = None
        self._tier2_card = None
        self._tier3_card = None
        self._break_timer = None
        self._is_calibrating_func = None  # Will be set by app

        self._get_history  = None
        self._get_stats    = None
        self._get_settings = None
        self._save_setting = None
        self._export_csv         = None
        self._export_labels_csv  = None

        self._root = tk.Tk()
        self._root.title("BioType — Cognitive Fatigue Monitor")
        self._root.configure(bg=BG)
        self._root.geometry(f"{MAIN_W}x{MAIN_H}")
        self._root.minsize(820, 580)
        self._root.resizable(True, True)
        self._root.protocol("WM_DELETE_WINDOW", self._on_window_close)

        # Generate and set app icon
        self._generate_app_icon()

        # Add keyboard shortcuts
        self._root.bind("<Control-Shift-B>", lambda e: self.toggle())
        self._root.bind("<Control-e>",       lambda e: self._do_export_scores())
        self._root.bind("<Control-Key-1>",   lambda e: self._switch_tab("metrics"))
        self._root.bind("<Control-Key-2>",   lambda e: self._switch_tab("history"))
        self._root.bind("<Control-Key-3>",   lambda e: self._switch_tab("settings"))

        # Style ttk scrollbar to match theme
        style = ttk.Style()
        style.theme_use("clam")
        style.configure("Dark.Vertical.TScrollbar",
                        background=SURF3, troughcolor=SURF2,
                        bordercolor=BORDER, arrowcolor=TEXT3,
                        relief="flat")

        self._status_var = tk.StringVar(value="IDLE")
        self._calib_var  = tk.StringVar(value="0 / 500")
        self._cells      = {}

        # Check if auth needed
        if self._auth_manager and self._auth_manager.is_configured and not self._auth_manager.is_authenticated:
            self._build_auth_screen()
        else:
            self._build()
            self._flyout = FlyoutCard(self._root, on_open_main=self.show)
            if self._cb_login_success:
                self._root.after(100, self._cb_login_success)

    def _build_auth_screen(self):
        # Set geometry to 400x520 and make it non-resizable
        self._root.geometry("400x520")
        self._root.resizable(False, False)
        # Center the window
        sw = self._root.winfo_screenwidth()
        sh = self._root.winfo_screenheight()
        self._root.geometry(f"400x520+{(sw-400)//2}+{(sh-520)//2}")
        
        # Build the auth UI inside a frame
        self._auth_frame = tk.Frame(self._root, bg=BG)
        self._auth_frame.pack(fill="both", expand=True)
        
        # Title
        tk.Label(self._auth_frame, text="BIOTYPE", bg=BG, fg=CYAN,
                 font=(_UI, 24, "bold")).pack(pady=(40, 5))
        tk.Label(self._auth_frame, text="Cognitive Fatigue Monitor", bg=BG, fg=TEXT2,
                 font=(_UI, 10, "italic")).pack(pady=(0, 20))
                 
        # Inner frame for form
        form = tk.Frame(self._auth_frame, bg=SURF, bd=1, relief="flat", highlightthickness=1,
                        highlightbackground=BORDER, highlightcolor=BORDER)
        form.pack(pady=10, padx=30, fill="both", expand=True)
        
        # Mode selector
        self._auth_mode = "login"
        self._mode_frame = tk.Frame(form, bg=SURF)
        self._mode_frame.pack(pady=20)
        
        self._lbl_login_tab = tk.Label(self._mode_frame, text="LOGIN", bg=SURF, fg=CYAN,
                                       font=(_UI, 12, "bold"), cursor="hand2")
        self._lbl_login_tab.pack(side="left", padx=20)
        self._lbl_login_tab.bind("<Button-1>", lambda e: self._set_auth_mode("login"))
        
        self._lbl_signup_tab = tk.Label(self._mode_frame, text="SIGN UP", bg=SURF, fg=TEXT2,
                                        font=(_UI, 12, "bold"), cursor="hand2")
        self._lbl_signup_tab.pack(side="left", padx=20)
        self._lbl_signup_tab.bind("<Button-1>", lambda e: self._set_auth_mode("signup"))
        
        # Email field
        tk.Label(form, text="EMAIL ADDRESS", bg=SURF, fg=TEXT3,
                 font=(_MONO, 8, "bold")).pack(anchor="w", padx=25, pady=(10, 2))
        self._entry_email = tk.Entry(form, bg=SURF2, fg=TEXT1, insertbackground=TEXT1,
                                     font=(_UI, 11), bd=0, highlightthickness=1,
                                     highlightbackground=BORDER, highlightcolor=CYAN)
        self._entry_email.pack(fill="x", padx=25, ipady=6)
        
        # Password field
        tk.Label(form, text="PASSWORD", bg=SURF, fg=TEXT3,
                 font=(_MONO, 8, "bold")).pack(anchor="w", padx=25, pady=(15, 2))
        self._entry_password = tk.Entry(form, show="*", bg=SURF2, fg=TEXT1, insertbackground=TEXT1,
                                        font=(_UI, 11), bd=0, highlightthickness=1,
                                        highlightbackground=BORDER, highlightcolor=CYAN)
        self._entry_password.pack(fill="x", padx=25, ipady=6)
        
        # Submit Button
        self._btn_submit = _mkbtn(form, "  SIGN IN  ", self._submit_auth, primary=True)
        self._btn_submit.pack(fill="x", padx=25, pady=25)
        
        # Continue offline link
        self._lbl_offline = tk.Label(form, text="Continue Offline", bg=SURF, fg=TEXT2,
                                     font=(_UI, 9, "underline"), cursor="hand2")
        self._lbl_offline.pack(pady=(0, 10))
        self._lbl_offline.bind("<Button-1>", lambda e: self._complete_auth_transition())
        
        # Error/Status Label
        self._lbl_auth_error = tk.Label(form, text="", bg=SURF, fg=CRIMSON, font=(_UI, 9), wraplength=300)
        self._lbl_auth_error.pack(pady=5)

    def _set_auth_mode(self, mode):
        self._auth_mode = mode
        if mode == "login":
            self._lbl_login_tab.config(fg=CYAN)
            self._lbl_signup_tab.config(fg=TEXT2)
            self._btn_submit.config(text="  SIGN IN  ")
        else:
            self._lbl_login_tab.config(fg=TEXT2)
            self._lbl_signup_tab.config(fg=CYAN)
            self._btn_submit.config(text="  CREATE ACCOUNT  ")
        self._lbl_auth_error.config(text="")

    def _submit_auth(self):
        email = self._entry_email.get().strip()
        password = self._entry_password.get()
        
        if not email or not password:
            self._lbl_auth_error.config(text="Please fill in all fields", fg=CRIMSON)
            return
            
        self._btn_submit.config(state="disabled", text="PROCESSING...")
        self._root.update()
        
        try:
            if self._auth_mode == "login":
                res = self._auth_manager.log_in(email, password)
            else:
                res = self._auth_manager.sign_up(email, password)
        except Exception as e:
            res = {"error": str(e)}
            
        if res.get("error"):
            error_msg = res["error"]
            if "Invalid login credentials" in str(error_msg):
                self._lbl_auth_error.config(text="Invalid credentials", fg=CRIMSON)
            else:
                self._lbl_auth_error.config(text=str(error_msg), fg=CRIMSON)
            self._btn_submit.config(state="normal", text="  SIGN IN  " if self._auth_mode == "login" else "  CREATE ACCOUNT  ")
        else:
            self._lbl_auth_error.config(text="Success!", fg=GREEN)
            self._root.after(800, self._complete_auth_transition)

    def _complete_auth_transition(self):
        if hasattr(self, "_auth_frame"):
            self._auth_frame.destroy()
            
        # Reset window properties to dashboard size
        self._root.resizable(True, True)
        self._root.geometry(f"{MAIN_W}x{MAIN_H}")
        # Center the window
        sw = self._root.winfo_screenwidth()
        sh = self._root.winfo_screenheight()
        self._root.geometry(f"{MAIN_W}x{MAIN_H}+{(sw-MAIN_W)//2}+{(sh-MAIN_H)//2}")
        
        self._build()
        self._flyout = FlyoutCard(self._root, on_open_main=self.show)
        
        if self._cb_login_success:
            self._cb_login_success()

    # ── Build ─────────────────────────────────────────────────────────────────

    def _build(self):
        body = tk.Frame(self._root, bg=BG)
        body.pack(fill="both", expand=True)

        self._build_left(body)
        tk.Frame(body, bg=BORDER, width=1).pack(side="left", fill="y")
        self._build_right(body)

        self._build_statusbar()

    # ── Left panel — top info + bottom-pinned buttons ─────────────────────────
    def _build_left(self, parent):
        outer = tk.Frame(parent, bg=SURF, width=LEFT_W)
        outer.pack(side="left", fill="y")
        outer.pack_propagate(False)

        # ── TOP scrollable info section (ring + status + cards) ──────────────
        top = tk.Frame(outer, bg=SURF)
        top.pack(side="top", fill="both", expand=True)

        # ── BOTTOM pinned buttons — always visible ────────────────────────────
        bot = tk.Frame(outer, bg=SURF)
        bot.pack(side="bottom", fill="x")

        self._build_left_info(top)
        self._build_left_buttons(bot)

    def _build_left_info(self, p):
        """Compact info area \u2014 ring + status + info rows."""

        # Score header row
        hdr = tk.Frame(p, bg=SURF)
        hdr.pack(fill="x", padx=14, pady=(14, 4))
        tk.Label(hdr, text="FATIGUE SCORE", bg=SURF, fg=TEXT3,
                 font=(_MONO, 8, "bold")).pack(side="left")
        self._live_dot = tk.Canvas(hdr, width=10, height=10, bg=SURF,
                                    highlightthickness=0)
        self._live_dot.pack(side="right")
        self._live_dot.create_oval(2, 2, 8, 8, fill=TEXT3, outline="")

        # Ring
        ring_frame = tk.Frame(p, bg=SURF)
        ring_frame.pack()
        self._ring = ArcGauge(ring_frame, size=130)
        self._ring.pack()

        # Status badge
        self._status_badge = tk.Label(
            p, textvariable=self._status_var,
            bg=GREEN_DIM, fg=GREEN,
            font=(_UI, 11, "bold"), padx=14, pady=5)
        self._status_badge.pack(pady=(4, 10))

        tk.Frame(p, bg=BORDER, height=1).pack(fill="x", padx=12, pady=(0, 8))

        # ── Compact info rows ────────────────────────────────────────────────
        def info_row(parent, heading, default_val, accent):
            row = tk.Frame(parent, bg=SURF2)
            row.pack(fill="x", padx=12, pady=2)
            tk.Frame(row, bg=accent, width=3).pack(side="left", fill="y")
            inner = tk.Frame(row, bg=SURF2)
            inner.pack(fill="x", expand=True, padx=10, pady=7)
            tk.Label(inner, text=heading, bg=SURF2, fg=TEXT3,
                     font=(_MONO, 8, "bold")).pack(side="left")
            lbl = tk.Label(inner, text=default_val, bg=SURF2, fg=TEXT1,
                           font=(_MONO, 9, "bold"))
            lbl.pack(side="right")
            return lbl

        # Context row
        ctx_row = tk.Frame(p, bg=SURF2)
        ctx_row.pack(fill="x", padx=12, pady=2)
        tk.Frame(ctx_row, bg=AMBER, width=3).pack(side="left", fill="y")
        ctx_inner = tk.Frame(ctx_row, bg=SURF2)
        ctx_inner.pack(fill="x", expand=True, padx=10, pady=7)
        tk.Label(ctx_inner, text="CONTEXT", bg=SURF2, fg=TEXT3,
                 font=(_MONO, 8, "bold")).pack(side="left")
        self._ctx_lbl = tk.Label(ctx_inner, text="DETECTING\u2026", bg=SURF2,
                                  fg=TEXT2, font=(_MONO, 9, "bold"))
        self._ctx_lbl.pack(side="right")

        # Time of day row
        tod_row = tk.Frame(p, bg=SURF2)
        tod_row.pack(fill="x", padx=12, pady=2)
        tk.Frame(tod_row, bg=CYAN_DIM, width=3).pack(side="left", fill="y")
        tod_inner = tk.Frame(tod_row, bg=SURF2)
        tod_inner.pack(fill="x", expand=True, padx=10, pady=7)
        tk.Label(tod_inner, text="TIME OF DAY", bg=SURF2, fg=TEXT3,
                 font=(_MONO, 8, "bold")).pack(side="left")
        self._tod_lbl = tk.Label(tod_inner, text=_tod(), bg=SURF2,
                                  fg=TEXT2, font=(_MONO, 9, "bold"))
        self._tod_lbl.pack(side="right")

        tk.Frame(p, bg=BORDER, height=1).pack(fill="x", padx=12, pady=(6, 6))

        # ── AI engine row ─────────────────────────────────────────────────────
        ai_outer = tk.Frame(p, bg=SURF2)
        ai_outer.pack(fill="x", padx=12, pady=2)
        tk.Frame(ai_outer, bg=CYAN, width=3).pack(side="left", fill="y")
        ai_inner2 = tk.Frame(ai_outer, bg=SURF2)
        ai_inner2.pack(fill="both", expand=True, padx=10, pady=8)
        ai_top = tk.Frame(ai_inner2, bg=SURF2); ai_top.pack(fill="x")
        tk.Label(ai_top, text="AI ENGINE", bg=SURF2, fg=TEXT3,
                 font=(_MONO, 8, "bold")).pack(side="left")
        self._ai_mode_lbl = tk.Label(ai_top, text="ISOLATION FOREST",
                                      bg=SURF2, fg=TEXT1, font=(_MONO, 9, "bold"))
        self._ai_mode_lbl.pack(side="right")
        self._labels_bar = ThinBar(ai_inner2, fill=GREEN, height=3, bg=SURF2)
        self._labels_bar.pack(fill="x", pady=(5, 2))
        self._ai_sub = tk.Label(ai_inner2, text="0 labels  \u00B7  RF needs 15",
                                 bg=SURF2, fg=TEXT3, font=(_MONO, 8))
        self._ai_sub.pack(anchor="w")

        # ── Calibration row ───────────────────────────────────────────────────
        cal_outer = tk.Frame(p, bg=SURF2)
        cal_outer.pack(fill="x", padx=12, pady=(2, 8))
        tk.Frame(cal_outer, bg=GREEN, width=3).pack(side="left", fill="y")
        cal_inner2 = tk.Frame(cal_outer, bg=SURF2)
        cal_inner2.pack(fill="both", expand=True, padx=10, pady=8)
        cal_top = tk.Frame(cal_inner2, bg=SURF2); cal_top.pack(fill="x")
        tk.Label(cal_top, text="CALIBRATION", bg=SURF2, fg=TEXT3,
                 font=(_MONO, 8, "bold")).pack(side="left")
        tk.Label(cal_top, textvariable=self._calib_var, bg=SURF2, fg=TEXT1,
                 font=(_MONO, 9, "bold")).pack(side="right")
        self._calib_bar = ThinBar(cal_outer, fill=CYAN, height=3, bg=SURF2)
        self._calib_bar.pack(fill="x", padx=0, pady=(0, 0))

    def _build_left_buttons(self, p):
        """Buttons always pinned to bottom."""
        tk.Frame(p, bg=BORDER, height=1).pack(fill="x")

        btn_area = tk.Frame(p, bg=SURF)
        btn_area.pack(fill="x", padx=12, pady=10)

        self._calib_btn = _mkbtn(btn_area, "\u25B6  START CALIBRATION",
                                  self._cb_calib, primary=True)
        self._calib_btn.pack(fill="x", pady=(0, 5))

        self._monitor_btn = _mkbtn(btn_area, "\u25C9  START MONITORING",
                                    self._safe_monitor)
        self._monitor_btn.pack(fill="x", pady=(0, 5))

        self._reset_btn = _mkbtn(btn_area, "\u21BA  RESET MODEL",
                                  self._cb_reset, small=True)
        self._reset_btn.pack(fill="x")

        tk.Frame(p, bg=BORDER, height=1).pack(fill="x", padx=12, pady=(8, 0))
        ql = tk.Label(p, text="\u23FB  QUIT", bg=SURF, fg=TEXT3,
                       font=(_UI, 9), cursor="hand2", pady=6)
        ql.pack(fill="x", padx=16)
        ql.bind("<Button-1>", lambda e: self._cb_quit())
        ql.bind("<Enter>",    lambda e: ql.config(fg=CRIMSON))
        ql.bind("<Leave>",    lambda e: ql.config(fg=TEXT3))

    # ── Right panel ───────────────────────────────────────────────────────────

    def _build_right(self, parent):
        right = tk.Frame(parent, bg=BG); right.pack(side="left", fill="both", expand=True)

        # Tab bar
        tab_bar = tk.Frame(right, bg=SURF, height=42)
        tab_bar.pack(fill="x"); tab_bar.pack_propagate(False)

        # Thin accent under tab bar
        tk.Frame(right, bg=BORDER, height=1).pack(fill="x")

        self._tabs = {}; self._tab_frames = {}

        for t_id, t_name in [("metrics","METRICS"), ("history","HISTORY"), ("settings","SETTINGS"), ("profile", "PROFILE")]:
            btn = tk.Label(tab_bar, text=t_name, bg=SURF, fg=TEXT2,
                           font=(_UI,10,"bold"), padx=22, cursor="hand2")
            btn.pack(side="left", fill="y")
            btn.bind("<Button-1>", lambda e, tid=t_id: self._switch_tab(tid))
            self._tabs[t_id] = btn

        content = tk.Frame(right, bg=BG); content.pack(fill="both", expand=True)
        self._tab_frames["metrics"]  = self._build_metrics_tab(content)
        self._tab_frames["history"]  = self._build_history_tab(content)
        self._tab_frames["settings"] = self._build_settings_tab(content)
        self._tab_frames["profile"]  = self._build_profile_tab(content)
        self._switch_tab("metrics")

    def _switch_tab(self, tid):
        for f in self._tab_frames.values(): f.pack_forget()
        self._tab_frames[tid].pack(fill="both", expand=True)
        for k, b in self._tabs.items():
            if k == tid: b.config(fg=CYAN, bg=BG)
            else:        b.config(fg=TEXT2, bg=SURF)
        if tid == "history":  self._root.after(80, self._refresh_history)
        if tid == "settings": self._root.after(80, self._refresh_settings)
        if tid == "profile":  self._root.after(80, self._refresh_profile)

    def _build_metrics_tab(self, parent):
        f = tk.Frame(parent, bg=BG)

        mh = tk.Frame(f, bg=BG); mh.pack(fill="x", padx=18, pady=(14,8))
        tk.Label(mh, text="LIVE METRICS", bg=BG, fg=TEXT2,
                 font=(_MONO,9,"bold")).pack(side="left")
        self._mode_lbl = tk.Label(mh, text="\u00B7  IDLE", bg=BG, fg=TEXT3,
                                   font=(_MONO,9)); self._mode_lbl.pack(side="left", padx=8)

        grid = tk.Frame(f, bg=BG); grid.pack(fill="x", padx=14)
        for c in range(3): grid.columnconfigure(c, weight=1)

        for key, lbl, row, col, acc in [
            ("mean_dwell",  "AVG DWELL",  0,0,CYAN),
            ("mean_flight", "AVG FLIGHT", 0,1,CYAN),
            ("kpm",         "KEYS/MIN",   0,2,CYAN),
            ("cv_dwell",    "RHYTHM CV",  1,0,AMBER),
            ("error_rate",  "ERROR RATE", 1,1,CRIMSON),
            ("pause_rate",  "PAUSE RATE", 1,2,AMBER),
        ]:
            cell = DataCell(grid, lbl, accent=acc)
            cell.grid(row=row, column=col, padx=4, pady=4, sticky="ew")
            self._cells[key] = cell

        strip = tk.Frame(f, bg=BG); strip.pack(fill="x", padx=14, pady=(0,4))
        for i, (key, lbl, acc) in enumerate([
            ("modifier_rate","MODIFIER",   CYAN),
            ("cursor_vel",   "CURSOR SPD", CYAN),
            ("alert_timer",  "ALERT IN",   CRIMSON),
            ("click_interval","CLICK INT", CYAN),
        ]):
            cell = DataCell(strip, lbl, accent=acc)
            cell.pack(side="left", expand=True, fill="x", padx=(0 if i==0 else 4, 0))
            self._cells[key] = cell

        tk.Frame(f, bg=BORDER, height=1).pack(fill="x", padx=14, pady=(2,0))

        lh = tk.Frame(f, bg=BG); lh.pack(fill="x", padx=18, pady=(8,4))
        tk.Label(lh, text="ACTIVITY LOG", bg=BG, fg=TEXT2,
                 font=(_MONO,9,"bold")).pack(side="left")

        log_outer = tk.Frame(f, bg=SURF2)
        log_outer.pack(fill="both", expand=True, padx=14, pady=(0,10))
        tk.Frame(log_outer, bg=CYAN, height=1).pack(fill="x")
        self._log = tk.Text(log_outer, bg=SURF2, fg=TEXT1,
                             font=(_MONO,10), relief="flat", bd=0,
                             state="disabled", wrap="word",
                             padx=12, pady=10, selectbackground=BORDER)
        sb2 = ttk.Scrollbar(log_outer, command=self._log.yview,
                             style="Dark.Vertical.TScrollbar")
        self._log.config(yscrollcommand=sb2.set)
        sb2.pack(side="right", fill="y"); self._log.pack(fill="both", expand=True)
        return f

    def _build_history_tab(self, parent):
        f = tk.Frame(parent, bg=BG)
        tk.Label(f, text="FATIGUE SCORE \u2014 LAST 8 HOURS", bg=BG, fg=TEXT2,
                 font=(_MONO,9,"bold")).pack(anchor="w", padx=18, pady=(14,6))
        co = tk.Frame(f, bg=SURF2); co.pack(fill="x", padx=14)
        tk.Frame(co, bg=CYAN, height=1).pack(fill="x")
        self._chart = ScoreChart(co, height=160); self._chart.pack(fill="x")

        _sep(f, 14, (8,8))
        tk.Label(f, text="RECENT SESSIONS", bg=BG, fg=TEXT2,
                 font=(_MONO,9,"bold")).pack(anchor="w", padx=18, pady=(0,6))

        so = tk.Frame(f, bg=SURF2); so.pack(fill="both", expand=True, padx=14, pady=(0,10))
        tk.Frame(so, bg=AMBER, height=1).pack(fill="x")
        hr = tk.Frame(so, bg=SURF2); hr.pack(fill="x", padx=12, pady=(8,4))
        for col_txt, w in [("DATE / TIME",18),("DURATION",10),("AVG",6),("KEYS",7),("MODE",10)]:
            tk.Label(hr, text=col_txt, bg=SURF2, fg=TEXT3,
                     font=(_MONO,8,"bold"), width=w, anchor="w").pack(side="left")
        tk.Frame(so, bg=BORDER, height=1).pack(fill="x", padx=12)
        self._sessions_frame = tk.Frame(so, bg=SURF2)
        self._sessions_frame.pack(fill="both", expand=True, padx=12, pady=4)

        exp = tk.Label(f, text="\u2B07  EXPORT CSV", bg=BG, fg=TEXT3,
                        font=(_UI,9), cursor="hand2")
        exp.pack(anchor="e", padx=18, pady=4)
        exp.bind("<Button-1>", lambda e: self._do_export())
        exp.bind("<Enter>",    lambda e: exp.config(fg=CYAN))
        exp.bind("<Leave>",    lambda e: exp.config(fg=TEXT3))
        return f

    def _build_settings_tab(self, parent):
        f = tk.Frame(parent, bg=BG)

        # ── Scrollable container ──────────────────────────────────────────────
        canvas = tk.Canvas(f, bg=BG, highlightthickness=0)
        sb = ttk.Scrollbar(f, orient="vertical", command=canvas.yview,
                           style="Dark.Vertical.TScrollbar")
        canvas.configure(yscrollcommand=sb.set)
        sb.pack(side="right", fill="y")
        canvas.pack(side="left", fill="both", expand=True)
        inner_wrap = tk.Frame(canvas, bg=BG)
        _cwin = canvas.create_window((0, 0), window=inner_wrap, anchor="nw")

        def _on_cfg(e):
            canvas.configure(scrollregion=canvas.bbox("all"))
        inner_wrap.bind("<Configure>", _on_cfg)
        canvas.bind("<Configure>", lambda e: canvas.itemconfig(_cwin, width=e.width))

        # Improved mousewheel scrolling - bind to both canvas and inner frame
        scroll_cmd = lambda e: canvas.yview_scroll(-1*(e.delta//120), "units")
        canvas.bind("<MouseWheel>", scroll_cmd)
        inner_wrap.bind("<MouseWheel>", scroll_cmd)

        # Function to recursively bind mousewheel to all child widgets
        def _bind_mousewheel_recursive(widget):
            widget.bind("<MouseWheel>", scroll_cmd)
            for child in widget.winfo_children():
                _bind_mousewheel_recursive(child)

        # ── MONITORING SETTINGS ───────────────────────────────────────────────
        tk.Label(inner_wrap, text="MONITORING SETTINGS", bg=BG, fg=TEXT2,
                 font=(_MONO, 9, "bold")).pack(anchor="w", padx=18, pady=(14, 6))

        mon_outer = tk.Frame(inner_wrap, bg=SURF2); mon_outer.pack(fill="x", padx=14)
        tk.Frame(mon_outer, bg=AMBER, height=1).pack(fill="x")
        mon_inner = tk.Frame(mon_outer, bg=SURF2); mon_inner.pack(fill="x", padx=16, pady=14)

        self._settings_widgets = {}
        # (widget_key, label, db_key, display_factor, min, max, unit, default_display)
        SLIDERS = [
            ("checkin_interval_min",     "CHECK-IN INTERVAL",           "checkin_interval_min",  1,     10, 120, "min", 45),
            ("alert_threshold_pct",      "ALERT THRESHOLD",             "alert_threshold",        100,   30,  95, "%",  65),
            ("alert_duration_min",       "SUSTAINED ALERT BEFORE NOTIFY","alert_duration_min",   1,      1,  10, "min",  3),
            ("notification_cooldown_min","NOTIFICATION COOLDOWN",        "notification_cooldown", 1/60,   1,  60, "min",  5),
        ]
        for key, label, _dk, _factor, mn, mx, unit, default_disp in SLIDERS:
            row = tk.Frame(mon_inner, bg=SURF2); row.pack(fill="x", pady=8)
            lrow = tk.Frame(row, bg=SURF2); lrow.pack(fill="x")
            tk.Label(lrow, text=label, bg=SURF2, fg=TEXT2,
                     font=(_UI, 9, "bold"), anchor="w").pack(side="left")
            tk.Label(lrow, text=unit, bg=SURF2, fg=TEXT3,
                     font=(_MONO, 8)).pack(side="right")
            vr = tk.Frame(row, bg=SURF2); vr.pack(fill="x", pady=(3, 0))
            var = tk.IntVar(value=default_disp)
            tk.Label(vr, textvariable=var, bg=SURF2, fg=CYAN,
                     font=(_MONO, 14, "bold"), width=4, anchor="e").pack(side="right")
            tk.Scale(vr, from_=mn, to=mx, orient="horizontal", variable=var,
                     bg=SURF2, fg=TEXT1, troughcolor=BORDER2, activebackground=CYAN,
                     highlightthickness=0, showvalue=False, bd=0,
                     sliderrelief="flat", sliderlength=18
                     ).pack(side="left", fill="x", expand=True, padx=(0, 8))
            tk.Label(row, text=f"{mn} \u2013 {mx} {unit}", bg=SURF2, fg=TEXT3,
                     font=(_MONO, 7), anchor="w").pack(anchor="w")
            self._settings_widgets[key] = var

        _sep(mon_inner, 0, (10, 6))
        save_row = tk.Frame(mon_inner, bg=SURF2); save_row.pack(fill="x")
        _mkbtn(save_row, "  SAVE SETTINGS  ", self._save_settings, primary=True).pack(side="left")
        self._save_status = tk.Label(save_row, text="", bg=SURF2, fg=GREEN, font=(_MONO, 8))
        self._save_status.pack(side="left", padx=12)

        # ── APP BEHAVIOUR ─────────────────────────────────────────────────────
        _sep(inner_wrap, 14, (14, 0))
        tk.Label(inner_wrap, text="APP BEHAVIOUR", bg=BG, fg=TEXT2,
                 font=(_MONO, 9, "bold")).pack(anchor="w", padx=18, pady=(10, 6))

        ab_outer = tk.Frame(inner_wrap, bg=SURF2); ab_outer.pack(fill="x", padx=14)
        tk.Frame(ab_outer, bg=CYAN, height=1).pack(fill="x")
        ab_inner = tk.Frame(ab_outer, bg=SURF2); ab_inner.pack(fill="x", padx=16, pady=12)

        # Launch at login toggle
        try:
            from app.core.startup_manager import is_enabled as _startup_ok
            _startup_avail = True
        except Exception:
            _startup_avail = False
            def _startup_ok(): return False

        self._startup_var = tk.BooleanVar(value=_startup_ok())

        def _on_startup_toggle():
            if not _startup_avail:
                self._startup_var.set(False)
                self._show_setting_msg("Windows-only — not available on this platform.", CRIMSON)
                return
            from app.core.startup_manager import enable as _en, disable as _dis
            ok = _en() if self._startup_var.get() else _dis()
            if ok:
                st = "enabled" if self._startup_var.get() else "disabled"
                self._show_setting_msg(f"✓  Launch at login {st}.", GREEN)
            else:
                self._startup_var.set(not self._startup_var.get())
                self._show_setting_msg("Registry write failed — check permissions.", CRIMSON)

        tog_row = tk.Frame(ab_inner, bg=SURF2); tog_row.pack(fill="x", pady=6)
        left_col = tk.Frame(tog_row, bg=SURF2); left_col.pack(side="left", fill="both", expand=True)
        tk.Label(left_col, text="LAUNCH AT LOGIN", bg=SURF2, fg=TEXT1,
                 font=(_UI, 10, "bold"), anchor="w").pack(anchor="w")
        tk.Label(left_col, text="Auto-start BioType when Windows boots (no admin needed)",
                 bg=SURF2, fg=TEXT3, font=(_UI, 8), anchor="w").pack(anchor="w")
        tk.Checkbutton(tog_row, variable=self._startup_var, command=_on_startup_toggle,
                       bg=SURF2, fg=CYAN, selectcolor=SURF3,
                       activebackground=SURF2, activeforeground=CYAN,
                       relief="flat", cursor="hand2").pack(side="right", padx=(8, 0))

        self._app_status = tk.Label(ab_inner, text="", bg=SURF2, fg=GREEN, font=(_MONO, 8))
        self._app_status.pack(anchor="w", pady=(6, 0))

        # ── DATA & EXPORT ─────────────────────────────────────────────────────
        _sep(inner_wrap, 14, (14, 0))
        tk.Label(inner_wrap, text="DATA & EXPORT", bg=BG, fg=TEXT2,
                 font=(_MONO, 9, "bold")).pack(anchor="w", padx=18, pady=(10, 6))

        d_outer = tk.Frame(inner_wrap, bg=SURF2); d_outer.pack(fill="x", padx=14, pady=(0, 14))
        tk.Frame(d_outer, bg=GREEN, height=1).pack(fill="x")
        d_inner = tk.Frame(d_outer, bg=SURF2); d_inner.pack(fill="x", padx=16, pady=12)

        tk.Label(d_inner, text="DATABASE FILE", bg=SURF2, fg=TEXT3,
                 font=(_MONO, 8, "bold")).pack(anchor="w")
        from app.core.database import DB_PATH as _dbp
        self._db_path_lbl = tk.Label(d_inner, text=str(_dbp), bg=SURF2,
                                      fg=TEXT2, font=(_MONO, 9), anchor="w")
        self._db_path_lbl.pack(anchor="w", pady=(0, 10))

        exp_row = tk.Frame(d_inner, bg=SURF2); exp_row.pack(fill="x")
        _mkbtn(exp_row, "\u2B07  EXPORT SCORES CSV", self._do_export_scores, small=True).pack(side="left", padx=(0, 8))
        _mkbtn(exp_row, "\u2B07  EXPORT LABELS CSV", self._do_export_labels, small=True).pack(side="left", padx=(0, 8))
        _mkbtn(exp_row, "\u25B6  TRIGGER TEST CHECK-IN", self._trigger_test_checkin, small=True, primary=True).pack(side="left")

        self._export_status = tk.Label(d_inner, text="", bg=SURF2, fg=GREEN, font=(_MONO, 8))
        self._export_status.pack(anchor="w", pady=(8, 0))

        # ── ABOUT SECTION ─────────────────────────────────────────────────────
        _sep(inner_wrap, 14, (14, 0))
        tk.Label(inner_wrap, text="ABOUT", bg=BG, fg=TEXT2,
                 font=(_MONO, 9, "bold")).pack(anchor="w", padx=18, pady=(10, 6))

        about_outer = tk.Frame(inner_wrap, bg=SURF2)
        about_outer.pack(fill="x", padx=14, pady=(0, 14))
        tk.Frame(about_outer, bg=TEXT3, height=1).pack(fill="x")
        about_inner = tk.Frame(about_outer, bg=SURF2)
        about_inner.pack(fill="x", padx=16, pady=12)

        tk.Label(about_inner, text="BioType v8.1", bg=SURF2, fg=TEXT1,
                 font=(_UI, 11, "bold")).pack(anchor="w")
        tk.Label(about_inner, text="Cognitive Fatigue Detection via Keystroke Dynamics",
                 bg=SURF2, fg=TEXT2, font=(_UI, 9)).pack(anchor="w")
        tk.Label(about_inner, text="Ctrl+Shift+B: Toggle  |  Ctrl+1/2/3: Tabs  |  Ctrl+E: Export",
                 bg=SURF2, fg=TEXT3, font=(_MONO, 8)).pack(anchor="w", pady=(8, 0))

        # Apply recursive mousewheel binding to all widgets after building everything
        _bind_mousewheel_recursive(inner_wrap)

        return f

    def _build_statusbar(self):
        tk.Frame(self._root, bg=BORDER, height=1).pack(fill="x", side="bottom")
        bar = tk.Frame(self._root, bg=SURF3, height=32)
        bar.pack(fill="x", side="bottom"); bar.pack_propagate(False)
        self._stat_sessions = tk.Label(bar, text="Sessions: \u2014", bg=SURF3, fg=TEXT3, font=(_MONO,9))
        self._stat_sessions.pack(side="left", padx=16)
        self._stat_labels   = tk.Label(bar, text="Labels: \u2014",   bg=SURF3, fg=TEXT3, font=(_MONO,9))
        self._stat_labels.pack(side="left", padx=8)
        self._stat_today    = tk.Label(bar, text="Today avg: \u2014",bg=SURF3, fg=TEXT3, font=(_MONO,9))
        self._stat_today.pack(side="left", padx=8)
        self._stat_breaks   = tk.Label(bar, text="Breaks: \u2014", bg=SURF3, fg=TEXT3, font=(_MONO,9))
        self._stat_breaks.pack(side="left", padx=8)
        self._stat_db       = tk.Label(bar, text="DB  \u00B7  data/biotype.db", bg=SURF3, fg=TEXT3, font=(_MONO,9))
        self._stat_db.pack(side="right", padx=16)

    # ── History helpers ───────────────────────────────────────────────────────

    def _refresh_history(self):
        if self._get_history:
            self._chart.update_data(self._get_history(hours=8))
        if self._get_stats:
            stats = self._get_stats()
            self._render_sessions(stats.get("recent_sessions", []))

    def _render_sessions(self, sessions):
        for w in self._sessions_frame.winfo_children(): w.destroy()
        if not sessions:
            tk.Label(self._sessions_frame, text="No completed sessions yet.",
                     bg=SURF2, fg=TEXT3, font=(_UI,9)).pack(pady=8)
            return
        import datetime
        for sid, started, dur, avg, keys, mode in sessions:
            dt  = datetime.datetime.fromtimestamp(started).strftime("%Y-%m-%d  %H:%M")
            ds  = f"{int((dur or 0)//60)}m {int((dur or 0)%60)}s"
            av  = f"{int((avg or 0)*100):02d}"
            ac  = _sc(avg or 0)
            row = tk.Frame(self._sessions_frame, bg=SURF2); row.pack(fill="x", pady=2)
            for txt, col, ww in [(dt,TEXT1,18),(ds,TEXT2,10),(av,ac,6),(str(keys or 0),TEXT2,7),(mode.upper(),TEXT3,10)]:
                tk.Label(row, text=txt, bg=SURF2, fg=col,
                         font=(_MONO,9), width=ww, anchor="w").pack(side="left")

    def _refresh_settings(self):
        """Load current DB values into the slider widgets."""
        if not self._get_settings: return
        # (widget_key, db_key, display_factor)
        # display_val = db_val * display_factor
        mapping = [
            ("checkin_interval_min",     "checkin_interval_min",  1),      # stored as minutes
            ("alert_threshold_pct",      "alert_threshold",        100),   # stored as 0.65 → show 65
            ("alert_duration_min",       "alert_duration_min",    1),      # stored as minutes
            ("notification_cooldown_min","notification_cooldown",  1/60),  # stored as seconds → show minutes
        ]
        for wk, dk, factor in mapping:
            if wk not in self._settings_widgets: continue
            try:
                raw = float(self._get_settings(dk, "0"))
                self._settings_widgets[wk].set(max(1, int(round(raw * factor))))
            except Exception:
                pass
        # Refresh startup toggle (registry may have changed outside app)
        try:
            from app.core.startup_manager import is_enabled as _se
            self._startup_var.set(_se())
        except Exception:
            pass

    def _save_settings(self):
        """Write slider values back to DB."""
        if not self._save_setting:
            self._show_setting_msg("Settings backend not ready.", CRIMSON)
            return
        # (widget_key, db_key, storage_factor)
        # db_val = display_val * storage_factor
        mapping = [
            ("checkin_interval_min",     "checkin_interval_min",  1),     # store as minutes
            ("alert_threshold_pct",      "alert_threshold",        0.01), # store as 0.65
            ("alert_duration_min",       "alert_duration_min",    1),     # store as minutes
            ("notification_cooldown_min","notification_cooldown",  60),   # store as seconds
        ]
        for wk, dk, factor in mapping:
            if wk not in self._settings_widgets: continue
            try:
                self._save_setting(dk, str(self._settings_widgets[wk].get() * factor))
            except Exception:
                pass
        self._show_setting_msg("✓  Settings saved", GREEN)

    def _show_setting_msg(self, msg, colour=GREEN):
        """Show a temporary status message in the settings panel."""
        if hasattr(self, "_save_status"):
            self._save_status.config(text=msg, fg=colour)
            self._root.after(3000, lambda: self._save_status.config(text="") if hasattr(self, "_save_status") else None)
        if hasattr(self, "_app_status"):
            if colour != GREEN or "login" in msg.lower() or "platform" in msg.lower() or "registry" in msg.lower():
                self._app_status.config(text=msg, fg=colour)
                self._root.after(3000, lambda: self._app_status.config(text="") if hasattr(self, "_app_status") else None)

    def _do_export_scores(self):
        """Export scores table to a user-chosen CSV file."""
        if not self._export_csv:
            self._show_export_msg("Export not available — app not ready.", CRIMSON)
            return
        path = filedialog.asksaveasfilename(
            defaultextension=".csv",
            filetypes=[("CSV files", "*.csv"), ("All files", "*.*")],
            initialfile="biotype_scores.csv",
            title="Export Scores CSV",
        )
        if not path: return
        try:
            saved = self._export_csv(path)
            self._show_export_msg(f"✓  Exported to {saved}")
            self.log(f"Exported scores CSV → {saved}")
        except Exception as e:
            self._show_export_msg(f"Export failed: {e}", CRIMSON)

    def _do_export_labels(self):
        """Export labels table to a user-chosen CSV file."""
        if not self._export_labels_csv:
            self._show_export_msg("Labels export not available.", CRIMSON)
            return
        path = filedialog.asksaveasfilename(
            defaultextension=".csv",
            filetypes=[("CSV files", "*.csv"), ("All files", "*.*")],
            initialfile="biotype_labels.csv",
            title="Export Labels CSV",
        )
        if not path: return
        try:
            saved = self._export_labels_csv(path)
            self._show_export_msg(f"✓  Exported to {saved}")
            self.log(f"Exported labels CSV → {saved}")
        except Exception as e:
            self._show_export_msg(f"Export failed: {e}", CRIMSON)

    def _trigger_test_checkin(self):
        """Trigger a manual test check-in popup."""
        if hasattr(self, "_test_checkin_callback") and self._test_checkin_callback:
            self._test_checkin_callback()
            self._show_export_msg("✓  Test Check-In Triggered!")
        else:
            self._show_export_msg("Test Check-In Callback not configured.", CRIMSON)

    def _show_export_msg(self, msg, colour=GREEN):
        if hasattr(self, "_export_status"):
            self._export_status.config(text=msg, fg=colour)
            self._root.after(4000, lambda: self._export_status.config(text="") if hasattr(self, "_export_status") else None)

    def _do_export(self):
        """Legacy shim — now calls the scores exporter."""
        self._do_export_scores()

    # ── Public update API ─────────────────────────────────────────────────────

    def update_fatigue_score(self, score, trend=0):
        def _u():
            col = _sc(score); dim = _sd(score); lbl = _sl(score)
            self._ring.animate_to(score)

            # Add trend arrow to status label (ASCII-safe)
            arrow = ""
            if trend == 1:   arrow = " \u2191"   # rising fatigue
            elif trend == -1: arrow = " \u2193"  # improving

            self._status_var.set(f"{lbl}{arrow}")
            self._status_badge.config(fg=col, bg=dim)
            self._blink = not self._blink
            dc = col if self._blink else TEXT3
            self._live_dot.delete("all")
            self._live_dot.create_oval(2,2,8,8, fill=dc, outline="")
            self._mode_lbl.config(text=f"\u00B7  {lbl}{arrow}", fg=col)
            self._flyout.update_score(score)
            # Refresh time of day
            self._tod_lbl.config(text=_tod())
        self._root.after(0, _u)

    def update_calibration(self, count, total):
        def _u():
            self._calib_var.set(f"{count} / {total}  samples")
            self._calib_bar.set_progress(count / total)
        self._root.after(0, _u)

    def update_status(self, text, colour=TEXT3):
        self.log(text)

    def update_presence(self, state: str, gap_s: float = 0.0):
        """Update the status badge to reflect presence state during absence."""
        STATE_DISPLAY = {
            "ACTIVE":      None,
            "MICRO_BREAK": ("SHORT BREAK", CYAN_DIM, CYAN),
            "BREAK":       ("ON BREAK",    AMBER_DIM, AMBER),
            "IDLE":        ("IDLE",        "#12121E", "#686888"),
            "WARMUP":      ("WARMING UP",  "#12121E", AMBER),
        }
        info = STATE_DISPLAY.get(state)
        def _u():
            if info is None: return
            label, bg, fg = info
            m, s = divmod(int(gap_s), 60)
            disp = f"{label}  {m}m {s:02d}s" if gap_s > 60 else label
            if hasattr(self, "_status_badge"):
                self._status_badge.config(text=disp, bg=bg, fg=fg)
            if hasattr(self, "_mode_lbl"):
                self._mode_lbl.config(text=f"\u00B7  {label}", fg=fg)
        self._root.after(0, _u)

    def update_context(self, label: str, confidence: float):
        colours = {"PROSE": TEXT2, "CODE": CYAN, "FOCUSED": AMBER,
                   "RAPID": GREEN, "GAMING": VIOLET}
        col = colours.get(label, TEXT3)
        def _u():
            if hasattr(self, "_ctx_lbl"):
                self._ctx_lbl.config(text=f"{label}  ×{confidence:.2f}", fg=col)
        self._root.after(0, _u)

    def update_metrics(self, metrics):
        def _u():
            for k, v in metrics.items():
                if k not in self._cells: continue
                cell = self._cells[k]
                if k == "error_rate":
                    try: p=float(v.replace("%","")); c=CRIMSON if p>10 else AMBER if p>4 else TEXT1
                    except: c=TEXT1
                    cell.set(v, c)
                elif k == "pause_rate":
                    try: p=float(v.replace("%","")); c=CRIMSON if p>8 else AMBER if p>3 else TEXT1
                    except: c=TEXT1
                    cell.set(v, c)
                elif k == "alert_timer": cell.set(v, CRIMSON if v!="—" else TEXT3)
                else:                    cell.set(v, TEXT1)
            m = metrics
            if "mean_dwell" in m: self._flyout.update_cell("fly_dwell", m["mean_dwell"])
            if "kpm"        in m: self._flyout.update_cell("fly_kpm",   m["kpm"])
            if "error_rate" in m:
                try: ec = CRIMSON if float(m["error_rate"].replace("%",""))>5 else TEXT1
                except: ec = TEXT1
                self._flyout.update_cell("fly_err", m["error_rate"], ec)
            if "pause_rate" in m: self._flyout.update_cell("fly_pause", m["pause_rate"])
        self._root.after(0, _u)

    def update_ai_status(self, rf_active, n):
        def _u():
            from app.ai.label_collector import RF_MIN_LABELS
            self._ai_mode_lbl.config(
                text="HYBRID  IF + RF" if rf_active else "ISOLATION FOREST",
                fg=CYAN if rf_active else TEXT1)
            self._labels_bar.set_progress(min(n / RF_MIN_LABELS, 1.0))
            if rf_active:
                self._ai_sub.config(text=f"{n} labels  \u00B7  RF active", fg=GREEN)
            elif n >= RF_MIN_LABELS:
                self._ai_sub.config(text=f"{n} labels  \u00B7  RF ready", fg=AMBER)
            else:
                self._ai_sub.config(text=f"{n} labels  \u00B7  need {RF_MIN_LABELS-n} more for RF", fg=TEXT2)
            self._flyout.update_ai(rf_active, n)
        self._root.after(0, _u)

    def update_stats(self, sessions, labels, avg_today, presence_stats=None):
        def _u():
            self._stat_sessions.config(text=f"Sessions: {sessions}")
            self._stat_labels.config(text=f"Labels: {labels}")
            col = _sc(avg_today) if avg_today > 0 else TEXT3
            self._stat_today.config(
                text=f"Today avg: {int(avg_today*100):02d}" if avg_today>0 else "Today avg: \u2014",
                fg=col)
            if presence_stats and hasattr(self, "_stat_breaks"):
                bc = presence_stats.get("break_count_today", 0)
                bm = presence_stats.get("break_total_min", 0.0)
                self._stat_breaks.config(text=f"Breaks: {bc}  ({bm:.0f}m)")
        self._root.after(0, _u)

    def set_monitor_btn_state(self, enabled):
        def _u():
            self._monitor_ok = enabled
            self._monitor_btn.config(
                fg=TEXT1 if enabled else TEXT3,
                cursor="hand2" if enabled else "")
        self._root.after(0, _u)

    def set_calib_btn_state(self, enabled):
        def _u():
            self._calib_btn.config(
                text="\u25B6  START CALIBRATION" if enabled else "\u23F8  CALIBRATING\u2026",
                bg=CYAN if enabled else CYAN_DIM,
                fg="#000000" if enabled else TEXT3,
                cursor="hand2" if enabled else "")
        self._root.after(0, _u)

    def show_checkin(self, trigger, on_label, on_skip):
        def _u():
            # If a previous check-in card exists, verify it's still alive
            if self._checkin:
                try:
                    if self._checkin._w.winfo_exists():
                        return  # still showing — don't stack
                except Exception:
                    pass
                self._checkin = None  # dead window — allow new one
            self._checkin = CheckInCard(
                self._root, trigger=trigger,
                on_label=lambda l: (on_label(l), self._clear_checkin()),
                on_skip =lambda:   (on_skip(),   self._clear_checkin()),
            )
        self._root.after(0, _u)

    def _clear_checkin(self): self._checkin = None

    # ── Intervention UI methods ────────────────────────────────────────────

    def show_tier2(self, break_min, session_age_min,
                   on_start_break, on_snooze, on_override, on_ignore):
        """Show Tier 2 break suggestion card."""
        def _u():
            if self._tier2_card:
                try:
                    if self._tier2_card._w.winfo_exists():
                        return  # already showing
                except Exception:
                    pass
            self._tier2_card = Tier2Card(
                self._root, break_min, session_age_min,
                on_start_break=on_start_break,
                on_snooze=on_snooze,
                on_override=on_override,
                on_ignore=on_ignore,
            )
        self._root.after(0, _u)

    def show_tier3(self, session_age_min,
                   on_start_break, on_snooze, on_override):
        """Show Tier 3 critical alert card."""
        def _u():
            if self._tier3_card:
                try:
                    if self._tier3_card._w.winfo_exists():
                        return  # already showing
                except Exception:
                    pass
            self._tier3_card = Tier3Card(
                self._root, session_age_min,
                on_start_break=on_start_break,
                on_snooze=on_snooze,
                on_override=on_override,
            )
        self._root.after(0, _u)

    def show_break_timer(self, break_min, on_break_end, on_early_end):
        """Show the break timer window."""
        def _u():
            if self._break_timer:
                try: self._break_timer.close()
                except: pass
            self._break_timer = BreakTimerWindow(
                self._root, break_min,
                on_break_end=on_break_end,
                on_early_end=on_early_end,
            )
        self._root.after(0, _u)

    def close_tier2(self):
        if self._tier2_card:
            try: self._tier2_card.close()
            except: pass
            self._tier2_card = None

    def close_tier3(self):
        if self._tier3_card:
            try: self._tier3_card.close()
            except: pass
            self._tier3_card = None

    def close_break_timer(self):
        if self._break_timer:
            try: self._break_timer.close()
            except: pass
            self._break_timer = None

    def log(self, msg):
        ts   = time.strftime("%H:%M:%S")
        line = f"  {ts}   {msg}\n"
        def _u():
            self._log.config(state="normal")
            self._log.insert("end", line)
            self._log.see("end")
            lines = int(self._log.index("end-1c").split(".")[0])
            if lines > 150: self._log.delete("1.0", "30.0")
            self._log.config(state="disabled")
        self._root.after(0, _u)

    # ── Window management ─────────────────────────────────────────────────────

    def _minimize(self): self._root.iconify()

    def _hide_to_tray(self):
        """Hide window completely from taskbar - only visible in system tray."""
        self._root.withdraw()

    def show(self):
        self._root.deiconify()
        self._root.state("normal")
        self._root.lift()
        self._root.focus_force()

    def toggle(self):
        state = self._root.state()
        if state == "iconic": self.show()
        elif state == "normal": self._flyout.toggle()
        else: self.show()

    def _safe_monitor(self):
        if self._monitor_ok: self._cb_monitor()

    def set_is_calibrating_func(self, func):
        """Set function to check if calibration is in progress."""
        self._is_calibrating_func = func

    def _on_window_close(self):
        """Handle window close - minimize to tray if calibrating, quit otherwise."""
        # Check if calibration is in progress
        if self._is_calibrating_func and self._is_calibrating_func():
            self.log("Hiding to tray - calibration continues in background")
            self._hide_to_tray()
        else:
            # Show options if monitoring is active
            if hasattr(self, '_monitor_ok') and self._monitor_ok:
                import tkinter.messagebox as msgbox
                result = msgbox.askyesnocancel(
                    "BioType is Monitoring",
                    "BioType is actively monitoring fatigue.\n\n" +
                    "• YES: Hide to tray (keep monitoring)\n" +
                    "• NO: Quit BioType (stop monitoring)\n" +
                    "• CANCEL: Keep window open",
                    icon='question'
                )
                if result is True:  # YES - hide to tray
                    self.log("Hiding to tray - monitoring continues in background")
                    self._hide_to_tray()
                elif result is False:  # NO - quit
                    self._cb_quit()
                # CANCEL (None) - do nothing, keep window open
            else:
                self._cb_quit()

    def run(self):
        self._root.update_idletasks()
        if hasattr(self, "_auth_frame") and self._auth_frame.winfo_exists():
            sw = self._root.winfo_screenwidth(); sh = self._root.winfo_screenheight()
            self._root.geometry(f"400x520+{(sw-400)//2}+{(sh-520)//2}")
        else:
            sw = self._root.winfo_screenwidth(); sh = self._root.winfo_screenheight()
            self._root.geometry(f"{MAIN_W}x{MAIN_H}+{(sw-MAIN_W)//2}+{(sh-MAIN_H)//2}")
        self._root.mainloop()

    def destroy(self):
        self._root.after(0, self._root.destroy)

    def _generate_app_icon(self):
        """Generate and set a programmatic app icon."""
        try:
            import os
            from PIL import Image, ImageDraw

            # Create icon directory
            icon_dir = os.path.join(os.path.dirname(__file__), '..', 'assets')
            os.makedirs(icon_dir, exist_ok=True)
            icon_path = os.path.join(icon_dir, 'biotype.ico')

            # Generate 64x64 icon programmatically
            size = 64
            img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
            d = ImageDraw.Draw(img)

            # Dark background
            d.rectangle([0, 0, size, size], fill=(5, 5, 10, 255))

            # Cyan ring (like the tray icon)
            pad = 6
            d.ellipse([pad, pad, size-pad, size-pad], outline=(0, 240, 255, 255), width=4)

            # Center dot
            cx = cy = size // 2
            r = size // 8
            d.ellipse([cx-r, cy-r, cx+r, cy+r], fill=(0, 240, 255, 255))

            # Save as ICO
            img.save(icon_path, format='ICO', sizes=[(64, 64)])

            # Set as window icon
            self._root.iconbitmap(icon_path)
        except Exception:
            pass  # Fail silently if icon generation doesn't work

    # ── Profile Tab ──────────────────────────────────────────────────────────

    def _build_profile_tab(self, parent):
        f = tk.Frame(parent, bg=BG)
        
        # Header
        tk.Label(f, text="USER PROFILE & CLOUD SYNC", bg=BG, fg=TEXT2,
                 font=(_MONO, 9, "bold")).pack(anchor="w", padx=18, pady=(14, 6))
        
        inner = tk.Frame(f, bg=SURF2)
        inner.pack(fill="both", expand=True, padx=14, pady=(0, 14))
        tk.Frame(inner, bg=CYAN, height=1).pack(fill="x")
        
        # Content frame
        content = tk.Frame(inner, bg=SURF2)
        content.pack(expand=True, fill="both", pady=20)
        
        # Avatar Section
        self._avatar_canvas = tk.Canvas(content, width=128, height=128, bg=SURF3, bd=0, highlightthickness=0)
        self._avatar_canvas.pack(pady=15)
        self._avatar_canvas.create_text(64, 64, text="NO AVATAR", fill=TEXT3, font=(_UI, 10))
        
        btn_upload = _mkbtn(content, "\u21E7 UPLOAD PICTURE", self._upload_avatar, small=True)
        btn_upload.pack(pady=(0, 20))
        
        # Fields Section
        fields_f = tk.Frame(content, bg=SURF2)
        fields_f.pack(pady=10)
        
        tk.Label(fields_f, text="FULL NAME", bg=SURF2, fg=TEXT3, font=(_MONO, 8, "bold")).grid(row=0, column=0, sticky="w", pady=(0, 5), padx=5)
        self._entry_name = tk.Entry(fields_f, bg=SURF3, fg=TEXT1, font=(_UI, 11), insertbackground=TEXT1, relief="flat", width=30)
        self._entry_name.grid(row=1, column=0, ipady=5, padx=5, pady=(0, 15))
        
        tk.Label(fields_f, text="BIO / JOB TITLE", bg=SURF2, fg=TEXT3, font=(_MONO, 8, "bold")).grid(row=2, column=0, sticky="w", pady=(0, 5), padx=5)
        self._entry_bio = tk.Entry(fields_f, bg=SURF3, fg=TEXT1, font=(_UI, 11), insertbackground=TEXT1, relief="flat", width=30)
        self._entry_bio.grid(row=3, column=0, ipady=5, padx=5, pady=(0, 20))
        
        # Save Section
        self._btn_save_prof = _mkbtn(content, "\u2714 SAVE TO CLOUD", self._save_profile, primary=True)
        self._btn_save_prof.pack(pady=10)
        
        self._lbl_prof_status = tk.Label(content, text="", bg=SURF2, fg=GREEN, font=(_UI, 9))
        self._lbl_prof_status.pack()
        
        self._b64_avatar = None
        self._tk_avatar = None  # keep reference
        return f

    def _refresh_profile(self):
        if hasattr(self, '_get_profile') and self._get_profile:
            meta = self._get_profile()
            if meta:
                self._entry_name.delete(0, 'end')
                self._entry_bio.delete(0, 'end')
                
                if "full_name" in meta: self._entry_name.insert(0, meta["full_name"])
                if "bio" in meta:       self._entry_bio.insert(0, meta["bio"])
                
                if "avatar_b64" in meta:
                    self._b64_avatar = meta["avatar_b64"]
                    self._render_avatar(self._b64_avatar)

    def _render_avatar(self, b64_str):
        try:
            img_data = base64.b64decode(b64_str)
            img = Image.open(io.BytesIO(img_data))
            self._tk_avatar = ImageTk.PhotoImage(img)
            self._avatar_canvas.delete("all")
            self._avatar_canvas.create_image(64, 64, image=self._tk_avatar)
        except Exception:
            pass

    def _upload_avatar(self):
        path = filedialog.askopenfilename(filetypes=[("Image Files", "*.png;*.jpg;*.jpeg;*.bmp")])
        if not path: return
        try:
            img = Image.open(path)
            w, h = img.size
            s = min(w, h)
            img = img.crop(((w-s)//2, (h-s)//2, (w+s)//2, (h+s)//2))
            img = img.resize((128, 128), Image.Resampling.LANCZOS)
            
            buffered = io.BytesIO()
            # Convert to RGB if saving as JPEG
            if img.mode != 'RGB': img = img.convert('RGB')
            img.save(buffered, format="JPEG", quality=80)
            self._b64_avatar = base64.b64encode(buffered.getvalue()).decode("utf-8")
            self._render_avatar(self._b64_avatar)
        except Exception as e:
            self._lbl_prof_status.config(text=f"Image load error: {e}", fg=CRIMSON)

    def _save_profile(self):
        if not hasattr(self, '_update_profile') or not self._update_profile:
            return
            
        data = {
            "full_name": self._entry_name.get(),
            "bio": self._entry_bio.get()
        }
        if self._b64_avatar:
            data["avatar_b64"] = self._b64_avatar
            
        self._btn_save_prof.config(text="SAVING...", state="disabled")
        self._root.update()
        
        success = self._update_profile(data)
        
        self._btn_save_prof.config(text="\u2714 SAVE TO CLOUD", state="normal")
        if success:
            self._lbl_prof_status.config(text="Profile synchronized seamlessly.", fg=GREEN)
            self._root.after(3000, lambda: self._lbl_prof_status.config(text=""))
        else:
            self._lbl_prof_status.config(text="Cloud sync failed.", fg=CRIMSON)

