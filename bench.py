"""The instruments over GPIB (E8257D source, E8267D two-tone source for IM3, E4448A analyzer) and a fake pair for the demo."""
import math
import os
import random
import sys
import time

import config as C

KT_BIN = r"C:\Program Files\Keysight\IO Libraries Suite\bin"


class Scpi:
    def __init__(self, addr, expect):
        import pyvisa
        if os.path.isdir(KT_BIN):
            os.add_dll_directory(KT_BIN)
        try:
            self.r = pyvisa.ResourceManager().open_resource(f"GPIB0::{addr}::INSTR", open_timeout=5000)
            self.r.timeout = 30000
            self.r.write_termination = "\n"
            self.idn = self.q("*IDN?")
        except Exception as exc:
            sys.exit(f"\n{expect} does not answer at GPIB {addr} ({exc}).\n"
                     "Check the USB-GPIB adapter (green light), that the instrument is on, and its address.")
        if expect not in self.idn:
            sys.exit(f"\nGPIB {addr} answered '{self.idn}', expected an {expect}. Nothing was set.")

    def w(self, cmd):
        self.r.write(cmd)

    def q(self, cmd):
        return self.r.query(cmd).strip()

    def errors(self):
        out = []
        for _ in range(30):
            e = self.q(":SYST:ERR?")
            if e.startswith(("+0,", "0,")):
                break
            out.append(e)
        return out


class Psg(Scpi):
    def __init__(self):
        super().__init__(C.PSG, "E8257D")

    def state(self):
        return f"{float(self.q(':FREQ?')) / 1e9:g} GHz, {float(self.q(':POW?')):g} dBm, RF {'ON' if self.rf_is_on() else 'off'}"

    def rf_is_on(self):
        return bool(int(float(self.q(":OUTP?"))))

    def setup(self):
        self.w(":OUTP OFF")
        self.w(":OUTP:MOD OFF")
        self.w(":FREQ:MODE CW")
        self.w(":POW:MODE FIX")
        self.q("*OPC?")

    def power(self, p):
        if p > C.P_CAP:
            raise ValueError(f"{p} dBm is above P_CAP = {C.P_CAP} dBm, not sent")
        self.w(f":POW {p:.2f} DBM")
        self.q("*OPC?")

    def freq(self, f):
        self.w(f":FREQ {f:.0f} HZ")
        self.q("*OPC?")

    def rf_on(self):
        self.w(":OUTP ON")
        self.q("*OPC?")

    def unleveled(self):
        return bool(int(float(self.q(":STAT:QUES:POW:COND?"))) & 2)

    def park(self):
        """RF off first, then 1 GHz and -40 dBm. Returns True when the PSG confirms RF off."""
        self.r.clear()
        self.w(":OUTP OFF")
        off = not self.rf_is_on()
        self.w(":POW -40 DBM")
        self.w(":FREQ 1 GHZ")
        return off


class Psa(Scpi):
    def __init__(self):
        super().__init__(C.PSA, "E4448A")

    def state(self):
        return (f"centre {float(self.q(':FREQ:CENT?')) / 1e9:g} GHz, attenuator {float(self.q(':POW:ATT?')):g} dB, "
                f"preamp {'ON' if self.q(':POW:GAIN?') in ('1', 'ON') else 'off'}")

    def setup(self, case):
        for cmd in (":INIT:CONT OFF", f":FREQ:SPAN {C.SPAN:.0f}", f":BAND {C.RBW:.0f}", f":BAND:VID {C.RBW:.0f}",
                    ":POW:GAIN OFF", f":POW:ATT {C.ATT[case]}", f":DISP:WIND:TRAC:Y:RLEV {C.REF_LEVEL[case]}",
                    ":CALC:MARK1:MODE POS"):
            self.w(cmd)
        self.q("*OPC?")

    def tune(self, f):
        self.w(f":FREQ:CENT {f:.0f}")
        self.q("*OPC?")

    def centre_preselector(self):
        """on the tone now on screen; the setting then holds for every power at this frequency"""
        self.read()
        self.w(":POW:PCEN")
        self.q("*OPC?")

    def read(self):
        self.w(":INIT:IMM")
        self.q("*OPC?")
        self.w(":CALC:MARK1:MAX")
        return float(self.q(":CALC:MARK1:X?")), float(self.q(":CALC:MARK1:Y?"))


class Vsg(Psg):
    """E8267D vector PSG: the same RF commands as the E8257D, plus two tones from its baseband generator (Option 601/602).
    The level it is set to is the total of both tones."""

    def __init__(self):
        Scpi.__init__(self, C.VSG, "E8267D")

    def state(self):
        try:
            tt = "on" if self.q(":RAD:TTON:ARB?") in ("1", "ON") else "off"
        except Exception:
            tt = "not readable"
        return super().state() + f", two tones {tt}"

    def two_tone(self, spacing_hz):
        """with RF off: tones spacing_hz apart, centred on the frequency. Stops with the E8267D's own words if it refuses."""
        self.errors()
        for cmd in (":OUTP OFF", ":RAD:TTON:ARB OFF", f":RAD:TTON:ARB:FSP {spacing_hz:.0f}", ":RAD:TTON:ARB:ALIG CENT",
                    ":RAD:TTON:ARB ON", ":OUTP:MOD ON"):
            self.w(cmd)
        self.q("*OPC?")
        end = time.time() + 30
        while int(float(self.q(":STAT:OPER:BAS:COND?"))) & 1:      # baseband still building the waveform
            if time.time() > end:
                raise RuntimeError("the E8267D baseband was still busy after 30 s. RF stayed off")
            time.sleep(0.2)
        errs = self.errors()
        on = self.q(":RAD:TTON:ARB?") in ("1", "ON")
        got = float(self.q(":RAD:TTON:ARB:FSP?"))
        if errs or not on or abs(got - spacing_hz) > 1:
            raise RuntimeError("the E8267D did not take the two-tone setup ("
                               + ("; ".join(errs) if errs else f"two tone {'on' if on else 'off'}, spacing {got / 1e6:g} MHz")
                               + "). RF stayed off")

    def park(self):
        off = super().park()
        try:
            self.w(":RAD:TTON:ARB OFF")
        except Exception:
            pass
        return off


