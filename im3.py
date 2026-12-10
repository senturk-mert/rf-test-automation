"""IM3 with two tones: the E8267D makes two equal tones TONE_SPACING_MHZ apart around each frequency, the PSA reads both
tones and both third-order products (2f1-f2 and 2f2-f1), one after the other.

Same ladder as the compression run: lowest power first, each power held, then read; the power goes down before the
frequency moves. The E8267D level is the total of both tones, so each tone is 3 dB below it.

The two-tone ISS thru is the reference. It gives the loss for Pin at the die and the bench's own IM3 (source + PSA) at
every level. A die point counts only where its IM3 is IM3_FLOOR_DB above that; the others are drawn hollow and left out
of IIP3. IIP3 = Pin + |IM3 dBc| / 2 at each point, and the number per frequency is the median of the points that count
and are less than 1 dB compressed.
"""
import csv
import math
import statistics as st
import sys
from datetime import datetime
from pathlib import Path

import matplotlib.pyplot as plt
from matplotlib.colors import Normalize

import config as C
import results
import sweep
from sweep import Stop

COLS = ["f_GHz", "p_set_dBm", "tone_lo_dBm", "tone_hi_dBm", "im3_lo_dBm", "im3_hi_dBm", "step", "flag", "im3_flag", "time"]
NAME = {"REF": "ISS thru", "THRU": "die thru", "ON": "RF1 on"}
TONE_DB = 10 * math.log10(2)        # each of two equal tones is 3.01 dB below the total
IM3_COLOUR = "#f47230"
SNAP_HZ = max(4 * C.SPAN / 600, 2 * C.RBW)   # a product must read this close to 2f1-f2 / 2f2-f1 of the tones as read
NOISE_MARGIN_DB = 3   # ... and this much above the noise peaks the PSA found where there was no product, at that frequency


def spacing_hz():
    return C.TONE_SPACING_MHZ * 1e6


def freqs():
    """the compression grid without the frequencies whose upper IM3 product would be above the E8267D"""
    fs, skipped = sweep.freqs()
    top = C.VSG_FMAX * 1e9 - 1.5 * spacing_hz()
    return [f for f in fs if f * 1e9 <= top], [f for f in fs if f * 1e9 > top] + skipped


def minutes(case):
    return len(freqs()[0]) * (len(sweep.powers()) * (sweep.hold(case) + 7) + 8) / 60


def check_config():
    sweep.check_config()
    if max(sweep.powers()) - C.ATT["IM3"] > -10:
        sys.exit(f"P_CAP {C.P_CAP} dBm with {C.ATT['IM3']} dB attenuation puts more than -10 dBm on the PSA mixer: "
                 "raise ATT['IM3'] in config.py. Nothing was sent.")
    if not 2 * C.SPAN / 1e6 <= C.TONE_SPACING_MHZ <= 20:
        sys.exit(f"Tone spacing must be between {2 * C.SPAN / 1e6:g} and 20 MHz. Nothing was sent.")


# ---------------------------------------------------------------- reading the files

def load(folder):
    meta, lines = {}, []
    for ln in open(Path(folder) / "raw.csv", encoding="utf-8"):
        if ln.startswith("#"):
            k, _, v = ln[1:].partition(":")
            meta[k.strip()] = v.strip()
        else:
            lines.append(ln)
    rows = [dict(r, f=float(r["f_GHz"]), p=float(r["p_set_dBm"]),
                 **{k: float(r[k + "_dBm"]) for k in ("tone_lo", "tone_hi", "im3_lo", "im3_hi")})
            for r in csv.DictReader(lines)]
    return meta, rows


def tone(r):
    """the two tones averaged in power (dBm)"""
    return 10 * math.log10((10 ** (r["tone_lo"] / 10) + 10 ** (r["tone_hi"] / 10)) / 2)


SIDES = (("im3_lo", "lo"), ("im3_hi", "hi"))


