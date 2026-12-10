# rf-test-automation

Measures how an on-wafer RF switch (or any two-port) compresses with input power, using a signal generator and a spectrum
analyzer over GPIB. At every frequency the power steps up, each step is held for a few seconds and then read. Every reading
is saved as it is taken, and the run ends with Pin-Pout and compression plots. With a two-tone source it measures IM3 and
IIP3 the same way. A small window with a STOP button runs it, or you can start each run from a script.

## What you need

**Hardware**

- Keysight (Agilent) E8257D PSG signal generator, GPIB address 19
- Keysight (Agilent) E4448A PSA spectrum analyzer, GPIB address 18
- A USB-GPIB adapter (tested with the Keysight 82357B)
- Cables, probes and a thru (for example on an impedance standard substrate) for the reference run
- Optional, for IM3: a Keysight (Agilent) E8267D vector PSG with Option 601 (internal baseband generator), in place of the
  E8257D. It makes both tones itself, so no combiner or second source is needed

The addresses are in `config.py`. The code checks that the instruments answer as an E8257D and an E4448A. For other models,
change those names in `bench.py` and check the SCPI commands there.

**Software (Windows 10 or 11)**

1. [Python 3](https://www.python.org/downloads/windows/) from python.org, tested with 3.13. Keep "tcl/tk and IDLE" ticked in
   the installer, since the window needs tkinter.
2. [Keysight IO Libraries Suite](https://www.keysight.com/find/iosuite). It installs the VISA library and the 82357B driver.
   After installing, the adapter and both instruments should show up in Keysight Connection Expert.
3. [Git](https://git-scm.com/download/win), to clone this repository (or use Code > Download ZIP on GitHub and unzip it).
4. Optional: [VS Code](https://code.visualstudio.com/) with the Python extension, to start runs with its Run button.

## Install

In PowerShell:

```powershell
git clone https://github.com/senturk-mert/rf-test-automation.git
cd rf-test-automation
py -m venv .venv
.venv\Scripts\python -m pip install -r requirements.txt
```

If `py` is not found, use `python -m venv .venv` instead. The virtual environment must be called `.venv` and sit in this
folder, because the scripts check for it. In VS Code, pick
`.venv` as the interpreter (bottom right).

Try it without instruments first:

```powershell
.venv\Scripts\python RUN\DEMO.py
```

This runs a made-up source, analyzer and switch and writes the results to `data_demo`. Then check the GPIB link, which only
asks both instruments who they are and sets nothing:

```powershell
.venv\Scripts\python RUN\0_CHECK_LINK.py
```

## The window

Double-click `START_GUI.bat`, or open `gui.py` in VS Code and press Run.

1. Pick the die and the experiment:
   - ISS thru: both probes on a thru, once per setup and again after any cable or probe change. Reference for every die.
   - Die thru: the thru on the die itself. Reference for that die only, and it also takes out the pads.
   - RF1 on, RF1 off: the switch. It is corrected with the die's own thru or the ISS thru, whichever is newer, and the
     window says which.
2. Choose where to keep the data. It is remembered for next time.
3. Press START, confirm the landing and the bias, and RF goes on.

**STOP** (or Esc) works at any time. It ends the hold at once, or waits for the reading under way (about 2 s), and then
switches RF off. With nothing running it also tells the PSG to switch RF off. Closing the window during a run does the same
first. If the PSG does not confirm RF off, the window says so in red: press RF On/Off on the PSG.

Tick "Demo, no instruments" to try the window without the bench. Demo runs always go to `data_demo`.

## Without the window

Open a file in `RUN`, press Run, check what the terminal says and press Enter.

| File | What it does |
|---|---|
| `0_CHECK_LINK.py` | asks both instruments who they are, sets nothing |
| `1_REF_THRU.py` | both probes on the thru. Do it first, and again after any cable or probe change |
| `die1_THRU.py` ... `die5_THRU.py` | the thru on that die, becomes the reference for that die |
| `die1_ON.py` ... `die5_ON.py` | one die, RF1 on (insertion loss) |
| `die1_OFF.py` ... `die5_OFF.py` | one die, RF1 off (isolation) |
| `DEMO.py` | made-up instruments, shows what the output looks like (`data_demo`) |

For another die, copy a file and rename it, for example `die6_ON.py`. The file name sets the die and the experiment.
To stop a run started this way, click in the terminal and press Ctrl+C. RF goes off and the data stays.

## At the bench

1. PSG -> cable -> probe -> die -> probe -> cable -> PSA.
2. The DC bias of the switch is set by hand before the run starts.
3. Run ON before OFF on the same landing. A probe in the air looks the same as a good OFF state.
4. Set `P_CAP` in `config.py` below what your device can take. The window can only go lower than `P_CAP`.

## What a run does

- 1 to 49 GHz in 3 GHz steps. Points above 50 GHz (`BENCH_FMAX`) are skipped, because the PSG and PSA stop there.
- -15, -10, -5, 0 and 5 dBm, then +1 dB at a time up to `P_CAP` (15 dBm) or until the PSG reports UNLEVELED. Each power is
  held 5 s (0.5 s for the thrus) and then read.
- The power always goes back to -15 dBm before the frequency moves.
- The run stops by itself (RF off) if the first -15 dBm reading does not fit ON or OFF.
- Before anything is sent, the settings are checked: for the thrus and ON, the top power minus the PSA attenuator must stay
  at or below -10 dBm. OFF uses at least 10 dB of attenuation and relies on the isolation of the switch.

All of these numbers are in `config.py`.

## What comes out

In the data folder, `<die>\<experiment>_<date>\`:

- `raw.csv`: every reading, written as it is taken
- `compression.csv`: Pin, Pout, S21 and compression
- `pin_pout.png`: one Pin-Pout plot per frequency, drawn when the run ends
- `compression.png`: Pout against Pin with the linear line and the 1 dB points, compression against Pin, and the 1 dB
  point against frequency, redrawn after every frequency

Next to the dies, `summary.csv` and `summary.png` compare all of them, and `RUN_LOG.md` gets one line per run.

S21 is the die reading minus the reference reading at the same frequency and power, and Pout = Pin + S21. Pin at the die is
an estimate: the reference path loss is split evenly between the input and output sides (`IN_SHARE`). Without a reference,
Pin is the source power and Pout is the PSA reading. The thru and the die runs need the same frequency grid and top power
for the correction to apply.

## IM3 (two tones, E8267D)

Put the E8267D where the E8257D was and tick **Two tones, IM3 (E8267D)** in the window. The E8267D makes two equal tones
`Tone spacing` apart (10 MHz by default). The experiments, START, STOP and the data folder work as before. RF1 off is not
offered with IM3.

- The E8267D is expected at GPIB 19 (`VSG` in `config.py`). Both PSGs leave the factory at 19, so if both stay on the bus,
  give one of them another address.
- Each tone is 3 dB below the E8267D level. Frequencies stop where the upper product would pass 20 GHz (`VSG_FMAX`, Option
  520), which gives 1 to 19 GHz on the default grid.
- At each power the PSA reads both tones and both products (2f1-f2 and 2f2-f1), with 40 dB of attenuation so that its own
  IM3 stays low.
- Run a two-tone ISS thru first, with the same spacing. It gives the loss for Pin and the bench's own IM3 (E8267D + PSA) at
  every level. A die point counts only where its IM3 is 6 dB above that (`IM3_FLOOR_DB`), above the noise and less than
  1 dB compressed. The other points are drawn hollow.
- IIP3 = Pin + |IM3 dBc| / 2 at each counted point, and the number per frequency is their median.

Out, in `<die>\IM3_<experiment>_<date>\`: `raw.csv`, `im3.csv`, `im3.png` (tones and IM3 against Pin per frequency, with
the 1:1 and 3:1 lines through the IIP3) and `im3_overview.png` (IM3 in dBc against Pin, IIP3 and OIP3 against frequency).
The compression summary leaves IM3 runs out.

## Files

| File | What it holds |
|---|---|
| `config.py` | every setting: frequency grid, power steps, hold times, power cap, GPIB addresses, PSA settings, checks |
| `bench.py` | the instruments over GPIB (E8257D, E8267D two-tone, PSA), and the made-up pair for the demo |
| `sweep.py` | one run: the power ladder, the checks, saving |
| `results.py` | analysis and plots |
| `im3.py` | the two-tone IM3 run, its analysis and plots |
| `gui.py` | the window |

## Notes

- Windows only: the code keeps the laptop awake during a run and opens the window through Windows calls.
- Tested with Python 3.13, PyVISA 1.16 and matplotlib 3.11.
