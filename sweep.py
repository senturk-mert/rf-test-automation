"""One compression run: die + case come from the name of the file in RUN that was started (die1_ON.py).

At every frequency: lowest power first, check the switch state, step the power up (each step held HOLD_S, then read),
then back to the lowest power before the frequency moves. Every reading is on disk before the next step.
"""
import csv
import ctypes
import json
import math
import os
import re
import shutil
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path

HERE = Path(__file__).resolve().parent
if Path(sys.prefix).resolve() != HERE / ".venv":
    sys.exit("Wrong Python: click the Python version at the bottom right of VS Code and pick .venv, then Run again.")

import bench
import config as C
import results

COLS = ["f_GHz", "p_set_dBm", "p_read_dBm", "step", "flag", "time"]
TEXT = {
    "REF": "ISS THRU: probes on the ISS thru, same cables and probes as the dies. Reference for every die",
    "THRU": "DIE THRU: probes on the thru of this die, no bias. Becomes the reference for this die",
    "ON": "RF1 ON: probes landed, DC bias set so that RFC-RF1 conducts (insertion loss)",
    "OFF": "RF1 OFF: probes landed, DC bias set so that RFC-RF1 is open (isolation)",
}


class Stop(Exception):
    pass


class Terminal:
    """what a run reports to and waits on. The window (gui.py) has its own version with a STOP button"""

    def wait(self, seconds):
        time.sleep(seconds)

    def say(self, text):
        print(text, flush=True)

    def setting(self, f, p):
        pass

    def point(self, i, n, f, p, pin, pout, change, flag):
        if flag in ("unleveled", "no reference"):
            self.say(f"  [{i + 1}/{n}] {f:3g} GHz  set {p:4g}  "
                     + ("the PSG is at its limit, point not used" if flag == "unleveled" else "no reference here, point not used"))
            return
        self.say(f"  [{i + 1}/{n}] {f:3g} GHz  set {p:4g}  Pin {pin:6.2f}  Pout {pout:7.2f} dBm  compression {change:+6.2f} dB"
                 + ("" if flag == "ok" else "  " + flag))

    def draw(self, folder):
        safe_draw(results.draw_run, folder, self.say)

    def parked(self, off):
        self.say("\nPSG: RF off, 1 GHz, -40 dBm" if off else "\n!! PSG did not confirm RF off: press RF On/Off on the PSG")


def safe_draw(func, where, say):
    """a plot or table that cannot be written (open in Excel) never stops a measurement"""
    try:
        func(where)
    except Exception as exc:
        say(f"  not drawn ({exc}). The raw data is safe")


def keep_awake(on):
    ctypes.windll.kernel32.SetThreadExecutionState(0x80000001 if on else 0x80000000)


def freqs():
    n = math.floor((C.F_STOP - C.F_START) / C.F_STEP + 1e-9) + 1
    grid = [round(C.F_START + i * C.F_STEP, 6) for i in range(n)]
    return [f for f in grid if f <= C.BENCH_FMAX], [f for f in grid if f > C.BENCH_FMAX]


def powers():
    return [p for p in C.P_STEPS if p <= C.P_CAP] + list(range(C.P_STEPS[-1] + 1, math.floor(C.P_CAP) + 1))


def data_folder():
    """the folder last used in the window, so the RUN files save to the same place"""
    try:
        return Path(json.loads((HERE / "gui_settings.json").read_text(encoding="utf-8"))["data"])
    except (OSError, ValueError, KeyError):
        return HERE / "data"


def matching_ref(data, die, case):
    """what a run is corrected with: the die's own thru or the ISS thru, whichever is newer (cables may have moved since)"""
    if case == "REF":
        return None
    kinds = [("REF", "REF")] + ([(die, "THRU")] if case != "THRU" else [])
    refs = [r for r in (results.latest_ref(data, *k, freqs()[0], max(powers())) for k in kinds) if r]
    return max(refs, key=lambda r: r["meta"]["start"], default=None)