def noise_peaks(rows):
    """{f: median of the readings where no product was found}: what the PSA shows when there is nothing"""
    out = {}
    for f in {r["f"] for r in rows}:
        vals = [r[k] for r in rows if r["f"] == f for k, side in SIDES if r["im3_flag"] in (side + " noise", "noise")]
        out[f] = st.median(vals) if vals else None
    return out


def im3(r, noise=None):
    """the higher of the two products that stood above the noise (dBm), None if neither did"""
    found = [r[k] for k, side in SIDES if r["im3_flag"] not in (side + " noise", "noise")
             and (noise is None or r[k] >= noise + NOISE_MARGIN_DB)]
    return max(found) if found else None


def ref_data(folder):
    meta, rows = load(folder)
    good = [r for r in rows if r["step"] == "up" and r["flag"] == "ok"]
    noise = noise_peaks(rows)
    read = {(r["f"], r["p"]): tone(r) for r in good}
    dbc = {(r["f"], r["p"]): None if im3(r, noise[r["f"]]) is None else im3(r, noise[r["f"]]) - tone(r) for r in good}
    loss = {}
    for f in {k[0] for k in read}:
        low = [p - TONE_DB - y for (g, p), y in read.items() if g == f and p <= 0]
        if low:
            loss[f] = st.median(low)
    return {"name": f"{Path(folder).parent.name}/{Path(folder).name}", "read": read, "dbc": dbc, "loss": loss, "meta": meta}


def latest_ref(data, die, case, fs, top):
    """newest complete two-tone thru of this kind with the same spacing and attenuator, all these frequencies and this power"""
    for folder in sorted((Path(data) / die).glob(f"IM3_{case}_*"), reverse=True):
        meta = load(folder)[0]
        if (meta.get("complete") != "yes" or float(meta.get("spacing_MHz", -1)) != C.TONE_SPACING_MHZ
                or float(meta.get("att_dB", -1)) != C.ATT["IM3"]):
            continue
        ref = ref_data(folder)
        if set(fs) <= set(ref["loss"]) and float(meta["p_cap_dBm"]) >= top:
            return ref
    return None


def matching_ref(data, die, case):
    """the die's own two-tone thru or the two-tone ISS thru, whichever is newer"""
    if case == "REF":
        return None
    kinds = [("REF", "REF")] + ([(die, "THRU")] if case != "THRU" else [])
    fs, top = freqs()[0], max(sweep.powers())
    refs = [r for r in (latest_ref(data, d, c, fs, top) for d, c in kinds) if r]
    return max(refs, key=lambda r: r["meta"]["start"], default=None)


def ref_text(ref, die, case):
    if case == "OFF":
        return "IM3 is measured on the ISS thru, a die thru or RF1 on"
    if case == "REF":
        return "This two-tone run becomes the IM3 reference for every die"
    text = (f"Corrected with the two-tone {'ISS thru' if ref['name'].startswith('REF/') else 'thru of ' + die}, "
            f"{ref['meta']['start'][:16]}" if ref else
            "No two-tone thru for these settings yet: Pin is the source level and the bench's own IM3 is not separated")
    return text if case != "THRU" else f"This two-tone run becomes the IM3 reference for {die}"


def pin_at(ref, share, f, p):
    """(Pin per tone at the die, tone reading without the die), None where the reference has no good point"""
    if ref is None:
        return p - TONE_DB, p - TONE_DB
    base = ref["read"].get((f, p))
    return None if base is None or f not in ref["loss"] else (base + (1 - share) * ref["loss"][f], base)


