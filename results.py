"""raw.csv -> compression.csv + compression.png per run, and summary.csv + summary.png over all dies.

S21      = read(die) - read(REF) at the same frequency and source power (without a REF: read - source power)
Pin      = power into the die = read(REF) + the part of the path loss behind the die (estimate, IN_SHARE in config.py)
Pout     = Pin + S21 = power out of the die (without a REF: Pin = source power, Pout = PSA reading)
change   = S21 - small-signal S21 (median of the points up to 0 dBm source power)
P1dB     = Pin where the change reaches 1 dB and stays above it
"""
import csv
import statistics as st
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.colors import LinearSegmentedColormap, Normalize

import config as C

plt.rcParams.update({"font.family": "Times New Roman", "font.size": 12, "axes.grid": True, "grid.color": "0.88",
                     "grid.linewidth": 0.6, "axes.axisbelow": True})
BLUES = LinearSegmentedColormap.from_list("f", ["#84b9f3", "#257de0", "#0e3d7e"])
DIE_COLOURS = ["#257de0", "#f47230", "#00b894", "#f2a600", "#ee7fac", "#008a17"]
MARKS = "osD^vP"


def load(folder):
    meta, lines = {}, []
    for ln in open(Path(folder) / "raw.csv", encoding="utf-8"):
        if ln.startswith("#"):
            k, _, v = ln[1:].partition(":")
            meta[k.strip()] = v.strip()
        else:
            lines.append(ln)
    rows = [dict(r, f=float(r["f_GHz"]), p=float(r["p_set_dBm"]), y=float(r["p_read_dBm"]))
            for r in csv.DictReader(lines)]
    return meta, rows


def ref_data(folder):
    meta, rows = load(folder)
    read = {(r["f"], r["p"]): r["y"] for r in rows if r["step"] == "up" and r["flag"] == "ok"}
    loss = {f: st.median(p - y for (g, p), y in read.items() if g == f and p <= 0) for f in {k[0] for k in read}}
    return {"name": f"{Path(folder).parent.name}/{Path(folder).name}", "read": read, "loss": loss, "meta": meta}


def pin_at(ref, share, f, p):
    """(Pin, reading without the die) at this source power, None where the REF has no good point"""
    if ref is None:
        return p, p
    base = ref["read"].get((f, p))
    return None if base is None else (base + (1 - share) * ref["loss"][f], base)


def latest_ref(data, die, case, freqs, top):
    """newest complete thru run of this kind that has all these frequencies and went up to this power"""
    for folder in sorted((Path(data) / die).glob(f"{case}_*"), reverse=True):
        if load(folder)[0].get("complete") == "yes":
            ref = ref_data(folder)
            if set(freqs) <= set(ref["loss"]) and float(ref["meta"]["p_cap_dBm"]) >= top:
                return ref
    return None


def analyse(folder):
    """{f: {"pin": [...], "s21": [...], "change": [...], "ss": small-signal S21, "p1db": Pin or None}}, meta"""
    meta, rows = load(folder)
    name = meta.get("ref", "none")
    ref = None if name == "none" else ref_data(Path(folder).parent.parent / name)
    share = float(meta.get("in_share", 0.5))
    out = {}
    for f in sorted({r["f"] for r in rows}):
        pts = []
        for r in rows:
            if r["f"] != f or r["step"] != "up" or r["flag"] != "ok":
                continue
            at = pin_at(ref, share, f, r["p"])
            if at:
                pts.append((r["p"], at[0], r["y"] - at[1]))
        small = [s for p, _, s in pts if p <= 0]
        if not small:
            continue
        ss = st.median(small)
        pin, s21 = [x[1] for x in pts], [x[2] for x in pts]
        ch = [s - ss for s in s21]
        p1 = None
        for i in range(1, len(ch)):
            if all(abs(c) >= 1 for c in ch[i:]):
                a, b = abs(ch[i - 1]), abs(ch[i])
                p1 = pin[i] if b == a else pin[i - 1] + (1 - a) / (b - a) * (pin[i] - pin[i - 1])
                break
        out[f] = {"p": [x[0] for x in pts], "pin": pin, "pout": [a + b for a, b in zip(pin, s21)], "s21": s21, "change": ch,
                  "ss": ss, "p1db": p1, "op1db": None if p1 is None else p1 + ss + (1 if ch[-1] > 0 else -1)}
    return out, meta


