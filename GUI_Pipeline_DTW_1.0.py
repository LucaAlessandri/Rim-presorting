#!/usr/bin/env python3
"""
=============================================================================
GUI PIPELINE — Ceramic Profile Typology  (Turning Function + DTW edition)
=============================================================================
Step 1  →  Closed contour extraction
Step 2  →  Wall angle computation
Step 3  →  Typological clustering (Turning Function + DTW + HDBSCAN)
Step 4  →  Type catalogue  (one PDF per type)

REQUIREMENTS
------------
  pip install opencv-python numpy dtaidistance hdbscan scikit-learn pandas matplotlib

USAGE
-----
  python GUI_Pipeline_DTW.py
=============================================================================
"""

import tkinter as tk
from tkinter import ttk, filedialog, scrolledtext, messagebox
import threading
import sys
import os
import traceback
from pathlib import Path


# ─────────────────────────────────────────────────────────────────────────────
# COLOURS & STYLE
# ─────────────────────────────────────────────────────────────────────────────

BG_APP   = "#f0f0f0"
BG_LOG   = "#1e1e1e"
FG_LOG   = "#d4d4d4"

CLR_IDLE = "#c0c0c0"
CLR_RUN  = "#f59e0b"
CLR_OK   = "#22c55e"
CLR_ERR  = "#ef4444"

PAD = 8

PALETTE = [
    "#2563eb", "#dc2626", "#16a34a", "#d97706", "#7c3aed",
    "#0891b2", "#be185d", "#65a30d", "#ea580c", "#6d28d9",
    "#0f766e", "#b45309",
]


# ─────────────────────────────────────────────────────────────────────────────
# TRAFFIC LIGHT WIDGET
# ─────────────────────────────────────────────────────────────────────────────

class Semaforo(tk.Canvas):
    SIZE = 22

    def __init__(self, parent, **kw):
        kw.pop("bg", None)
        super().__init__(parent, width=self.SIZE, height=self.SIZE,
                         bg=BG_APP, highlightthickness=0, **kw)
        self._oval = self.create_oval(2, 2, self.SIZE - 2, self.SIZE - 2,
                                      fill=CLR_IDLE, outline="#999999", width=1.5)

    def set(self, stato):
        colori = {"idle": CLR_IDLE, "run": CLR_RUN, "ok": CLR_OK, "err": CLR_ERR}
        self.itemconfig(self._oval, fill=colori.get(stato, CLR_IDLE))


# ─────────────────────────────────────────────────────────────────────────────
# GENERIC PANEL BASE CLASS
# ─────────────────────────────────────────────────────────────────────────────

class PannelloStep(ttk.LabelFrame):

    def __init__(self, parent, titolo, output_files, **kw):
        super().__init__(parent, text=f"  {titolo}  ",
                         padding=(PAD, PAD, PAD, PAD), **kw)
        self._lock    = threading.Lock()
        self._running = False
        self._build_params()
        self._build_bottom(output_files)
        self._build_log()

    def _build_params(self):
        pass

    def _build_bottom(self, output_files):
        row = ttk.Frame(self)
        row.pack(fill="x", pady=(6, 2))
        self.btn_start = ttk.Button(row, text="▶  Start",
                                    command=self._avvia, width=12)
        self.btn_start.pack(side="left")
        self.semaforo = Semaforo(row)
        self.semaforo.pack(side="left", padx=(10, 16))
        ttk.Label(row, text=output_files, foreground="#555555",
                  font=("TkDefaultFont", 8)).pack(side="left")

    def _build_log(self):
        self.log = scrolledtext.ScrolledText(
            self, bg=BG_LOG, fg=FG_LOG,
            font=("Courier", 9), state="disabled",
            relief="flat", bd=0, wrap="word")
        self.log.pack(fill="both", expand=True, pady=(4, 0))

    def _log_clear(self):
        self.log.config(state="normal")
        self.log.delete("1.0", "end")
        self.log.config(state="disabled")

    def _log_write(self, text):
        self.log.config(state="normal")
        self.log.insert("end", text)
        self.log.see("end")
        self.log.config(state="disabled")

    def get_params(self):
        return {}

    def _get_app(self):
        return self.winfo_toplevel()

    def _avvia(self):
        with self._lock:
            if self._running:
                return
            self._running = True
        cartella = self._get_app().get_cartella()
        if not cartella:
            messagebox.showwarning("Missing folder",
                                   "Please select a working folder first.")
            self._running = False
            return
        self._log_clear()
        self.semaforo.set("run")
        self.btn_start.config(state="disabled")
        params = self.get_params()
        threading.Thread(target=self._thread_run,
                         args=(cartella, params), daemon=True).start()

    def _thread_run(self, cartella, params):
        try:
            self._esegui(cartella, params)
            self.after(0, lambda: self.semaforo.set("ok"))
        except Exception:
            msg = f"\n⚠  ERROR:\n{traceback.format_exc()}\n"
            self.after(0, lambda m=msg: self._log_write(m))
            self.after(0, lambda: self.semaforo.set("err"))
        finally:
            self._running = False
            self.after(0, lambda: self.btn_start.config(state="normal"))

    def _esegui(self, cartella, params):
        raise NotImplementedError


# ─────────────────────────────────────────────────────────────────────────────
# STDOUT REDIRECT
# ─────────────────────────────────────────────────────────────────────────────

class StdoutCapture:
    def __init__(self, pannello):
        self._pan = pannello
        self._buf = ""

    def write(self, text):
        self._buf += text
        while "\n" in self._buf:
            line, self._buf = self._buf.split("\n", 1)
            msg = line + "\n"
            self._pan.after(0, lambda m=msg: self._pan._log_write(m))

    def flush(self):
        if self._buf:
            msg = self._buf
            self._buf = ""
            self._pan.after(0, lambda m=msg: self._pan._log_write(m))


# ─────────────────────────────────────────────────────────────────────────────
# SHARED GEOMETRY HELPERS  (used by Steps 2, 3)
# ─────────────────────────────────────────────────────────────────────────────

def _truncate_contour_open(pts, y_cutoff):
    """
    Keep only the upper portion of a contour (y <= y_cutoff).
    y=0 is the rim; y increases toward the base.
    Returns an OPEN contour — no artificial closing segment.
    Crossing points at y_cutoff are interpolated.
    """
    import numpy as np
    n   = len(pts)
    abv = pts[:, 1] <= y_cutoff
    if abv.sum() < 5:  return None
    if abv.all():      return pts.copy()
    result = []
    for i in range(n):
        prv = (i - 1) % n
        nxt = (i + 1) % n
        if abv[i] and not abv[prv]:
            y0, y1 = pts[prv, 1], pts[i, 1]
            if y1 != y0:
                t  = (y_cutoff - y0) / (y1 - y0)
                xc = pts[prv, 0] + t * (pts[i, 0] - pts[prv, 0])
                result.append([xc, y_cutoff])
        if abv[i]:
            result.append(list(pts[i]))
        if abv[i] and not abv[nxt]:
            y0, y1 = pts[i, 1], pts[nxt, 1]
            if y1 != y0:
                t  = (y_cutoff - y0) / (y1 - y0)
                xc = pts[i, 0] + t * (pts[nxt, 0] - pts[i, 0])
                result.append([xc, y_cutoff])
    if len(result) < 5: return None
    return np.array(result)      # ← NOT closed