def line(i, n, f, p, pin, pout, dbc, flag):
    if flag == "unleveled":
        return f"  [{i + 1}/{n}] {f:3g} GHz  set {p:4g}  the E8267D is at its limit, point not used"
    if flag != "ok":
        return f"  [{i + 1}/{n}] {f:3g} GHz  set {p:4g}  {flag}, point not used"
    return (f"  [{i + 1}/{n}] {f:3g} GHz  set {p:4g}  Pin {pin:6.2f}  Pout {pout:7.2f} dBm per tone  "
            + ("IM3 below the noise" if dbc is None else f"IM3 {dbc:6.1f} dBc  IIP3 {pin - dbc / 2:5.1f} dBm"))


# ---------------------------------------------------------------- the run

def run(die, case, vsg, psa, data, ui=None):
    """returns (folder, None) or (folder, reason it stopped)"""
    ui = ui or sweep.Terminal()
    fs, _ = freqs()
    ps = sweep.powers()
    dt = spacing_hz()
    ref = matching_ref(data, die, case)
    hold_s = sweep.hold(case)
    folder = Path(data) / die / f"IM3_{case}_{datetime.now():%Y%m%d_%H%M%S}"
    folder.mkdir(parents=True)
    split = C.STATE_SPLIT_DB if ref else C.STATE_SPLIT_NOREF_DB
    meta = {"die": die, "case": case, "kind": "IM3, two tones", "start": f"{datetime.now():%Y-%m-%d %H:%M:%S}", "vsg": vsg.idn,
            "psa": psa.idn, "spacing_MHz": f"{C.TONE_SPACING_MHZ:g}", "hold_s": hold_s, "p_cap_dBm": C.P_CAP,
            "att_dB": C.ATT["IM3"], "rbw_Hz": C.RBW, "span_Hz": C.SPAN, "in_share": C.IN_SHARE, "ref": ref["name"] if ref else "none"}
    reason = "stopped by hand"
    sweep.keep_awake(True)                  # a sleeping laptop would leave RF on
    with open(folder / "raw.csv", "w", newline="") as fh:
        for k, v in meta.items():
            fh.write(f"# {k}: {v}\n")
        out = csv.writer(fh)
        out.writerow(COLS)

        def read_at(fx):
            psa.tune(fx)
            got, y = psa.read()
            return y, got

        def point(f, p):
            c = f * 1e9
            lo, f_lo = read_at(c - dt / 2)
            hi, f_hi = read_at(c + dt / 2)
            ok_lo = abs(f_lo - (c - dt / 2)) <= C.SPAN / 10 + 5e-6 * c       # PSG and PSA references may be a few ppm apart
            ok_hi = abs(f_hi - (c + dt / 2)) <= C.SPAN / 10 + 5e-6 * c
            ui.wait(0)                      # STOP pressed while the PSA was reading
            # the products sit exactly at 2f1-f2 and 2f2-f1 of the tones as read, so a noise peak near them is not taken for one
            e_lo, e_hi = (2 * f_lo - f_hi, 2 * f_hi - f_lo) if ok_lo and ok_hi else (c - 1.5 * dt, c + 1.5 * dt)
            l3, g_lo = read_at(e_lo)
            h3, g_hi = read_at(e_hi)
            ok_l3 = ok_lo and ok_hi and abs(g_lo - e_lo) <= SNAP_HZ
            ok_h3 = ok_lo and ok_hi and abs(g_hi - e_hi) <= SNAP_HZ
            flag = "unleveled" if vsg.unleveled() else "ok" if ok_lo and ok_hi else "tones not found"
            im3_flag = "ok" if ok_l3 and ok_h3 else "lo noise" if ok_h3 else "hi noise" if ok_l3 else "noise"
            out.writerow([f, p, f"{lo:.3f}", f"{hi:.3f}", f"{l3:.3f}", f"{h3:.3f}", "up", flag, im3_flag,
                          f"{datetime.now():%H:%M:%S}"])
            fh.flush()
            return {"tone_lo": lo, "tone_hi": hi, "im3_lo": l3, "im3_hi": h3, "flag": flag, "im3_flag": im3_flag}

        try:
            vsg.setup()
            vsg.two_tone(dt)
            psa.setup("IM3")
            vsg.power(ps[0])
            vsg.freq(fs[0] * 1e9)
            vsg.rf_on()
            for i, f in enumerate(fs):
                vsg.power(ps[0])            # always down before the frequency moves
                vsg.freq(f * 1e9)
                ui.setting(f, ps[0])
                psa.tune(f * 1e9 - dt / 2)
                ui.wait(min(hold_s, 0.5))
                if f > 3.05:
                    psa.centre_preselector()   # on the lower tone; holds for the four readings around it
                checked = False
                for p in ps:
                    vsg.power(p)
                    ui.setting(f, p)
                    ui.wait(hold_s)
                    r = point(f, p)
                    pin, base = pin_at(ref, C.IN_SHARE, f, p) or (p - TONE_DB, p - TONE_DB)
                    s21 = tone(r) - base
                    if not checked:
                        checked = True
                        if s21 < split:
                            raise Stop(f"{f:g} GHz at {p} dBm: the tones read {s21:.1f} dB, which does not look like {NAME[case]}. "
                                       "Check the landing" + (" and the DC bias" if case == "ON" else ""))
                    i3 = im3(r)
                    dbc = None if i3 is None else i3 - tone(r)
                    if hasattr(ui, "im3_point"):
                        ui.im3_point(i, len(fs), f, p, pin, pin + s21, dbc, r["flag"])
                    else:
                        ui.say(line(i, len(fs), f, p, pin, pin + s21, dbc, r["flag"]))
                    ui.wait(0)
                    if r["flag"] == "unleveled":
                        break               # the source is at its end here
                vsg.power(ps[0])
                ui.setting(f, ps[0])
                show(ui, folder)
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
                    off = vsg.park()
                except BaseException:
                    continue
                if off:
                    break
            ui.parked(off)
            sweep.keep_awake(False)
            fh.write(f"# end: {datetime.now():%Y-%m-%d %H:%M:%S}\n# complete: {'yes' if reason is None else 'no, ' + reason}\n")
    show(ui, folder)
    return folder, reason