def title(meta):
    what = {"ON": "RF1 on", "OFF": "RF1 off", "THRU": "die thru", "REF": "ISS thru"}[meta["case"]]
    ref = "" if meta["ref"] == "none" else f", corrected with {'ISS thru' if meta['ref'].startswith('REF/') else 'its own thru'}"
    return ("" if meta["case"] == "REF" else meta["die"] + ", ") + f"{what}, {meta['start'][:16]}{ref}"


def labels(meta):
    return ("Pin at the die (dBm)", "Pout at the die (dBm)") if meta["ref"] != "none" else \
        ("Pin, source power (dBm)", "Pout, PSA reading (dBm)")


def draw_run(folder):
    folder = Path(folder)
    res, meta = analyse(folder)
    if not res:
        return
    with open(folder / "compression.csv", "w", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(["f_GHz", "p_source_dBm", "Pin_dBm", "Pout_dBm", "S21_dB", "compression_dB"])
        for f, r in res.items():
            w.writerows([f"{f:g}", f"{p:g}", f"{a:.2f}", f"{b:.2f}", f"{s:.3f}", f"{c:.3f}"]
                        for p, a, b, s, c in zip(r["p"], r["pin"], r["pout"], r["s21"], r["change"]))
    mark = "1 dB change" if meta["case"] == "OFF" else "1 dB compression"
    norm = Normalize(C.F_START, C.BENCH_FMAX)
    fig, ax = plt.subplots(1, 3, figsize=(16, 5.4), layout="constrained", width_ratios=[1.5, 1.1, 1])
    for k, (f, r) in enumerate(res.items()):
        ends = [r["pin"][0], r["pin"][-1]]
        ax[0].plot(ends, [x + r["ss"] for x in ends], "--", color="0.6", lw=1, label="linear" if k == 0 else None)
        for a, y in ((ax[0], r["pout"]), (ax[1], r["change"])):
            a.plot(r["pin"], y, "-o", color=BLUES(norm(f)), lw=1.6, ms=3.5)
    ip = [(r["p1db"], r["op1db"]) for r in res.values() if r["p1db"] is not None]
    if ip:
        ax[0].plot(*zip(*ip), "o", color="k", mfc="none", ms=9, mew=1.4, ls="", label=mark)
    ax[0].legend(loc="upper left")
    ax[1].axhline(-1, color="k", lw=1, ls="--")
    ax[1].axhline(1, color="k", lw=1, ls="--")
    lo, hi = ax[1].get_ylim()
    ax[1].set_ylim(min(lo, -1.5), max(hi, 1.5))
    fs = list(res)
    ax[2].plot(fs, [r["pin"][-1] for r in res.values()], "-", color="0.55", lw=1.6, label="highest power tested")
    hit = [(f, r["p1db"]) for f, r in res.items() if r["p1db"] is not None]
    if hit:
        ax[2].plot(*zip(*hit), "o", color="#257de0", ms=7, label=mark)
    ax[2].set_xlim(0, C.BENCH_FMAX)
    ax[2].legend()
    xin, yout = labels(meta)
    for a, x, y in ((ax[0], xin, yout), (ax[1], xin, "Isolation change (dB)" if meta["case"] == "OFF" else "Compression (dB)"), (ax[2], "Frequency (GHz)", xin)):
        a.set_xlabel(x)
        a.set_ylabel(y)
    fig.colorbar(plt.cm.ScalarMappable(norm, BLUES), ax=ax[1], label="Frequency (GHz)")
    fig.suptitle(title(meta))
    fig.savefig(folder / "compression.png", dpi=150)
    plt.close(fig)


def draw_pin_pout(folder):
    """one Pin-Pout plot per frequency"""
    res, meta = analyse(folder)
    if not res:
        return
    cols = min(6, len(res))
    rows = -(-len(res) // cols)
    fig, axes = plt.subplots(rows, cols, figsize=(2.9 * cols + 0.6, 2.8 * rows + 0.8), layout="constrained", sharex=True,
                             sharey=True, squeeze=False)
    for a in axes.flat[len(res):]:
        a.set_visible(False)
    for a in axes.flat[max(len(res) - cols, 0):len(res)]:
        a.tick_params(labelbottom=True)
    for a, (f, r) in zip(axes.flat, res.items()):
        ends = [r["pin"][0], r["pin"][-1]]
        a.plot(ends, [x + r["ss"] for x in ends], "--", color="k", lw=1)
        a.plot(r["pin"], r["pout"], "-o", color="#257de0", lw=1.8, ms=3.5)
        a.set_title(f"{f:g} GHz", fontsize=13)
        if r["p1db"] is not None:
            a.plot(r["p1db"], r["op1db"], "o", color="k", mfc="none", ms=10, mew=1.4)
            text = f"IP1dB {r['p1db']:.1f} dBm" if meta["case"] != "OFF" else f"1 dB at {r['p1db']:.1f} dBm"
        else:
            text = f"{r['change'][-1]:+.2f} dB at {r['pin'][-1]:.1f} dBm"
        a.text(0.96, 0.05, text, transform=a.transAxes, ha="right", fontsize=11)
    xin, yout = labels(meta)
    fig.supxlabel(xin)
    fig.supylabel(yout)
    fig.suptitle(f"{title(meta)}. Dashed = linear, circle = 1 dB off the line")
    fig.savefig(Path(folder) / "pin_pout.png", dpi=150)
    plt.close(fig)


def headline(folder):
    res, meta = analyse(folder)
    if not res:
        return "No usable points."
    hit = {f: r["p1db"] for f, r in res.items() if r["p1db"] is not None}
    if hit:
        f = min(hit, key=hit.get)
        return f"1 dB compression reached at {len(hit)} of {len(res)} frequencies, lowest Pin {hit[f]:.1f} dBm at {f:g} GHz."
    f = max(res, key=lambda g: abs(res[g]["change"][-1]))
    return (f"1 dB compression not reached. Largest at top power: {res[f]['change'][-1]:+.2f} dB at {f:g} GHz, "
            f"Pin {res[f]['pin'][-1]:.1f} dBm, Pout {res[f]['pout'][-1]:.1f} dBm.")


def draw_summary(data):
    """every die and case: its newest complete run, or the newest partial one if none is complete"""
    data = Path(data)
    runs = {}
    done = {f: load(f)[0].get("complete") == "yes" for f in data.glob("*/O*_*") if (f / "compression.csv").exists()}
    for folder in sorted(done, key=lambda f: (done[f], f.name)):
        runs[folder.parent.name, folder.name.rsplit("_", 2)[0]] = folder
    # the dies in RUN come first, so a die keeps its colour while the others are still unmeasured
    known = sorted({p.stem.rsplit("_", 1)[0] for p in (Path(__file__).parent / "RUN").glob("*_O*.py")})
    dies = known + sorted({d for d, _ in runs} - set(known))
    with open(data / "summary.csv", "w", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(["die", "case", "f_GHz", "S21_small_signal_dB", "highest_Pin_dBm", "compression_there_dB", "IP1dB_dBm", "OP1dB_dBm",
                    "corrected_with", "run", "complete"])
        fig, axes = plt.subplots(2, 2, figsize=(12, 8), layout="constrained", sharex=True)
        for j, case in enumerate(("ON", "OFF")):
            for i, die in enumerate(dies):
                if (die, case) not in runs:
                    continue
                res, meta = analyse(runs[die, case])
                for f, r in res.items():
                    w.writerow([die, case, f"{f:g}", f"{r['ss']:.2f}", f"{r['pin'][-1]:.1f}", f"{r['change'][-1]:+.2f}",
                                *(["not reached"] * 2 if r["p1db"] is None else [f"{r['p1db']:.1f}", f"{r['op1db']:.1f}"]),
                                "nothing, cables and probes included" if meta["ref"] == "none" else meta["ref"],
                                runs[die, case].name, meta.get("complete", "no")])
                st_ = dict(color=DIE_COLOURS[i % 6], marker=MARKS[i % 6], ms=6, lw=1.6,
                           label=die + ("" if meta["ref"] != "none" else " (no thru)"))
                axes[0, j].plot(list(res), [r["ss"] for r in res.values()], **st_)
                axes[1, j].plot(list(res), [r["change"][-1] for r in res.values()], **st_)
            axes[0, j].set_title(f"RF1 {case.lower()}")
            axes[0, j].set_ylabel("Small-signal S21 (dB)")
            axes[1, j].set_ylabel("Compression at highest power (dB)")
            axes[1, j].set_xlabel("Frequency (GHz)")
            axes[1, j].set_xlim(0, C.BENCH_FMAX)
            for a in axes[:, j]:
                if a.lines:
                    a.legend()
    fig.savefig(data / "summary.png", dpi=150)
    plt.close(fig)
