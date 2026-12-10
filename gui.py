"""Window for the compression sweep. Start it with the Run button here or by double-clicking START_GUI.bat.

The sweep runs in its own thread, so STOP always reacts. STOP ends the hold at once, lets a PSA reading that is under way
finish (about 2 s), then RF goes off. With nothing running, STOP just tells the PSG to switch RF off.
"""
import json
import os
import queue
import re
import subprocess
import sys
import threading
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox, ttk

HERE = Path(__file__).resolve().parent
if __name__ == "__main__" and Path(sys.executable).name.lower() == "python.exe":
    # started from a terminal: open the window on its own, so closing the terminal or VS Code cannot kill a run
    subprocess.Popen([str(HERE / ".venv" / "Scripts" / "pythonw.exe"), str(Path(__file__).resolve())], cwd=HERE,
                     creationflags=subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP,
                     stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    sys.exit("The window is opening. This terminal can be closed.")

import bench
import config as C
import im3
import results
import sweep
from matplotlib.backends.backend_tkagg import FigureCanvasTkAgg
from matplotlib.figure import Figure

SETTINGS = HERE / "gui_settings.json"
HARD_CAP = C.P_CAP      # config.py sets the limit, the window can only go lower
CASES = {"REF": "ISS thru (for all dies)", "THRU": "Die thru (for this die)", "ON": "RF1 on (insertion loss)", "OFF": "RF1 off (isolation)"}
ASK = {"REF": "Probes on the ISS thru?", "THRU": "Probes on the thru of this die?", "ON": "Probes landed and DC bias set for RF1 ON?",
       "OFF": "Probes landed and DC bias set for RF1 OFF?"}
RED, GREEN, GREY = "#c62828", "#2e7d32", "#616161"


class WindowLink(sweep.Terminal):
    """called from the sweep thread: everything for the screen goes through the queue"""

    def __init__(self, q, stop):
        self.q, self.stop = q, stop

    def wait(self, seconds):
        if self.stop.wait(seconds):
            raise KeyboardInterrupt

    def say(self, text):
        self.q.put(("say", text))

    def setting(self, f, p):
        self.q.put(("setting", f, p))

    def point(self, i, n, f, p, pin, pout, change, flag):
        super().point(i, n, f, p, pin, pout, change, flag)
        self.q.put(("point", i, n, f, pin, pout, change, flag))

    def im3_point(self, i, n, f, p, pin, pout, dbc, flag):
        self.say(im3.line(i, n, f, p, pin, pout, dbc, flag))
        self.q.put(("point3", i, n, f, pin, None if dbc is None or flag != "ok" else pout + dbc, dbc, flag))

    def draw(self, folder):
        self.q.put(("draw", folder))

    def parked(self, off):
        self.q.put(("parked", off))


class App(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title("Switch compression sweep")
        self.geometry("1180x760")
        self.minsize(1000, 680)
        self.q, self.stop, self.worker = queue.Queue(), threading.Event(), None
        self.closing, self.last, self.curves, self.now = False, None, {}, 0.0
        self.mode, self.seen = "P1dB", {}
        self.axis_names = ("Pin (dBm)", "Pout (dBm)")
        try:
            saved = json.loads(SETTINGS.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            saved = {}
        dies = sorted({p.stem.rsplit("_", 1)[0] for p in (HERE / "RUN").glob("*_O*.py")})
        self.die = tk.StringVar(value=saved.get("die", dies[0] if dies else ""))
        self.case = tk.StringVar(value=saved.get("case", "REF"))
        self.data = tk.StringVar(value=str(sweep.data_folder()))
        self.demo = tk.BooleanVar(value=False)
        self.two_tone = tk.BooleanVar(value=bool(saved.get("im3", False)))
        self.num = {k: tk.StringVar(value=f"{v:g}") for k, v in
                    (("F_START", C.F_START), ("F_STOP", min(C.F_STOP, C.BENCH_FMAX)), ("F_STEP", C.F_STEP),
                     ("P_CAP", C.P_CAP), ("HOLD_S", C.HOLD_S), ("TONE_SPACING_MHZ", C.TONE_SPACING_MHZ))}
        self.build(dies)
        self.protocol("WM_DELETE_WINDOW", self.close)
        self.bind("<Escape>", lambda e: self.press_stop())
        for v in (self.data, self.demo, self.die, self.case, self.two_tone, *self.num.values()):
            v.trace_add("write", lambda *a: self.show_ref())
        self.show_ref()
        self.after(100, self.pump)

    # ------------------------------------------------------------ layout

    def build(self, dies):
        left = ttk.Frame(self, padding=12)
        left.pack(side="left", fill="y")
        right = ttk.Frame(self, padding=(0, 12, 12, 12))
        right.pack(side="left", fill="both", expand=True)
        self.inputs = []

        def keep(w):
            self.inputs.append(w)
            return w

        box = ttk.LabelFrame(left, text="Experiment", padding=8)
        box.pack(fill="x")
        first = box
        row = ttk.Frame(box)
        row.pack(fill="x")
        ttk.Label(row, text="Die").pack(side="left")
        keep(ttk.Combobox(row, textvariable=self.die, values=dies, width=18)).pack(side="right")
        for k, text in CASES.items():
            keep(ttk.Radiobutton(box, text=text, value=k, variable=self.case)).pack(anchor="w", pady=2)
        keep(ttk.Checkbutton(box, text="Two tones, IM3 (E8267D)", variable=self.two_tone)).pack(anchor="w", pady=(6, 0))
        self.ref_label = ttk.Label(box, foreground=GREY, wraplength=270)
        self.ref_label.pack(anchor="w", pady=(4, 0))

        box = ttk.LabelFrame(left, text="Sweep", padding=8)
        box.pack(fill="x", pady=10)
        for r, (k, text) in enumerate((("F_START", "Start (GHz)"), ("F_STOP", f"Stop (GHz, max {C.BENCH_FMAX})"),
                                       ("F_STEP", "Step (GHz)"), ("P_CAP", f"Highest power (dBm, max {HARD_CAP})"),
                                       ("HOLD_S", f"Hold per power (s, thrus {C.HOLD_THRU_S:g})"),
                                       ("TONE_SPACING_MHZ", "Tone spacing (MHz, IM3)"))):
            ttk.Label(box, text=text).grid(row=r, column=0, sticky="w", pady=2)
            keep(ttk.Entry(box, textvariable=self.num[k], width=7, justify="right")).grid(row=r, column=1, sticky="e")
        box.columnconfigure(0, weight=1)

        box = ttk.LabelFrame(left, text="Where to keep the data", padding=8)
        box.pack(fill="x")
        keep(ttk.Entry(box, textvariable=self.data, width=44)).pack(fill="x")
        row = ttk.Frame(box)
        row.pack(fill="x", pady=(6, 0))
        keep(ttk.Button(row, text="Choose...", command=self.choose)).pack(side="left")
        ttk.Button(row, text="Open folder", command=lambda: self.open(self.folder())).pack(side="left", padx=6)

        row = ttk.Frame(left)
        row.pack(fill="x", pady=10)
        keep(ttk.Button(row, text="Check instruments", command=self.check)).pack(side="left")
        keep(ttk.Checkbutton(row, text="Demo, no instruments", variable=self.demo)).pack(side="right")

        self.start_button = tk.Button(left, text="START", command=self.press_start, bg=GREEN, fg="white",
                                      disabledforeground="#a5d6a7",
                                      font=("Segoe UI", 15, "bold"), relief="flat", height=1)
        # START and STOP are given their place first, so a short window cuts the boxes above them, never STOP
        stop = tk.Button(left, text="STOP  (Esc)", command=self.press_stop, bg=RED, fg="white", activebackground="#8e0000",
                         activeforeground="white", font=("Segoe UI", 22, "bold"), relief="flat", height=2)
        stop.pack(side="bottom", fill="x", pady=10, before=first)
        self.start_button.pack(side="bottom", fill="x", before=first)

        top = ttk.Frame(right)
        top.pack(fill="x")
        self.rf = tk.Label(top, text="Idle", bg=GREY, fg="white", font=("Segoe UI", 15, "bold"), padx=14, pady=6)
        self.rf.pack(side="left")
        self.progress_text = ttk.Label(top, text="")
        self.progress_text.pack(side="right")
        self.bar = ttk.Progressbar(right, maximum=1.0)
        self.bar.pack(fill="x", pady=8)
        fig = Figure(figsize=(7, 4), dpi=100, layout="constrained")
        self.ax = fig.add_subplot()
        self.canvas = FigureCanvasTkAgg(fig, right)
        self.canvas.get_tk_widget().pack(fill="both", expand=True)
        row = ttk.Frame(right)
        row.pack(fill="x", pady=6)
        ttk.Button(row, text="Pin-Pout, each frequency", command=lambda: self.open(self.pic("pin_pout.png", "im3.png"))).pack(side="left")
        ttk.Button(row, text="Last run in one picture", command=lambda: self.open(self.pic("compression.png", "im3_overview.png"))).pack(side="left", padx=(6, 0))
        ttk.Button(row, text="All dies", command=lambda: self.open(self.folder() / "summary.png")).pack(side="left", padx=6)
        self.log = tk.Text(right, height=10, font=("Consolas", 10), state="disabled", wrap="word", relief="solid", bd=1)
        self.log.pack(fill="x")
        self.draw_live()

    # ------------------------------------------------------------ small things

    def folder(self):
        return HERE / "data_demo" if self.demo.get() else Path(self.data.get().strip())

    def say(self, text):
        self.log.config(state="normal")
        self.log.insert("end", text.strip("\n") + "\n")
        self.log.config(state="disabled")
        self.log.see("end")

    def choose(self):
        d = filedialog.askdirectory(initialdir=self.data.get(), title="Where to keep the data")
        if d:
            self.data.set(str(Path(d)))

    def open(self, path):
        if path and Path(path).exists():
            os.startfile(path)
        else:
            messagebox.showinfo("Nothing there yet", "There is no data for this yet.")

    def pic(self, *names):
        """the first of these pictures that the last run has"""
        for name in names:
            if self.last and (self.last / name).exists():
                return self.last / name
        return None

    def apply_fields(self):
        """numbers from the window into config, only while nothing runs"""
        try:
            v = {k: float(s.get().replace(",", ".")) for k, s in self.num.items()}
        except ValueError:
            raise ValueError("The sweep settings must be numbers.") from None
        if not (0.001 <= v["F_START"] <= v["F_STOP"] <= C.BENCH_FMAX and 0.001 <= v["F_STEP"] <= 1000):
            raise ValueError(f"Frequencies must go up and stay at or below {C.BENCH_FMAX} GHz.")
        if not C.P_STEPS[0] <= v["P_CAP"] <= HARD_CAP:
            raise ValueError(f"Highest power must be between {C.P_STEPS[0]} and {HARD_CAP} dBm. The limit is P_CAP in config.py.")
        if not 0 <= v["HOLD_S"] <= 600:
            raise ValueError("Hold must be between 0 and 600 s.")
        if not 2 * C.SPAN / 1e6 <= v["TONE_SPACING_MHZ"] <= 20:
            raise ValueError(f"Tone spacing must be between {2 * C.SPAN / 1e6:g} and 20 MHz.")
        for k, n in v.items():
            setattr(C, k, int(n) if n == int(n) else n)

    def die_name(self):
        return "REF" if self.case.get() == "REF" else self.die.get().strip()

    def show_ref(self):
        if self.busy():
            return
        ref, die, case = None, self.die_name(), self.case.get()
        mod = im3 if self.two_tone.get() else sweep
        try:
            self.apply_fields()
            ref = mod.matching_ref(self.folder(), die, case)
        except Exception:
            pass
        self.ref_label.config(text=mod.ref_text(ref, die, case))

    def show_rf(self, text, colour):
        self.rf.config(text=text, bg=colour)

    def draw_live(self):
        ax = self.ax
        ax.clear()
        for k, (f, pts) in enumerate(self.curves.items()):
            now = k == len(self.curves) - 1
            ax.plot(*zip(*pts), "-o", color="#257de0" if now else "0.75", lw=2 if now else 1, ms=5 if now else 2.5,
                    label=f"{f:g} GHz (now)" if now else "earlier frequencies" if k == 0 else None)
        if self.curves:
            (x0, y0), x1 = pts[0], pts[-1][0]
            slope, name, now = ((3, "3:1", f"IM3 {self.now:.1f} dBc") if self.mode == "IM3" else
                                (1, "linear", f"compression {self.now:+.2f} dB"))
            ax.plot([x0, x1], [y0, y0 + slope * (x1 - x0)], "--", color="k", lw=1, label=name)
            ax.text(0.98, 0.04, now, transform=ax.transAxes, ha="right", fontsize=15)
            ax.legend(loc="upper left")
        ax.set_xlabel(self.axis_names[0])
        ax.set_ylabel(self.axis_names[1])
        self.canvas.draw_idle()

    def busy(self):
        return self.worker is not None and self.worker.is_alive()

    def launch(self, job):
        """run job in the background with the inputs locked"""
        self.stop.clear()
        for w in self.inputs + [self.start_button]:
            w.config(state="disabled")

        def body():
            try:
                job()
            except SystemExit as exc:       # bench.py: instrument missing or wrong
                self.q.put(("problem", str(exc).strip(), "NOT CONNECTED"))
            except BaseException as exc:
                self.q.put(("problem", f"{type(exc).__name__}: {exc}", "CHECK THE PSG"))
            finally:
                self.q.put(("free",))
        self.worker = threading.Thread(target=body)
        self.worker.start()

    # ------------------------------------------------------------ buttons

    def check(self):
        source = ("E8267D", bench.Vsg) if self.two_tone.get() else ("PSG", bench.Psg)

        def job():
            for name, cls in (source, ("PSA", bench.Psa)):
                inst = cls()
                self.q.put(("say", f"{name}: {inst.idn}, {inst.state()}"))
        self.say("Checking, nothing is set")
        self.launch(job)

    def press_start(self):
        if self.busy():
            return
        case, demo, data, two = self.case.get(), self.demo.get(), self.folder(), self.two_tone.get()
        die = self.die_name()
        mod = im3 if two else sweep
        try:
            if not re.fullmatch(r"[\w-]+", die) or (case != "REF" and die.upper() == "REF"):
                raise ValueError("Give the die a name with letters, numbers, - or _ only.")
            if two and case == "OFF":
                raise ValueError("IM3 is measured on the ISS thru, a die thru or RF1 on.")
            self.apply_fields()
            mod.check_config()
            if not mod.freqs()[0]:
                raise ValueError(f"No frequency left: the E8267D stops at {C.VSG_FMAX} GHz.")
            data.mkdir(parents=True, exist_ok=True)
        except (ValueError, OSError, SystemExit) as exc:
            messagebox.showerror("Not started", str(exc))
            return
        fs, ps = mod.freqs()[0], sweep.powers()
        self.per_f = mod.minutes(case) * 60 / len(fs)
        source = (f"Two tones {C.TONE_SPACING_MHZ:g} MHz apart from the E8267D (GPIB {C.VSG}), "
                  f"which stops at {C.VSG_FMAX:g} GHz.\n") if two else ""
        if demo:
            C.HOLD_S, self.per_f = 0.05, len(ps) * 0.05
        elif not messagebox.askokcancel(
                "RF goes on", f"{'' if case == 'REF' else die + ': '}{ASK[case]}\n\n{source}{fs[0]:g} to {fs[-1]:g} GHz, up to {max(ps)} dBm, "
                f"about {len(fs) * self.per_f / 60:.0f} min.\n" + self.ref_label["text"] + ".\n"
                + "\nOK turns RF on.", default="cancel"):
            return
        try:
            SETTINGS.write_text(json.dumps({"die": self.die.get(), "case": case, "data": self.data.get(), "im3": two}, indent=1), encoding="utf-8")
        except OSError:
            pass
        self.curves, self.n_powers, self.seen, self.mode = {}, len(ps), {}, "IM3" if two else "P1dB"
        ref = mod.matching_ref(data, die, case)
        self.axis_names = results.labels({"ref": ref["name"] if ref else "none"})
        if two:
            self.axis_names = (im3.labels({"ref": ref["name"] if ref else "none"})[0],
                               "IM3 out at the die (dBm)" if ref else "IM3 at the PSA (dBm)")
        self.bar["value"] = 0
        self.draw_live()
        self.say(f"\n{die if case != 'REF' else ''} {CASES[case]}{', IM3' if two else ''}{', DEMO' if demo else ''}".strip())
        link = WindowLink(self.q, self.stop)

        def job():
            if demo:
                psg = psa = bench.Fake(dut=case)
            else:
                psg, psa = (bench.Vsg() if two else bench.Psg()), bench.Psa()
                psg.errors(), psa.errors()
            if self.stop.is_set():
                return
            folder, reason = (im3.run if two else sweep.run_case)(die, case, psg, psa, data, link)
            self.q.put(("done", die, case, folder, reason, data))
            for name, inst in (("PSG", psg), ("PSA", psa)):
                try:
                    for e in inst.errors():
                        self.q.put(("say", f"{name} error queue: {e}"))
                except Exception as exc:
                    self.q.put(("say", f"{name} error queue not readable ({exc})"))
        self.show_rf("Connecting", GREY)
        self.launch(job)

    def press_stop(self):
        if self.busy():
            self.stop.set()
            self.show_rf("STOPPING", RED)
        elif self.demo.get():
            self.say("Nothing is running")
        else:
            cls, name = (bench.Vsg, "E8267D") if self.two_tone.get() else (bench.Psg, "PSG")

            def job():
                self.q.put(("parked", cls().park()))
            self.say(f"Nothing is running here. Telling the {name} to switch RF off")
            self.launch(job)

    def close(self):
        if self.busy():
            if not messagebox.askokcancel("Still running", "Stop, switch RF off and close?", default="cancel"):
                return
            self.closing = True
            self.stop.set()
            self.show_rf("STOPPING", RED)
        else:
            self.destroy()

    # ------------------------------------------------------------ messages from the sweep thread

    def pump(self):
        redraw = False
        try:
            for _ in range(200):
                m = self.q.get_nowait()
                try:
                    redraw |= bool(self.handle(*m))
                except Exception as exc:
                    self.say(f"  window: {type(exc).__name__}: {exc}")
        except queue.Empty:
            pass
        if redraw:
            self.draw_live()
        if self.closing and not self.busy() and self.q.empty():
            self.destroy()
            return
        self.after(100, self.pump)

    def handle(self, kind, *a):
        if kind == "say":
            self.say(a[0])
        elif kind == "setting" and not self.stop.is_set():
            self.show_rf(f"{'DEMO' if self.demo.get() else 'RF ON'}   {a[0]:g} GHz   {a[1]:g} dBm", RED)
        elif kind == "point":
            i, n, f, pin, pout, change, flag = a
            if flag in ("ok", "noise"):
                self.curves.setdefault(f, []).append((pin, pout))
                self.now = change
            frac = (i + min(len(self.curves.get(f, [])) / self.n_powers, 1)) / n
            self.bar["value"] = frac
            self.progress_text.config(text=f"{i + 1} of {n} frequencies, about {(1 - frac) * n * self.per_f / 60:.0f} min left")
            return True
        elif kind == "point3":
            i, n, f, pin, out, dbc, flag = a
            self.seen[f] = self.seen.get(f, 0) + 1
            if out is not None:
                self.curves.setdefault(f, []).append((pin, out))
                self.now = dbc
            frac = (i + min(self.seen[f] / self.n_powers, 1)) / n
            self.bar["value"] = frac
            self.progress_text.config(text=f"{i + 1} of {n} frequencies, about {(1 - frac) * n * self.per_f / 60:.0f} min left")
            return True
        elif kind == "draw":
            self.last = Path(a[0])
            sweep.safe_draw(im3.draw_run if self.last.name.startswith("IM3_") else results.draw_run, a[0], self.say)
        elif kind == "parked":
            if a[0]:
                self.show_rf("RF off", GREEN)
            else:
                self.show_rf("CHECK THE PSG: RF MAY BE ON", RED)
                self.bell()
                messagebox.showerror("RF may still be on", "The PSG did not confirm RF off.\nPress RF On/Off on the PSG.")
        elif kind == "done":
            die, case, folder, reason, data = a
            (im3.finish if Path(folder).name.startswith("IM3_") else sweep.finish)(die, case, folder, reason, data, self.say)
            self.progress_text.config(text="Done" if reason is None else "Stopped")
            if reason not in (None, "stopped by hand") and not self.closing:
                messagebox.showwarning("The run stopped", reason)
        elif kind == "problem":
            self.show_rf(a[1], RED)
            self.say(a[0])
            if not self.closing:
                messagebox.showerror("Problem", a[0])
        elif kind == "free":
            for w in self.inputs + [self.start_button]:
                w.config(state="normal")
            self.worker.join()
            self.show_ref()
            if self.rf["text"] in ("Connecting", "STOPPING"):
                self.show_rf("Idle", GREY)


if __name__ == "__main__":
    import ctypes
    ctypes.windll.shcore.SetProcessDpiAwareness(1)
    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    lock = k32.CreateMutexW(None, False, "switch_compression_gui")
    if ctypes.get_last_error() == 183:      # two windows would fight over the PSG
        tk.Tk().withdraw()
        messagebox.showinfo("Already open", "The sweep window is already open.")
        sys.exit()
    App().mainloop()