def _resample_equidistant(pts, n_points):
    """Resample a curve (open or closed) to *n_points* equidistant along arc length."""
    import numpy as np
    diffs   = np.diff(pts, axis=0)
    seg_len = np.sqrt((diffs ** 2).sum(axis=1))
    cum_len = np.concatenate([[0.0], np.cumsum(seg_len)])
    total   = cum_len[-1]
    if total == 0:
        return None
    targets = np.linspace(0, total, n_points)
    out     = np.zeros((n_points, 2))
    for i, s in enumerate(targets):
        idx = int(np.searchsorted(cum_len, s, side='right')) - 1
        idx = min(idx, len(pts) - 2)
        denom = cum_len[idx + 1] - cum_len[idx]
        if denom == 0:
            out[i] = pts[idx]
        else:
            t = (s - cum_len[idx]) / denom
            out[i] = pts[idx] + t * (pts[idx + 1] - pts[idx])
    return out


def _turning_function(pts):
    """
    Compute the turning function from a sequence of (x, y) points.
    Returns a 1-D array of length (len(pts) - 1) with unwrapped tangent angles,
    normalised so that the first angle is 0.
    """
    import numpy as np
    d = np.diff(pts, axis=0)
    angles = np.arctan2(d[:, 1], d[:, 0])
    angles = np.unwrap(angles)
    angles -= angles[0]
    return angles


def _wall_angle(x, y, pct=0.60):
    """Wall angle from profile contour (positive = open, negative = closed)."""
    import numpy as np
    h   = y.max(); cut = h * (1 - pct)
    yi  = np.round(y).astype(int)
    xmx = {k: x[yi == k].max()
           for k in range(int(y.min()), int(y.max()) + 1)
           if (yi == k).sum() > 0}
    yv  = np.array([k for k in sorted(xmx) if k >= cut])
    xv  = np.array([xmx[k] for k in yv])
    if len(yv) < 10:
        return 0.0
    return float(np.degrees(np.arctan(np.polyfit(yv, xv, 1)[0])))


# ─────────────────────────────────────────────────────────────────────────────
# DTW HELPERS
# ─────────────────────────────────────────────────────────────────────────────