def ref_text(ref, die, case):
    if case == "REF":
        return "This run becomes the reference for every die"
    text = (f"Corrected with the {'ISS thru' if ref['name'].startswith('REF/') else 'thru of ' + die}, {ref['meta']['start'][:16]}"
            if ref else "No thru for these settings yet: the numbers will include cables and probes")
    return text if case != "THRU" else f"This run becomes the reference for {die}"


def hold(case):
    return min(C.HOLD_S, C.HOLD_THRU_S) if case in ("REF", "THRU") else C.HOLD_S


def minutes(case):
    return len(freqs()[0]) * (len(powers()) * (hold(case) + 2) + 3) / 60


def check_config():
    top = max(powers())
    for case in ("REF", "THRU", "ON"):
        if top - C.ATT[case] > -10:
            sys.exit(f"P_CAP {C.P_CAP} dBm with {C.ATT[case]} dB attenuation puts more than -10 dBm on the PSA mixer: "
                     "raise ATT in config.py. Nothing was sent.")
    if C.ATT["OFF"] < 10 or powers() != sorted(set(powers())):
        sys.exit("config.py: ATT['OFF'] must be 10 dB or more and the powers must go up. Nothing was sent.")


def run_case(die, case, psg, psa, data, ui=None):
    """returns (folder, None) or (folder, reason it stopped)"""
    ui = ui or Terminal()
    fs, _ = freqs()
    ps = powers()
    ref = matching_ref(data, die, case)
    hold_s = hold(case)
    folder = data / die / f"{case}_{datetime.now():%Y%m%d_%H%M%S}"
    folder.mkdir(parents=True)
    split = C.STATE_SPLIT_DB if ref else C.STATE_SPLIT_NOREF_DB
    meta = {"die": die, "case": case, "start": f"{datetime.now():%Y-%m-%d %H:%M:%S}", "psg": psg.idn, "psa": psa.idn,
            "hold_s": hold_s, "p_cap_dBm": C.P_CAP, "att_dB": C.ATT[case], "rbw_Hz": C.RBW, "span_Hz": C.SPAN,
            "in_share": C.IN_SHARE, "ref": ref["name"] if ref else "none"}
    reason = "stopped by hand"
    keep_awake(True)                        # a sleeping laptop would leave RF on
    with open(folder / "raw.csv", "w", newline="") as fh:
        for k, v in meta.items():
            fh.write(f"# {k}: {v}\n")
        out = csv.writer(fh)
        out.writerow(COLS)

        def point(f, p, step):
            fx, y = psa.read()
            unl = psg.unleveled()
            tone = abs(fx - f * 1e9) <= C.SPAN / 10 + 5e-6 * f * 1e9   # PSG and PSA references are ~3 ppm apart
            flag = "unleveled" if unl else "ok" if tone else "noise"
            out.writerow([f, p, f"{y:.3f}", step, flag, f"{datetime.now():%H:%M:%S}"])
            fh.flush()
            return y, flag

        try:
            psg.setup()
            psa.setup(case)
            psg.power(ps[0])
            psg.freq(fs[0] * 1e9)
            psg.rf_on()
            for i, f in enumerate(fs):
                psg.power(ps[0])            # always down before the frequency moves
                psg.freq(f * 1e9)
                ui.setting(f, ps[0])
                psa.tune(f * 1e9)
                ui.wait(min(hold_s, 0.5))
                if case != "OFF" and f > 3.05:
                    psa.centre_preselector()
                first = None
                for p in ps:
                    psg.power(p)
                    ui.setting(f, p)
                    ui.wait(hold_s)
                    y, flag = point(f, p, "up")
                    at = results.pin_at(ref, C.IN_SHARE, f, p)
                    pin, base = at or (p, p)
                    if first is None:
                        first = y
                        s21 = first_s21 = y - base
                        if (s21 < split) if case != "OFF" else (s21 > split):
                            raise Stop(f"{f} GHz at {p} dBm reads {s21:.1f} dB, which does not look like {case}. "
                                       "Check the landing and the DC bias")
                    ui.point(i, len(fs), f, p, pin, pin + y - base, y - base - first_s21,
                             "no reference" if flag == "ok" and not at else flag)
                    ui.wait(0)              # STOP pressed while the PSA was reading
                    if flag == "unleveled":
                        break               # the source is at its end here
                psg.power(ps[0])
                ui.setting(f, ps[0])
                ui.draw(folder)
            reason = None
        except Stop as exc:
            reason = str(exc)
        except KeyboardInterrupt:
            pass
        except Exception as exc:
            reason = f"{type(exc).__name__}: {exc}"
        finally:
            off = False
            for _ in range(3):              # a Ctrl+C in the middle of a GPIB query can spoil the first try
                try:
                    off = psg.park()
                except BaseException:
                    continue
                if off:
                    break
            ui.parked(off)
            keep_awake(False)
            fh.write(f"# end: {datetime.now():%Y-%m-%d %H:%M:%S}\n# complete: {'yes' if reason is None else 'no, ' + reason}\n")
    ui.draw(folder)
    return folder, reason