def show(ui, folder):
    """the window draws in its own thread; in a terminal it is drawn here"""
    if type(ui).draw is sweep.Terminal.draw:
        sweep.safe_draw(draw_run, folder, ui.say)
    else:
        ui.draw(folder)


def finish(die, case, folder, reason, data, say=print):
    top = headline(folder)
    with open(Path(data) / "RUN_LOG.md", "a", encoding="utf-8") as fh:
        fh.write(f"- {datetime.now():%d %b %Y %H:%M}, {die} IM3 {case}, `{folder.name}`: "
                 f"{'complete' if reason is None else 'stopped: ' + reason}. {top}\n")
    say(f"{'Done' if reason is None else 'STOPPED: ' + reason}\n{top}\nSaved in {folder}")


# ---------------------------------------------------------------- analysis and pictures

def analyse(folder):
    """{f: {"pts": [...], "ss": small-signal S21, "iip3", "oip3", "n": points that count}}, meta"""
    meta, rows = load(folder)
    name = meta.get("ref", "none")
    ref = None if name == "none" else ref_data(Path(folder).parent.parent / name)
    share = float(meta.get("in_share", 0.5))
    noise = noise_peaks(rows)
    out = {}
    for f in sorted({r["f"] for r in rows}):
        pts = []
        for r in rows:
            if r["f"] != f or r["step"] != "up" or r["flag"] != "ok":
                continue
            at = pin_at(ref, share, f, r["p"])
            if at is None:
                continue
            t, i3 = tone(r), im3(r, noise[f])
            floor = None if ref is None else ref["dbc"].get((f, r["p"]))
            pts.append({"p": r["p"], "pin": at[0], "s21": t - at[1], "dbc": None if i3 is None else i3 - t, "floor": floor})
        small = [x["s21"] for x in pts if x["p"] <= 0]
        if not small:
            continue
        ss = st.median(small)
        for x in pts:
            x["pout"] = x["pin"] + x["s21"]
            x["change"] = x["s21"] - ss
            x["iip3"] = None if x["dbc"] is None else x["pin"] - x["dbc"] / 2
            x["oip3"] = None if x["dbc"] is None else x["pout"] - x["dbc"] / 2
            x["counts"] = (x["dbc"] is not None and abs(x["change"]) < 1
                           and (x["floor"] is None or x["dbc"] >= x["floor"] + C.IM3_FLOOR_DB))
        good = [x for x in pts if x["counts"]]
        out[f] = {"pts": pts, "ss": ss, "n": len(good),
                  "iip3": st.median(x["iip3"] for x in good) if good else None,
                  "oip3": st.median(x["oip3"] for x in good) if good else None}
    return out, meta