def _dtw_distance_matrix(sequences, window_frac=0.1):
    """
    Compute a symmetric pairwise DTW distance matrix.

    Tries dtaidistance (fast C backend) first; falls back to a pure-numpy
    windowed DTW implementation.

    Parameters
    ----------
    sequences : list of 1-D np.ndarray  (all same length)
    window_frac : float
        Sakoe-Chiba band as a fraction of sequence length (default 10 %).
    """
    import numpy as np
    n = len(sequences)
    L = len(sequences[0])
    window = max(2, int(L * window_frac))

    # ── try dtaidistance (compiled C) ────────────────────────────────────
    try:
        from dtaidistance import dtw as dtw_lib
        dm = dtw_lib.distance_matrix_fast(
            sequences, compact=False, window=window, parallel=True)
        # dtaidistance returns inf for unfilled entries; replace with 0 on diag
        dm = np.array(dm)
        dm[np.isinf(dm)] = 0.0
        # symmetrise just in case
        dm = (dm + dm.T) / 2.0
        np.fill_diagonal(dm, 0.0)
        return dm
    except (ImportError, AttributeError):
        pass

    # ── try dtaidistance pure-python ─────────────────────────────────────
    try:
        from dtaidistance import dtw as dtw_lib
        dm = dtw_lib.distance_matrix(
            sequences, compact=False, window=window)
        dm = np.array(dm)
        dm[np.isinf(dm)] = 0.0
        dm = (dm + dm.T) / 2.0
        np.fill_diagonal(dm, 0.0)
        return dm
    except (ImportError, AttributeError):
        pass

    # ── fallback: numpy windowed DTW ─────────────────────────────────────
    print("  (dtaidistance not available — using numpy DTW fallback, slower)")

    def _dtw_pair(s1, s2, w):
        m = len(s1)
        cost = np.full((m + 1, m + 1), np.inf)
        cost[0, 0] = 0.0
        for i in range(1, m + 1):
            lo = max(1, i - w)
            hi = min(m, i + w) + 1
            for j in range(lo, hi):
                c = (s1[i - 1] - s2[j - 1]) ** 2
                cost[i, j] = c + min(cost[i - 1, j],
                                     cost[i, j - 1],
                                     cost[i - 1, j - 1])
        return float(np.sqrt(cost[m, m]))

    dm = np.zeros((n, n))
    total_pairs = n * (n - 1) // 2
    done = 0
    report_every = max(1, total_pairs // 20)
    for i in range(n):
        for j in range(i + 1, n):
            d = _dtw_pair(sequences[i], sequences[j], window)
            dm[i, j] = dm[j, i] = d
            done += 1
            if done % report_every == 0:
                print(f"    DTW progress: {done}/{total_pairs} "
                      f"({done / total_pairs * 100:.0f}%)")
    return dm


# ─────────────────────────────────────────────────────────────────────────────
# STEP 1 — Contour extraction  (unchanged)
# ─────────────────────────────────────────────────────────────────────────────

class PannelloStep1(PannelloStep):

    def __init__(self, parent, **kw):
        super().__init__(parent,
            titolo="STEP 1  —  Closed contour extraction",
            output_files="Output:  *_contour.csv  (one file per image)",
            **kw)

    def _build_params(self):
        frm = ttk.Frame(self)
        frm.pack(fill="x", pady=(0, 2))
        ttk.Label(frm, text="Smoothing window:").grid(row=0, column=0,
                  sticky="w", padx=(0, 6))
        self._smooth = tk.IntVar(value=7)
        ttk.Spinbox(frm, from_=3, to=31, increment=2,
                    textvariable=self._smooth, width=6).grid(row=0, column=1,
                    sticky="w")
        ttk.Label(frm, text="(odd integer, px — default 7)",
                  foreground="#777777").grid(row=0, column=2, sticky="w", padx=8)

    def get_params(self):
        return {"smooth_window": int(self._smooth.get())}

    def _esegui(self, cartella, params):
        old_dir, old_out = os.getcwd(), sys.stdout
        try:
            os.chdir(cartella); sys.stdout = StdoutCapture(self)
            import cv2, numpy as np, glob

            SW = params["smooth_window"]

            def line_thickness(binary):
                h, w = binary.shape
                zona = binary[:, w//3: 2*w//3]
                sp = []
                for col in range(0, zona.shape[1], 20):
                    run = 0
                    for v in zona[:, col]:
                        if v > 0:
                            run += 1
                        elif run:
                            if run < 30: sp.append(run)
                            run = 0
                for row in range(0, h, 20):
                    run = 0
                    for v in zona[row, :]:
                        if v > 0:
                            run += 1
                        elif run:
                            if run < 30: sp.append(run)
                            run = 0
                return max(sp) if sp else 3

            def extract(path):
                img  = cv2.imread(str(path))
                if img is None: raise FileNotFoundError(f"Cannot read {path}")
                gray = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
                _, bw = cv2.threshold(gray, 128, 255, cv2.THRESH_BINARY_INV)
                sp   = line_thickness(bw); ke = sp*2+3
                nuc  = cv2.erode(bw, np.ones((ke, ke), np.uint8))
                rec  = nuc.copy(); ks = np.ones((3, 3), np.uint8)
                for _ in range(ke*3+50):
                    prev = rec.copy()
                    rec  = cv2.bitwise_and(cv2.dilate(rec, ks), bw)
                    if np.array_equal(prev, rec): break
                kv  = max(ke*2, 15)
                cln = cv2.morphologyEx(rec, cv2.MORPH_OPEN, np.ones((kv, 1), np.uint8))
                cln = cv2.morphologyEx(cln, cv2.MORPH_OPEN, np.ones((1, kv), np.uint8))
                ctrs, _ = cv2.findContours(cln, cv2.RETR_EXTERNAL,
                                           cv2.CHAIN_APPROX_NONE)
                if not ctrs: raise ValueError("No contour found")
                pts = max(ctrs, key=cv2.contourArea).squeeze().astype(float)
                if pts.ndim == 1: raise ValueError("Contour too small")
                if not np.array_equal(pts[0], pts[-1]):
                    pts = np.vstack([pts, pts[0]])
                sm  = pts.copy(); pad = SW // 2
                for d in range(2):
                    padded  = np.pad(pts[:, d], pad, mode='wrap')
                    sm[:, d] = np.convolve(padded, np.ones(SW)/SW,
                                           mode='valid')[:len(pts)]
                return sm, sp, ke, kv

            files = sorted(sum([glob.glob(f'*.{e}')
                           for e in ['jpg', 'jpeg', 'png', 'tif', 'tiff']], []))
            print(f"Found {len(files)} images\n")
            if not files: raise FileNotFoundError("No images in folder!")

            ok = err = 0
            for f in files:
                name = Path(f).stem
                try:
                    pts, sp, ke, kv = extract(f)
                    al = pts.copy()
                    al[:, 0] -= pts[:, 0].min()
                    al[:, 1] -= pts[:, 1].min()
                    hdr = "x_original_px,y_original_px,x_aligned_px,y_aligned_px"
                    np.savetxt(f'{name}_contour.csv',
                               np.column_stack([pts, al]),
                               delimiter=',', header=hdr, comments='', fmt='%.4f')
                    print(f"  ✓ {name}: {len(pts)} pts, "
                          f"{al[:,1].max():.0f}×{al[:,0].max():.0f}px, "
                          f"lines={sp}px")
                    ok += 1
                except Exception as e:
                    print(f"  ✗ {name}: {e}"); err += 1

            print(f"\n{'='*50}")
            print(f"DONE: {ok} extracted, {err} errors")
        finally:
            os.chdir(old_dir); sys.stdout = old_out


# ─────────────────────────────────────────────────────────────────────────────
# STEP 2 — Wall angle computation
# ─────────────────────────────────────────────────────────────────────────────

class PannelloStep2(PannelloStep):

    def __init__(self, parent, **kw):
        super().__init__(parent,
            titolo="STEP 2  —  Wall angle computation",
            output_files="Output:  wall_angles.csv  ·  wall_angle_histogram.png",
            **kw)

    # ── override _build_log to split log + image preview ──────────────
    def _build_log(self):
        container = ttk.Frame(self)
        container.pack(fill="both", expand=True, pady=(4, 0))

        # log (left)
        self.log = scrolledtext.ScrolledText(
            container, bg=BG_LOG, fg=FG_LOG,
            font=("Courier", 9), state="disabled",
            relief="flat", bd=0, wrap="word", width=50)
        self.log.pack(side="left", fill="both", expand=True)

        # image preview (right)
        self._img_frame = ttk.LabelFrame(container,
                                         text="  Wall angle histogram  ",
                                         padding=4)
        self._img_frame.pack(side="right", fill="both",
                             expand=True, padx=(8, 0))
        self._img_label = ttk.Label(
            self._img_frame,
            text="Run Step 2 to generate histogram",
            foreground="#999999", anchor="center")
        self._img_label.pack(fill="both", expand=True)
        self._photo = None   # prevent garbage collection

    def _show_histogram(self, img_path):
        """Load histogram PNG and display it in the preview panel."""
        try:
            from PIL import Image, ImageTk
            img = Image.open(img_path)
            # fit to available space (max ~500px wide)
            max_w = max(self._img_frame.winfo_width() - 12, 400)
            max_h = max(self._img_frame.winfo_height() - 12, 300)
            img.thumbnail((max_w, max_h), Image.LANCZOS)
            self._photo = ImageTk.PhotoImage(img)
            self._img_label.configure(image=self._photo, text="")
        except ImportError:
            self._img_label.configure(
                text="Install Pillow to see preview\n"
                     "(pip install Pillow)",
                image="")
        except Exception as e:
            self._img_label.configure(
                text=f"Cannot display: {e}", image="")

    def _build_params(self):
        frm = ttk.Frame(self)
        frm.pack(fill="x", pady=(0, 2))

        ttk.Label(frm, text="Wall measurement zone (%):").grid(
            row=0, column=0, sticky="w", padx=(0, 6))
        self._wall_pct = tk.IntVar(value=60)
        ttk.Spinbox(frm, from_=30, to=90, increment=5,
                    textvariable=self._wall_pct, width=5).grid(
            row=0, column=1, sticky="w")
        ttk.Label(frm,
                  text="Lower N% of the profile used to measure wall inclination",
                  foreground="#777777",
                  font=("TkDefaultFont", 8)).grid(
            row=0, column=2, sticky="w", padx=(8, 0))

    def get_params(self):
        return {"wall_pct": int(self._wall_pct.get())}

    def _esegui(self, cartella, params):
        old_dir, old_out = os.getcwd(), sys.stdout
        try:
            os.chdir(cartella); sys.stdout = StdoutCapture(self)
            import numpy as np, glob

            WALL_PCT = params["wall_pct"] / 100.0
            csv_files = sorted(glob.glob('*_contour.csv'))
            print(f"Found {len(csv_files)} contour files\n")
            if not csv_files:
                raise FileNotFoundError(
                    "No *_contour.csv files — run Step 1 first.")

            risultati = []; angoli = []; n_ok = n_err = 0

            for fp in csv_files:
                name = Path(fp).stem.replace('_contour', '')
                try:
                    data = np.loadtxt(fp, delimiter=',', skiprows=1)
                    x, y = data[:, 2], data[:, 3]
                    ang  = _wall_angle(x, y, pct=WALL_PCT)
                    risultati.append((name, y.max(), ang))
                    angoli.append(ang)
                    n_ok += 1
                except Exception as e:
                    print(f"  ✗ {name}: {e}"); n_err += 1

            print(f"Processed: {n_ok}" +
                  (f"  |  Errors: {n_err}" if n_err else ""))

            # ── save CSV ──────────────────────────────────────────────────
            with open('wall_angles.csv', 'w') as f:
                f.write('name,height_px,wall_angle\n')
                for nm, h, ang in risultati:
                    f.write(f'{nm},{h:.1f},{ang:.4f}\n')
            print(f"  Saved: wall_angles.csv\n")

            # ── histogram ─────────────────────────────────────────────────
            ang = np.array(angoli)

            try:
                import matplotlib; matplotlib.use('Agg')
                import matplotlib.pyplot as plt
                fig, ax = plt.subplots(figsize=(9, 5))
                ax.hist(ang, bins=30, color='#2563eb', edgecolor='white',
                        linewidth=0.5, alpha=0.85)
                ax.set_xlabel('Wall angle (°)', fontsize=11)
                ax.set_ylabel('Number of profiles', fontsize=11)
                ax.set_title(f'Wall angle distribution  '
                             f'({len(ang)} profiles)\n'
                             f'Use this to choose the angle threshold '
                             f'in Step 3',
                             fontsize=12, fontweight='bold')
                ax.grid(True, alpha=0.25, linestyle='--')
                plt.tight_layout()
                plt.savefig('wall_angle_histogram.png', dpi=150,
                            bbox_inches='tight')
                plt.close()
                print(f"  Saved: wall_angle_histogram.png")
                # show in GUI
                hist_path = os.path.join(cartella,
                                         'wall_angle_histogram.png')
                self.after(100, lambda p=hist_path:
                           self._show_histogram(p))
            except ImportError:
                print("  (matplotlib not available — histogram skipped)")

            # ── summary ───────────────────────────────────────────────────
            print(f"\n{'='*50}")
            print(f"DONE — {len(risultati)} profiles")
            print(f"  Wall angle range: {ang.min():.1f}° – {ang.max():.1f}°")
            print(f"  Mean: {ang.mean():.1f}°  |  Median: {np.median(ang):.1f}°")
            print(f"\n  → Check the histogram, then set the angle "
                  f"threshold in Step 3")
        finally:
            os.chdir(old_dir); sys.stdout = old_out


# ─────────────────────────────────────────────────────────────────────────────
# STEP 3 — Turning function + DTW + HDBSCAN
# ─────────────────────────────────────────────────────────────────────────────

class PannelloStep3(PannelloStep):

    def __init__(self, parent, **kw):
        super().__init__(parent,
            titolo="STEP 3  —  Typological clustering "
                   "(Turning Function + DTW + HDBSCAN)",
            output_files=("Output:  typology_clusters.csv  ·  "
                          "typology_summary.txt  ·  "
                          "mds_*.png  ·  overlay_*.png  ·  "
                          "dtw_matrix_*.npy"),
            **kw)

    def _build_params(self):
        frm = ttk.Frame(self)
        frm.pack(fill="x", pady=(0, 4))

        app = self._get_app()

        params_def = [
            ("Min. height (px)",           "altezza",       0,    9999, 50,   None,
             "Exclude profiles shorter than N px"),
            ("Angle threshold (±°)",        "angolo",       0.5,  30,   0.5,  5.0,
             "Boundary open / cylindrical / closed"),
            ("Rim depth (px)",              "rim_px",       50,   1000, 25,   200,
             "Analyse top N pixels of each profile (fixed, not %)"),
            ("Resample points",             "n_resample",   32,   512,  16,   128,
             "Points on resampled rim contour"),
            ("DTW window (%)",              "dtw_window",   5,    50,   5,    10,
             "Sakoe-Chiba band as % of sequence length"),
            ("HDBSCAN min cluster size",    "hdb_size",     2,    100,  1,    8,
             "Minimum profiles to form a type"),
            ("HDBSCAN min samples",         "hdb_samples",  1,    20,   1,    3,
             "Clustering conservatism"),
            ("Min profiles for clustering", "min_prof",     5,    200,  5,    15,
             "Below this threshold: all assigned to type_0"),
        ]

        self._vars = {}
        for i, (lbl, key, lo, hi, inc, default, tip) in enumerate(params_def):
            r = i // 2; c = (i % 2) * 3
            ttk.Label(frm, text=lbl + ":").grid(
                row=r, column=c, sticky="w",
                padx=(0 if c == 0 else 20, 4), pady=2)

            if key == "altezza":
                var = app.shared_min_height
            elif isinstance(default, float):
                var = tk.DoubleVar(value=default)
            else:
                var = tk.IntVar(value=default)

            sb = ttk.Spinbox(frm, from_=lo, to=hi, increment=inc,
                             textvariable=var, width=7)
            sb.grid(row=r, column=c+1, sticky="w", pady=2)
            if isinstance(var, tk.DoubleVar):
                def _make_rounder(v, step):
                    def _round(*_):
                        try:
                            rounded = round(v.get(),
                                            len(str(step).split(".")[-1]))
                            if v.get() != rounded:
                                v.set(rounded)
                        except (tk.TclError, ValueError):
                            pass
                    return _round
                var.trace_add("write", _make_rounder(var, inc))
            ttk.Label(frm, text=tip, foreground="#777777",
                      font=("TkDefaultFont", 8)).grid(
                row=r, column=c+2, sticky="w", padx=(4, 0), pady=2)
            self._vars[key] = var

        frm.columnconfigure(2, weight=1); frm.columnconfigure(5, weight=1)

        # ── cluster selection method (combobox, not a spinbox) ────────
        r_extra = (len(params_def) + 1) // 2
        ttk.Label(frm, text="HDBSCAN selection method:").grid(
            row=r_extra, column=0, sticky="w", padx=(0, 4), pady=2)
        self._sel_method = tk.StringVar(value="leaf")
        ttk.Combobox(frm, textvariable=self._sel_method,
                     values=["leaf", "eom"], width=6,
                     state="readonly").grid(
            row=r_extra, column=1, sticky="w", pady=2)
        ttk.Label(frm,
                  text="'leaf' = finer types (recommended)  ·  "
                       "'eom' = fewer, broader types",
                  foreground="#777777",
                  font=("TkDefaultFont", 8)).grid(
            row=r_extra, column=2, sticky="w", padx=(4, 0), pady=2)

    def get_params(self):
        d = {k: v.get() for k, v in self._vars.items()}
        d["hdb_method"] = self._sel_method.get()
        return d

    def _esegui(self, cartella, params):
        old_dir, old_out = os.getcwd(), sys.stdout
        try:
            os.chdir(cartella); sys.stdout = StdoutCapture(self)
            import numpy as np, pandas as pd

            SOGLIA_ALT = int(params["altezza"])
            SOGLIA_ANG = float(params["angolo"])
            RIM_PX     = int(params["rim_px"])
            N_RESAMPLE = int(params["n_resample"])
            DTW_WIN    = float(params["dtw_window"]) / 100.0
            HDB_MCS    = int(params["hdb_size"])
            HDB_MS     = int(params["hdb_samples"])
            HDB_SEL    = str(params["hdb_method"])
            MIN_PROF   = int(params["min_prof"])

            # ── import HDBSCAN ────────────────────────────────────────────
            try:
                import hdbscan as hdb; HDBSCAN = hdb.HDBSCAN
            except ImportError:
                try:
                    from sklearn.cluster import HDBSCAN
                except ImportError:
                    raise ImportError(
                        "HDBSCAN not found → pip install hdbscan")

            # ── load wall angles ──────────────────────────────────────────
            print("Loading wall_angles.csv ...")
            df = pd.read_csv('wall_angles.csv')
            print(f"  {len(df)} profiles total")

            df_f = df[df['height_px'] >= SOGLIA_ALT].copy().reset_index(
                drop=True)
            print(f"  {len(df_f)} profiles with height ≥ {SOGLIA_ALT}px")

            # ── STAGE 1: classify by wall angle ───────────────────────────
            print(f"\n{'='*50}")
            print(f"STAGE 1 — Separation by wall angle (±{SOGLIA_ANG}°)")
            df_f['class'] = 'cylindrical'
            df_f.loc[df_f['wall_angle'] < -SOGLIA_ANG, 'class'] = 'closed'
            df_f.loc[df_f['wall_angle'] >  SOGLIA_ANG, 'class'] = 'open'
            for cls in ['open', 'cylindrical', 'closed']:
                sub = df_f[df_f['class'] == cls]['wall_angle']
                if len(sub):
                    print(f"  {cls:<14}: {len(sub):>4} profiles "
                          f"({sub.min():+.1f}° – {sub.max():+.1f}°)")

            # ── STAGE 2: turning function + DTW + HDBSCAN per class ──────
            print(f"\n{'='*50}")
            print("STAGE 2 — Turning function + DTW clustering "
                  "within each class")

            def load_contour(name):
                fp = Path(f"{name}_contour.csv")
                if not fp.exists():
                    return None, None
                d = np.loadtxt(fp, delimiter=',', skiprows=1)
                return d[:, 2], d[:, 3]

            def compute_turning(name, y_cutoff, n_pts):
                """Load contour → truncate (open) → resample → turning fn."""
                x, y = load_contour(name)
                if x is None:
                    return None
                pts = np.column_stack([x, y])
                rim = _truncate_contour_open(pts, y_cutoff)
                if rim is None:
                    return None
                resampled = _resample_equidistant(rim, n_pts)
                if resampled is None:
                    return None
                tf = _turning_function(resampled)
                return tf

            def cluster_group(df_g, cls):
                n = len(df_g)

                # ── compute turning functions ─────────────────────────────
                print(f"\n  {cls.upper()}: {n} profiles")
                print(f"    Computing turning functions "
                      f"(rim={RIM_PX}px, "
                      f"{N_RESAMPLE} pts) ...")

                names = df_g['name'].tolist()
                tfs = []
                valid_idx = []

                for i, name in enumerate(names):
                    tf = compute_turning(name, RIM_PX, N_RESAMPLE)
                    if tf is not None and len(tf) == N_RESAMPLE - 1:
                        tfs.append(tf)
                        valid_idx.append(i)
                    else:
                        print(f"    ⚠ {name}: turning function failed "
                              "— excluded")

                n_valid = len(tfs)
                print(f"    {n_valid} valid turning functions "
                      f"({n - n_valid} excluded)")

                if n_valid == 0:
                    df_g = df_g.copy()
                    df_g['subtype'] = -1
                    df_g['probability'] = 0.0
                    df_g['outlier_score'] = 0.0
                    df_g['mds_1'] = 0.0
                    df_g['mds_2'] = 0.0
                    return df_g

                # work on valid subset
                df_valid = df_g.iloc[valid_idx].copy().reset_index(drop=True)

                if n_valid < MIN_PROF:
                    df_valid['subtype'] = 0
                    df_valid['probability'] = 1.0
                    df_valid['outlier_score'] = 0.0
                    df_valid['mds_1'] = 0.0
                    df_valid['mds_2'] = 0.0
                    print(f"    Too few profiles for clustering "
                          f"→ all assigned to {cls}_0")
                    # reattach excluded
                    return _reattach_excluded(df_g, df_valid, valid_idx)

                # ── DTW distance matrix ───────────────────────────────────
                print(f"    Computing DTW distance matrix "
                      f"({n_valid}×{n_valid} = "
                      f"{n_valid*(n_valid-1)//2} pairs, "
                      f"window={int(DTW_WIN*100)}%) ...")
                sequences = [tf.astype(np.double) for tf in tfs]
                dm = _dtw_distance_matrix(sequences, window_frac=DTW_WIN)

                # save matrix for inspection
                np.save(f'dtw_matrix_{cls}.npy', dm)
                print(f"    Saved: dtw_matrix_{cls}.npy")

                # ── HDBSCAN on precomputed distances ──────────────────────
                mcs = max(min(HDB_MCS, n_valid // 3), 3)
                cl  = HDBSCAN(min_cluster_size=mcs,
                              min_samples=HDB_MS,
                              metric='precomputed',
                              cluster_selection_method=HDB_SEL)
                cl.fit(dm)

                lbl  = cl.labels_
                prob = getattr(cl, 'probabilities_', np.ones(n_valid))
                osco = getattr(cl, 'outlier_scores_', np.zeros(n_valid))

                ncl = len(set(lbl)) - (1 if -1 in lbl else 0)
                nn  = int((lbl == -1).sum())
                print(f"    → {ncl} subtypes, noise={nn} "
                      f"({nn/n_valid*100:.1f}%), "
                      f"sizes={sorted([int(np.sum(lbl==i)) for i in range(ncl)], reverse=True)}")

                # ── MDS for visualisation ─────────────────────────────────
                try:
                    from sklearn.manifold import MDS
                    mds = MDS(n_components=2, dissimilarity='precomputed',
                              random_state=42, normalized_stress='auto')
                    coords = mds.fit_transform(dm)
                except ImportError:
                    coords = np.zeros((n_valid, 2))
                    print("    (sklearn not available — MDS skipped)")

                df_valid['subtype'] = lbl
                df_valid['probability'] = np.round(prob, 4)
                df_valid['outlier_score'] = np.round(osco, 4)
                df_valid['mds_1'] = np.round(coords[:, 0], 6)
                df_valid['mds_2'] = np.round(coords[:, 1], 6)

                return _reattach_excluded(df_g, df_valid, valid_idx)

            def _reattach_excluded(df_g, df_valid, valid_idx):
                """
                Build full output: valid profiles get their cluster results,
                excluded profiles get subtype = -1 (noise).
                """
                df_out = df_g.copy()
                df_out['subtype'] = -1
                df_out['probability'] = 0.0
                df_out['outlier_score'] = 0.0
                df_out['mds_1'] = 0.0
                df_out['mds_2'] = 0.0
                for col in ['subtype', 'probability', 'outlier_score',
                            'mds_1', 'mds_2']:
                    for j, orig_i in enumerate(valid_idx):
                        df_out.iloc[orig_i, df_out.columns.get_loc(col)] = \
                            df_valid.iloc[j][col]
                return df_out

            # ── run clustering per class ──────────────────────────────────
            res = []
            for cls in ['open', 'cylindrical', 'closed']:
                dfc = df_f[df_f['class'] == cls].copy().reset_index(
                    drop=True)
                if not len(dfc):
                    continue
                dfo = cluster_group(dfc, cls)
                dfo['type'] = dfo['subtype'].apply(
                    lambda s: f"{cls}_{s}" if s >= 0
                              else f"{cls}_noise")
                res.append(dfo)

            df_r = pd.concat(res, ignore_index=True)
            cols_out = ['name', 'height_px', 'wall_angle', 'class',
                        'subtype', 'type', 'probability', 'outlier_score',
                        'mds_1', 'mds_2']
            df_r[cols_out].to_csv('typology_clusters.csv', index=False)
            print(f"\n  Saved: typology_clusters.csv")

            # ── MDS plots ─────────────────────────────────────────────────
            try:
                import matplotlib; matplotlib.use('Agg')
                import matplotlib.pyplot as plt
                NOISE_CLR = "#bbbbbb"; NOISE_EDGE = "#888888"
                for cls in ['open', 'cylindrical', 'closed']:
                    dfc = df_r[df_r['class'] == cls]
                    if not len(dfc):
                        continue
                    if (dfc['mds_1'].nunique() == 1
                            and dfc['mds_2'].nunique() == 1):
                        print(f"  MDS plot skipped for '{cls}' "
                              "(too few profiles)")
                        continue
                    typs = sorted([t for t in dfc['type'].unique()
                                   if 'noise' not in t])
                    cmap = {t: PALETTE[i % len(PALETTE)]
                            for i, t in enumerate(typs)}
                    fig, ax = plt.subplots(figsize=(8, 6))
                    fig.patch.set_facecolor('#fafafa')
                    ax.set_facecolor('#f5f5f5')
                    dn = dfc[dfc['subtype'] == -1]
                    if len(dn):
                        ax.scatter(dn['mds_1'], dn['mds_2'],
                                   c=NOISE_CLR, edgecolors=NOISE_EDGE,
                                   s=45, linewidths=0.6, alpha=0.7,
                                   zorder=2,
                                   label=f"{cls}_noise  (n={len(dn)})")
                    for tp in typs:
                        dft = dfc[dfc['type'] == tp]; clr = cmap[tp]
                        ax.scatter(dft['mds_1'], dft['mds_2'], c=clr,
                                   edgecolors='white', s=65,
                                   linewidths=0.7, alpha=0.9, zorder=3,
                                   label=f"{tp}  (n={len(dft)})")
                        ax.text(dft['mds_1'].mean(), dft['mds_2'].mean(),
                                tp.split('_')[-1], fontsize=9,
                                fontweight='bold', color='white',
                                ha='center', va='center', zorder=5,
                                bbox=dict(boxstyle='round,pad=0.3',
                                          facecolor=clr, edgecolor='none',
                                          alpha=0.85))
                    ax.set_title(
                        f"MDS of DTW distances — {cls.upper()}  "
                        f"({len(dfc)} profiles, {len(typs)} types, "
                        f"{len(dn)} noise)",
                        fontsize=13, fontweight='bold', pad=10)
                    ax.set_xlabel("MDS 1", fontsize=11)
                    ax.set_ylabel("MDS 2", fontsize=11)
                    ax.grid(True, alpha=0.25, linestyle='--')
                    ax.tick_params(labelsize=9)
                    leg = ax.legend(title="Type", title_fontsize=9,
                                    fontsize=8.5, framealpha=0.9,
                                    loc='best', borderpad=0.7)
                    leg.get_frame().set_edgecolor('#cccccc')
                    plt.tight_layout()
                    plt.savefig(f"mds_{cls}.png", dpi=150,
                                bbox_inches='tight')
                    plt.close()
                    print(f"  Saved: mds_{cls}.png")
            except ImportError:
                print("  (matplotlib not available — MDS plots skipped)")

            # ── Overlay plots: rim contours per type ──────────────────────
            try:
                import matplotlib; matplotlib.use('Agg')
                import matplotlib.pyplot as plt
                import math

                print("\n  Generating rim overlay plots...")

                for cls in ['open', 'cylindrical', 'closed']:
                    dfc = df_r[df_r['class'] == cls]
                    if not len(dfc):
                        continue
                    typs = sorted([t for t in dfc['type'].unique()
                                   if 'noise' not in t])
                    if not typs:
                        continue

                    n_types = len(typs)
                    n_cols  = min(n_types, 4)
                    n_rows  = math.ceil(n_types / n_cols)
                    fig, axes = plt.subplots(
                        n_rows, n_cols,
                        figsize=(4.5 * n_cols, 5 * n_rows),
                        squeeze=False)
                    fig.patch.set_facecolor('#fafafa')
                    fig.suptitle(
                        f"Rim overlay — {cls.upper()}  "
                        f"({len(dfc)} profiles, {n_types} types)",
                        fontsize=14, fontweight='bold', y=0.995)

                    for idx, tp in enumerate(typs):
                        ax = axes[idx // n_cols][idx % n_cols]
                        ax.set_facecolor('#f9f9f9')
                        names_tp = dfc.loc[dfc['type'] == tp,
                                           'name'].tolist()
                        clr = PALETTE[idx % len(PALETTE)]

                        # collect normalised rim contours
                        contours_norm = []
                        for nm in names_tp:
                            x, y = load_contour(nm)
                            if x is None:
                                continue
                            pts = np.column_stack([x, y])
                            rim = _truncate_contour_open(pts, RIM_PX)
                            if rim is None:
                                continue
                            # normalise: center x, flip y so rim is on top,
                            # scale height to 1
                            rc = rim.copy()
                            rc[:, 0] -= (rc[:, 0].min() + rc[:, 0].max()) / 2
                            h = rc[:, 1].max() - rc[:, 1].min()
                            if h > 0:
                                rc[:, 0] /= h
                                rc[:, 1] /= h
                            rc[:, 1] = rc[:, 1].max() - rc[:, 1]  # flip
                            # resample for smooth overlay
                            rs = _resample_equidistant(rc, 200)
                            if rs is not None:
                                contours_norm.append(rs)

                        # plot individual profiles
                        for cn in contours_norm:
                            ax.plot(cn[:, 0], cn[:, 1],
                                    color=clr, alpha=0.15,
                                    linewidth=0.8)

                        # plot mean profile
                        if len(contours_norm) >= 2:
                            stack = np.array(contours_norm)
                            mean_c = stack.mean(axis=0)
                            ax.plot(mean_c[:, 0], mean_c[:, 1],
                                    color=clr, alpha=0.95,
                                    linewidth=2.5)

                        ax.set_title(f"{tp}  (n={len(contours_norm)})",
                                     fontsize=10, fontweight='bold')
                        ax.set_aspect('equal')
                        ax.grid(True, alpha=0.15, linestyle='--')
                        ax.tick_params(labelsize=7)

                    # hide unused subplots
                    for idx in range(n_types, n_rows * n_cols):
                        axes[idx // n_cols][idx % n_cols].set_visible(False)

                    plt.tight_layout(rect=[0, 0, 1, 0.97])
                    fname = f"overlay_{cls}.png"
                    plt.savefig(fname, dpi=150, bbox_inches='tight')
                    plt.close()
                    print(f"  Saved: {fname}  ({n_types} types)")

            except ImportError:
                print("  (matplotlib not available — overlay plots skipped)")

            # ── summary ───────────────────────────────────────────────────
            nt  = len(df_r)
            nn  = (df_r['subtype'] == -1).sum()
            nty = df_r[df_r['subtype'] >= 0]['type'].nunique()
            lines = [
                "=" * 60, "TYPOLOGY SUMMARY", "=" * 60,
                f"Profiles analysed : {nt}",
                f"Types found       : {nty}",
                f"Noise             : {nn} ({nn/nt*100:.1f}%)",
                f"Assigned          : {nt-nn} ({(nt-nn)/nt*100:.1f}%)",
                "",
            ]
            for cls in ['open', 'cylindrical', 'closed']:
                dfc = df_r[df_r['class'] == cls]
                if not len(dfc):
                    continue
                lines += [
                    "─" * 60,
                    f"  CLASS: {cls.upper()} — {len(dfc)} profiles  "
                    f"(mean angle {dfc['wall_angle'].mean():+.1f}°)",
                    f"  {'Type':<22}|{'N':>5}|{'Prob.':>7}|"
                    f"{'Mean angle':>11}|{'Mean h.':>9}",
                    f"  {'─'*22}┼{'─'*5}┼{'─'*7}┼{'─'*11}┼{'─'*9}",
                ]
                for tp in sorted(dfc['type'].unique()):
                    dft = dfc[dfc['type'] == tp]
                    lines.append(
                        f"  {tp:<22}|{len(dft):>5}|"
                        f"{dft['probability'].mean():>7.3f}|"
                        f"{dft['wall_angle'].mean():>+9.1f}° |"
                        f"{dft['height_px'].mean():>7.0f}px")

            lines += [
                "", "PARAMETERS:",
                f"  Angle threshold      : ±{SOGLIA_ANG}°",
                f"  Rim depth            : {RIM_PX}px",
                f"  Resample points      : {N_RESAMPLE}",
                f"  DTW window           : {int(DTW_WIN*100)}%",
                f"  HDBSCAN min_size     : {HDB_MCS}",
                f"  HDBSCAN min_samples  : {HDB_MS}",
                f"  HDBSCAN selection    : {HDB_SEL}",
            ]
            txt = "\n".join(lines)
            with open('typology_summary.txt', 'w', encoding='utf-8') as f:
                f.write(txt)
            print(f"  Saved: typology_summary.txt\n")
            print(txt)

        finally:
            os.chdir(old_dir); sys.stdout = old_out


# ─────────────────────────────────────────────────────────────────────────────
# STEP 4 — Type catalogue  (one PDF per type)
# ─────────────────────────────────────────────────────────────────────────────

class PannelloStep4(PannelloStep):

    def __init__(self, parent, **kw):
        super().__init__(parent,
            titolo="STEP 4  —  Type catalogue  (one PDF per type)",
            output_files="Output:  type_<n>.pdf  (one file per type)",
            **kw)

    def _build_params(self):
        frm = ttk.Frame(self)
        frm.pack(fill="x", pady=(0, 4))

        ttk.Label(frm, text="Page size:").grid(
            row=0, column=0, sticky="w", padx=(0, 6), pady=2)
        self._pagesize = tk.StringVar(value="A4")
        ttk.Combobox(frm, textvariable=self._pagesize,
                     values=["A4", "A3", "Letter"], width=7,
                     state="readonly").grid(row=0, column=1,
                     sticky="w", pady=2)

        ttk.Label(frm, text="Margin (mm):").grid(
            row=0, column=2, sticky="w", padx=(20, 6), pady=2)
        self._margin = tk.IntVar(value=15)
        ttk.Spinbox(frm, from_=5, to=40, increment=1,
                    textvariable=self._margin, width=5).grid(
            row=0, column=3, sticky="w", pady=2)

        ttk.Label(frm, text="Gap between images (mm):").grid(
            row=0, column=4, sticky="w", padx=(20, 6), pady=2)
        self._gap = tk.IntVar(value=6)
        ttk.Spinbox(frm, from_=2, to=20, increment=1,
                    textvariable=self._gap, width=5).grid(
            row=0, column=5, sticky="w", pady=2)

        ttk.Label(frm, text="Source DPI:").grid(
            row=1, column=0, sticky="w", padx=(0, 6), pady=2)
        self._src_dpi = tk.IntVar(value=300)
        ttk.Spinbox(frm, from_=72, to=1200, increment=50,
                    textvariable=self._src_dpi, width=6).grid(
            row=1, column=1, sticky="w", pady=2)
        ttk.Label(frm,
                  text="Resolution at which images were scanned "
                       "(e.g. 300 or 600 DPI).",
                  foreground="#777777",
                  font=("TkDefaultFont", 8)).grid(
            row=1, column=2, columnspan=4, sticky="w",
            padx=(4, 0), pady=2)

        ttk.Label(frm, text="Drawing scale:").grid(
            row=2, column=0, sticky="w", padx=(0, 6), pady=2)
        self._scale = tk.StringVar(value="1:2")
        ttk.Combobox(frm, textvariable=self._scale,
                     values=["1:1", "1:2", "1:3", "1:4",
                             "1:5", "1:8", "1:10"],
                     width=7, state="readonly").grid(
            row=2, column=1, sticky="w", pady=2)
        ttk.Label(frm,
                  text="Archaeological drawing scale applied to "
                       "every image uniformly.",
                  foreground="#777777",
                  font=("TkDefaultFont", 8)).grid(
            row=2, column=2, columnspan=4, sticky="w",
            padx=(4, 0), pady=2)

    def get_params(self):
        return {
            "pagesize":  self._pagesize.get(),
            "margin_mm": int(self._margin.get()),
            "gap_mm":    int(self._gap.get()),
            "src_dpi":   int(self._src_dpi.get()),
            "scale":     self._scale.get(),
        }

    def _esegui(self, cartella, params):
        old_dir, old_out = os.getcwd(), sys.stdout
        try:
            os.chdir(cartella); sys.stdout = StdoutCapture(self)
            import pandas as pd
            from pathlib import Path as P

            MARGIN_MM = params["margin_mm"]
            GAP_MM    = params["gap_mm"]
            SRC_DPI   = params["src_dpi"]
            SCALE_N   = int(params["scale"].split(":")[1])
            MM        = 2.8346456
            MARGIN    = MARGIN_MM * MM
            GAP       = GAP_MM    * MM
            PT_PER_PX = (25.4 / SRC_DPI) * MM / SCALE_N

            PAGE_SIZES = {
                "A4":     (595.28, 841.89),
                "A3":     (841.89, 1190.55),
                "Letter": (612.0,  792.0),
            }
            PAGE_W, PAGE_H = PAGE_SIZES.get(
                params["pagesize"], PAGE_SIZES["A4"])
            CONTENT_W = PAGE_W - 2 * MARGIN

            TITLE_FONT = 16
            TITLE_H    = TITLE_FONT + 14.0
            NAME_FONT  = 8
            NAME_H     = NAME_FONT + 4.0

            try:
                from reportlab.pdfgen import canvas as rl_canvas
                from reportlab.lib.utils import ImageReader
            except ImportError:
                raise ImportError(
                    "reportlab not found -- pip install reportlab")

            # ── load CSV ──────────────────────────────────────────────────
            print("Loading typology_clusters.csv ...")
            df_clust = pd.read_csv("typology_clusters.csv")

            all_types = sorted([t for t in df_clust["type"].unique()
                                 if "noise" not in str(t)])
            print(f"\nTypes to render: {len(all_types)}")

            # ── helper: find image ────────────────────────────────────────
            IMG_EXTS = [".jpg", ".jpeg", ".png", ".tif", ".tiff",
                        ".JPG", ".JPEG", ".PNG", ".TIF", ".TIFF"]

            def find_image(name):
                for ext in IMG_EXTS:
                    fp = P(name + ext)
                    if fp.exists():
                        return fp
                return None

            # ── one PDF per type ──────────────────────────────────────────
            n_pdfs = 0
            for tp in all_types:
                names = df_clust.loc[
                    df_clust["type"] == tp, "name"].tolist()

                pairs = []
                for name in names:
                    img = find_image(name)
                    if img is None:
                        print(f"  ⚠ {name}: image not found -- skipped")
                    else:
                        pairs.append((name, img))

                if not pairs:
                    print(f"  {tp}: no images found -- PDF skipped")
                    continue

                safe_tp = tp.replace("/", "_").replace("\\", "_")
                out_pdf = f"type_{safe_tp}.pdf"

                c = rl_canvas.Canvas(out_pdf, pagesize=(PAGE_W, PAGE_H))
                cursor_y = PAGE_H - MARGIN

                # title
                c.setFont("Helvetica-Bold", TITLE_FONT)
                c.setFillColorRGB(0.08, 0.08, 0.08)
                c.drawString(MARGIN, cursor_y - TITLE_FONT, tp)
                c.setLineWidth(0.8)
                c.setStrokeColorRGB(0.45, 0.45, 0.45)
                c.line(MARGIN, cursor_y - TITLE_FONT - 4,
                       MARGIN + CONTENT_W, cursor_y - TITLE_FONT - 4)
                cursor_y -= TITLE_H

                # info line
                c.setFont("Helvetica", 9)
                c.setFillColorRGB(0.45, 0.45, 0.45)
                info = (f"Profiles: {len(pairs)}    "
                        f"Scale 1:{SCALE_N}  "
                        f"(source {SRC_DPI} DPI)")
                c.drawString(MARGIN, cursor_y, info)
                cursor_y -= 14 + GAP

                # pre-scan images
                img_readers = {}
                for name, img_path in pairs:
                    ir = ImageReader(str(img_path))
                    img_readers[(name, str(img_path))] = ir
                    iw, _ = ir.getSize()
                    draw_w_check = float(iw) * PT_PER_PX
                    if draw_w_check > CONTENT_W:
                        overflow_mm = round(
                            (draw_w_check - CONTENT_W) / MM, 1)
                        print(
                            f"  ⚠ {name}: {iw}px wide = "
                            f"{iw * 25.4 / SRC_DPI / SCALE_N:.1f} mm "
                            f"at 1:{SCALE_N} (exceeds page by "
                            f"{overflow_mm} mm) -- consider a "
                            f"larger scale denominator")

                # images
                for name, img_path in pairs:
                    ir     = img_readers[(name, str(img_path))]
                    iw, ih = ir.getSize()
                    draw_w = float(iw) * PT_PER_PX
                    draw_h = float(ih) * PT_PER_PX
                    needed = draw_h + NAME_H + GAP

                    if needed > cursor_y - MARGIN:
                        c.showPage()
                        cursor_y = PAGE_H - MARGIN

                    img_y = cursor_y - draw_h
                    c.drawImage(str(img_path),
                                MARGIN, img_y,
                                width=draw_w, height=draw_h,
                                preserveAspectRatio=True, mask="auto")

                    c.setFont("Helvetica", NAME_FONT)
                    c.setFillColorRGB(0.35, 0.35, 0.35)
                    c.drawString(MARGIN, img_y - NAME_H + 2, name)

                    cursor_y = img_y - NAME_H - GAP

                c.save()
                print(f"  Saved: {out_pdf}  ({len(pairs)} images)")
                n_pdfs += 1

            print(f"\n{'='*50}")
            print(f"DONE — {n_pdfs} PDFs generated")

        finally:
            os.chdir(old_dir); sys.stdout = old_out


# ─────────────────────────────────────────────────────────────────────────────
# MAIN APPLICATION
# ─────────────────────────────────────────────────────────────────────────────

class App(tk.Tk):

    def __init__(self):
        super().__init__()
        self.title("Ceramic Profile Pipeline  "
                   "(Turning Function + DTW)")
        self.configure(bg=BG_APP)
        self.resizable(True, True)
        self.minsize(960, 800)
        self.geometry("1100x860")

        self.shared_min_height    = tk.IntVar(value=600)

        self._build_ui()

    def _build_ui(self):
        # ── folder bar ────────────────────────────────────────────────────
        top = ttk.Frame(self, padding=(PAD, PAD, PAD, 4))
        top.pack(fill="x")
        ttk.Label(top, text="Working folder:").pack(side="left")
        self._path_var = tk.StringVar()
        ttk.Entry(top, textvariable=self._path_var, width=62).pack(
            side="left", padx=(6, 4))
        ttk.Button(top, text="Browse…", command=self._sfoglia).pack(
            side="left")
        ttk.Separator(self, orient="horizontal").pack(fill="x", padx=PAD)

        # ── notebook (one tab per step) ───────────────────────────────────
        style = ttk.Style()
        style.configure("Step.TLabelframe.Label",
                        font=("TkDefaultFont", 10, "bold"))
        style.configure("TNotebook.Tab",
                        font=("TkDefaultFont", 9, "bold"),
                        padding=(12, 4))

        nb = ttk.Notebook(self)
        nb.pack(fill="both", expand=True, padx=PAD, pady=(4, PAD))

        tabs = [
            (PannelloStep1, "Step 1 — Contours"),
            (PannelloStep2, "Step 2 — Wall Angle"),
            (PannelloStep3, "Step 3 — Clustering"),
            (PannelloStep4, "Step 4 — Catalogue"),
        ]
        for Cls, label in tabs:
            tab_frame = ttk.Frame(nb, padding=PAD)
            nb.add(tab_frame, text=label)
            Cls(tab_frame, style="Step.TLabelframe").pack(
                fill="both", expand=True)

    def _sfoglia(self):
        folder = filedialog.askdirectory(title="Select working folder")
        if folder:
            self._path_var.set(folder)

    def get_cartella(self):
        return self._path_var.get().strip()


# ─────────────────────────────────────────────────────────────────────────────

if __name__ == "__main__":
    app = App()
    app.mainloop()
