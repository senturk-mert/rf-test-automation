"""All settings of the compression sweep."""

# frequency grid (GHz). Points above BENCH_FMAX (where the PSG and PSA stop) are skipped
F_START, F_STOP, F_STEP = 1, 110, 3
BENCH_FMAX = 50

# source power (dBm): these steps, then +1 dB at a time until the PSG runs out (UNLEVELED) or P_CAP is reached
P_STEPS = [-15, -10, -5, 0, 5]
P_CAP = 15            # highest power the source is ever set to; the window can only go lower
HOLD_S = 5            # every power is held this long before it is read and changed
HOLD_THRU_S = 0.5     # the same for the thrus: nothing in a thru heats up

# instruments (GPIB addresses, Keysight 82357B)
PSG, PSA = 19, 18
SPAN, RBW = 1e6, 1e3
ATT = {"REF": 30, "THRU": 30, "ON": 30, "OFF": 10, "IM3": 40}        # PSA input attenuator (dB)
REF_LEVEL = {"REF": 20, "THRU": 20, "ON": 20, "OFF": -10, "IM3": 20}  # PSA reference level (dBm)

# checks at the lowest power, before any power goes up (S21 in dB, or source to PSA when there is no REF yet)
STATE_SPLIT_DB = -15          # with a REF: ON must read above this, OFF below it
STATE_SPLIT_NOREF_DB = -25    # without a REF (cables and probes included); REF itself must read above it too

IN_SHARE = 0.5        # share of the REF path loss that sits before the die (same kind of cable + probe on both sides)

# IM3 with two tones: the E8267D vector PSG (Option 601 baseband generator, Option 520 = 20 GHz) in place of the E8257D
VSG = 19              # GPIB address of the E8267D. Both PSGs leave the factory at 19: if both are on the bus, give one another
VSG_FMAX = 20         # GHz: frequencies whose upper IM3 product would be above this are skipped
TONE_SPACING_MHZ = 10 # between the two tones; each IM3 product sits one spacing outside its tone
IM3_FLOOR_DB = 6      # a die's IM3 counts only where it is this much above the bench's own (two-tone ISS thru, same level)