def title(meta):
    ref = "" if meta["ref"] == "none" else f", corrected with the two-tone {'ISS thru' if meta['ref'].startswith('REF/') else 'die thru'}"
    return (("" if meta["case"] == "REF" else meta["die"] + ", ") + f"IM3, {NAME[meta['case']]}, {meta['start'][:16]}, "
            f"tones {meta['spacing_MHz']} MHz apart{ref}")


def labels(meta):
    return ("Pin per tone at the die (dBm)", "Pout per tone at the die (dBm)") if meta["ref"] != "none" else \
        ("Source level per tone (dBm)", "PSA reading per tone (dBm)")


def headline(folder):
    res, meta = analyse(folder)
    if not res:
        return "No usable points."
    got = {f: r["iip3"] for f, r in res.items() if r["iip3"] is not None}
    if got:
        f = min(got, key=got.get)
        own = "The bench's own (E8267D + PSA) " if meta["case"] == "REF" else ""
        return f"{own}IIP3 at {len(got)} of {len(res)} frequencies, lowest {got[f]:.1f} dBm at {f:g} GHz."
    if any(x["dbc"] is not None for r in res.values() for x in r["pts"]):
        return "IM3 never stood clear of the bench's own IM3 (two-tone thru), so no IIP3."
    return "IM3 stayed below the noise at every point."