def finish(die, case, folder, reason, data, say=print):
    top = results.headline(folder)
    safe_draw(results.draw_pin_pout, folder, say)
    with open(data / "RUN_LOG.md", "a", encoding="utf-8") as fh:
        fh.write(f"- {datetime.now():%d %b %Y %H:%M}, {die} {case}, `{folder.name}`: "
                 f"{'complete' if reason is None else 'stopped: ' + reason}. {top}\n")
    if case in ("ON", "OFF"):
        safe_draw(results.draw_summary, data, say)
    say(f"{'Done' if reason is None else 'STOPPED: ' + reason}\n{top}\nSaved in {folder}")


def show(path):
    code = shutil.which("code")
    if code and path.exists():
        subprocess.run([code, "-r", str(path)], check=False)


def main(started_file):
    m = re.fullmatch(r"(?!1_REF)(.+)_(THRU|ON|OFF)", Path(started_file).stem)
    die, case = m.groups() if m else ("REF", "REF")
    check_config()
    data = data_folder()
    fs, skipped = freqs()
    ps = powers()
    print(f"\n{die}  {TEXT[case]}\n")
    print(f"  {fs[0]} to {fs[-1]} GHz in {C.F_STEP} GHz steps ({len(fs)} points)"
          + (f". {skipped[0]} to {skipped[-1]} GHz skipped: above the PSG and PSA" if skipped else ""))
    print(f"  {', '.join(map(str, ps))} dBm, {hold(case)} s each, up to {C.P_CAP} dBm or where the PSG runs out")
    print(f"  data goes to {data}")
    print(f"  up to {minutes(case):.0f} min")
    print(f"  {ref_text(matching_ref(data, die, case), die, case)}")
    psg, psa = bench.Psg(), bench.Psa()
    for inst in (psg, psa):
        inst.errors()
    print(f"  PSG {psg.state()}\n  PSA {psa.state()}\n")
    try:
        input("Enter = RF on and start.  Ctrl+C = stop, now or any time during the run (RF goes off). ")
    except (KeyboardInterrupt, EOFError):
        sys.exit("\nNot started, nothing was set.")
    print()
    folder, reason = run_case(die, case, psg, psa, data)
    for name, inst in (("PSG", psg), ("PSA", psa)):
        try:
            for e in inst.errors():
                print(f"{name} error queue: {e}")
        except Exception:
            pass
    finish(die, case, folder, reason, data)
    if os.environ.get("TERM_PROGRAM") == "vscode":
        show(folder / "pin_pout.png")


def check_link():
    """queries only, nothing is set"""
    for name, inst in (("PSG", bench.Psg()), ("PSA", bench.Psa())):
        print(f"{name}: {inst.idn}\n     {inst.state()}")
        for e in inst.errors():
            print(f"     old error: {e}")
    print("Both instruments answer.")


def demo():
    """made-up instruments, no hold time, results in data_demo"""
    C.HOLD_S = 0
    data = HERE / "data_demo"
    for die, case in (("REF", "REF"), ("DEMO", "THRU"), ("DEMO", "ON"), ("DEMO", "OFF")):
        fake = bench.Fake()
        folder, reason = run_case(die, case, fake, fake, data)
        finish(die, case, folder, reason, data)
        if case == "ON" and os.environ.get("TERM_PROGRAM") == "vscode":
            show(folder / "pin_pout.png")