# ---------------------------------------------------------------- demo

class Fake:
    """Both instruments in one: made-up cables, switch and source limit. dies_at = power that breaks the switch."""
    idn = "DEMO"

    def __init__(self, dies_at=None, wrong_state=False, dut=None):
        self.f, self.p, self.on, self.case = 1e9, -40.0, False, "REF"
        self.dies_at, self.wrong_state, self.dead, self.log = dies_at, wrong_state, False, []
        self.dt, self.tuned, self.dut = None, None, dut      # two-tone demo: spacing, analyzer frequency, what sits on the probes

    def state(self):
        return "made-up instrument"

    def errors(self):
        return []

    def setup(self, case=None):
        self.case = case or self.case

    def power(self, p):
        if p > C.P_CAP:
            raise ValueError("above P_CAP")
        self.p = p
        self.log.append((self.f, p, self.on))
        if self.dies_at is not None and self.case != "REF" and self.on and p >= self.dies_at:
            self.dead = True

    def freq(self, f):
        self.f = f
        self.log.append((f, self.p, self.on))

    def tune(self, f):
        self.tuned = f

    def two_tone(self, spacing_hz):
        self.dt = spacing_hz

    def rf_on(self):
        self.on = True

    def park(self):
        self.on, self.p, self.f = False, -40.0, 1e9
        return True

    def pmax(self):
        return 20 - 8 * self.f / 50e9

    def unleveled(self):
        return self.p > self.pmax()

    def centre_preselector(self):
        pass

    def read(self):
        if self.dt:
            return self.read_two_tone()
        g = self.f / 1e9
        path = 2 * (0.5 + 0.4 * math.sqrt(g))
        pin = min(self.p, self.pmax()) - path / 2
        case = {"ON": "OFF", "OFF": "ON"}.get(self.case, "REF") if self.wrong_state else self.case
        if case in ("REF", "THRU"):
            s21 = 0.0 if case == "REF" else -0.3
        elif case == "ON":
            s21 = -1.0 - 0.01 * g - 5 * math.log10(1 + 10 ** ((pin - 12) / 5))
        else:
            s21 = -45 + 0.3 * g + 8 * math.log10(1 + 10 ** ((pin - 10) / 3))
        if self.dead:
            s21 = -9.0
        level = pin + s21 - path / 2
        noise = (-115 if g < 26 else -98) + C.ATT[self.case] - 10 + random.gauss(0, 1.5)
        if not self.on or level < noise:
            return self.f + random.uniform(-0.5, 0.5) * C.SPAN, noise
        return self.f * (1 + 2e-6), 10 * math.log10(10 ** (level / 10) + 0.1 * 10 ** (noise / 10)) + random.gauss(0, 0.03)

    def read_two_tone(self):
        """made-up two-tone bench: the source and the PSA make IM3 of their own, the switch (IIP3 30 dBm) adds its share"""
        g = self.f / 1e9
        path = 2 * (0.5 + 0.4 * math.sqrt(g))
        p_tone = min(self.p, self.pmax()) - 10 * math.log10(2)
        pin = p_tone - path / 2
        dut = self.dut or "REF"
        s21 = {"REF": 0.0, "THRU": -0.3}.get(dut, -1.0 - 0.01 * g - 5 * math.log10(1 + 10 ** ((pin - 12) / 5)))
        tone = pin + s21 - path / 2
        parts = [-80 + 2 * p_tone, -2 * (16 - (tone - C.ATT[self.case]))] + ([-2 * (30 - pin)] if dut == "ON" else [])
        dbc = 10 * math.log10(sum(10 ** (x / 10) for x in parts))
        noise = (-115 if g < 26 else -98) + C.ATT[self.case] - 10 + random.gauss(0, 1.5)
        for m in (-1.5, -0.5, 0.5, 1.5):                    # what is on screen: tones and products, a few ppm off
            fx = (self.f + m * self.dt) * (1 + 2e-6)
            level = tone if abs(m) == 0.5 else tone + dbc
            if abs(fx - self.tuned) < C.SPAN / 2 and self.on and level > noise:
                return fx + random.uniform(-0.8e3, 0.8e3), 10 * math.log10(10 ** (level / 10) + 0.1 * 10 ** (noise / 10)) + random.gauss(0, 0.03)
        return self.tuned + random.uniform(-0.5, 0.5) * C.SPAN, noise