def draw_run(folder):
    folder = Path(folder)
    res, meta = analyse(folder)
    if not res:
        return
    with open(folder / "im3.csv", "w", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(["f_GHz", "p_source_dBm", "Pin_per_tone_dBm", "Pout_per_tone_dBm", "S21_dB", "compression_dB", "IM3_dBc",
                    "bench_IM3_dBc", "IIP3_dBm", "OIP3_dBm", "counts"])
        for f, r in res.items():
            for x in r["pts"]:
                w.writerow([f"{f:g}", f"{x['p']:g}", f"{x['pin']:.2f}", f"{x['pout']:.2f}", f"{x['s21']:.3f}", f"{x['change']:.3f}",
                            *("" if x[k] is None else f"{x[k]:.1f}" for k in ("dbc", "floor", "iip3", "oip3")),
                            "yes" if x["counts"] else "no"])
    xin, yout = labels(meta)

    # one plot per frequency: tones and IM3 out against Pin, the 1:1 and 3:1 lines through the IIP3
    cols = min(4, len(res))
    rows = -(-len(res) // cols)
    fig, axes = plt.subplots(rows, cols, figsize=(3.6 * cols + 0.6, 3.1 * rows + 0.9), layout="constrained", sharex=True,
                             sharey=True, squeeze=False)
    for a in axes.flat[len(res):]:
        a.set_visible(False)
    for a in axes.flat[max(len(res) - cols, 0):len(res)]:
        a.tick_params(labelbottom=True)
    for k, (a, (f, r)) in enumerate(zip(axes.flat, res.items())):
        pts = r["pts"]
        pin = [x["pin"] for x in pts]
        a.plot(pin, [x["pout"] for x in pts], "-o", color="#257de0", lw=1.8, ms=3.5, label="tone" if k == 0 else None)
        bench = [(x["pin"], x["pout"] + x["floor"]) for x in pts if x["floor"] is not None]
        if bench:
            a.plot(*zip(*bench), "--", color="0.6", lw=1.2, label="bench's own IM3" if k == 0 else None)
        hit = [x for x in pts if x["dbc"] is not None]
        for counts in (True, False):
            sel = [(x["pin"], x["pout"] + x["dbc"]) for x in hit if x["counts"] == counts]
            if sel:
                a.plot(*zip(*sel), "o", color=IM3_COLOUR, ms=5, mfc=IM3_COLOUR if counts else "none", mew=1.3, ls="",
                       label=("IM3" if counts else "IM3, not counted") if k == 0 else None)
        if r["iip3"] is not None:
            ends = [min(pin), max(pin)]
            a.plot(ends, [x + r["ss"] for x in ends], "-", color="k", lw=0.8)
            ends = [min(x["pin"] for x in hit), max(pin)]
            a.plot(ends, [r["oip3"] + 3 * (x - r["iip3"]) for x in ends], "-", color=IM3_COLOUR, lw=0.8)
            text = f"IIP3 {r['iip3']:.1f} dBm"
        else:
            text = "no IIP3"
        a.set_title(f"{f:g} GHz", fontsize=13)
        a.text(0.96, 0.05, text, transform=a.transAxes, ha="right", fontsize=11)
    fig.legend(loc="outside right upper", frameon=False)
    fig.supxlabel(xin)
    fig.supylabel(yout.replace("Pout per tone", "Pout per tone and IM3"))
    fig.suptitle(f"{title(meta)}. Thin lines = 1:1 and 3:1 through the IIP3")
    fig.savefig(folder / "im3.png", dpi=150)
    plt.close(fig)

    # one picture: IM3 in dBc against Pin for every frequency, and IIP3 / OIP3 against frequency
    norm = Normalize(C.F_START, C.VSG_FMAX)
    fig, ax = plt.subplots(1, 2, figsize=(13, 5.2), layout="constrained", width_ratios=[1.3, 1])
    for f, r in res.items():
        hit = [x for x in r["pts"] if x["dbc"] is not None]
        if hit:
            ax[0].plot([x["pin"] for x in hit], [x["dbc"] for x in hit], "-", color=results.BLUES(norm(f)), lw=1.2)
            for counts in (True, False):
                sel = [(x["pin"], x["dbc"]) for x in hit if x["counts"] == counts]
                if sel:
                    ax[0].plot(*zip(*sel), "o", color=results.BLUES(norm(f)), mfc=results.BLUES(norm(f)) if counts else "none",
                               ms=4, ls="")
    fig.colorbar(plt.cm.ScalarMappable(norm, results.BLUES), ax=ax[0], label="Frequency (GHz)")
    ax[0].set_xlabel(xin)
    ax[0].set_ylabel("IM3 (dBc)")
    ax[0].set_title("Filled = counted, hollow = below the bench's own or compressed", fontsize=11)
    for key, mark, colour, name in (("iip3", "o", "#257de0", "IIP3"), ("oip3", "s", IM3_COLOUR, "OIP3")):
        sel = [(f, r[key]) for f, r in res.items() if r[key] is not None]
        if sel:
            ax[1].plot(*zip(*sel), "-" + mark, color=colour, ms=7, lw=1.6, label=name)
    ax[1].set_xlim(0, C.VSG_FMAX)
    ax[1].set_xlabel("Frequency (GHz)")
    ax[1].set_ylabel("Intercept point (dBm)" + (" at the die" if meta["ref"] != "none" else ""))
    if ax[1].lines:
        ax[1].legend()
    fig.suptitle(title(meta))
    fig.savefig(folder / "im3_overview.png", dpi=150)
    plt.close(fig)
