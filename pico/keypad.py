"""4x4 keypad from the Pico (v1.0, 16 Nov 2026), a scripted sequence: engine B runs programs/keypad.asm (columns = engine
pins 4-7, rows = engine pins 16-19 with 10 k pull-ups) and pushes the 16-key map on every change. The script asks for
each key of SEQUENCE in turn ("press 5"): the map must show that key alone, then nothing once it is let go. Every line
is read back against the key asked for, so a crossed column or row lead shows as WRONG with the key it read instead.
Bit 4*(3-c)+r is the key at row r, column c. PASS only if every key came back as asked.
Run:  pwsh D:/ProtocolASIC/pico/run.ps1 -Script keypad.py -Seconds 120
Model check (no hardware):  python model/pico_sim.py pico/keypad.py CHIP_HZ=1_000_000   (the model presses the keys)
"""
import time
from chip_host import Chip, ENG_A, ENG_B, R_RX

KEYS = ("123A", "456B", "789C", "*0#D")                       # [row][column], as printed on the keypad
try:
    SEQUENCE
except NameError:
    SEQUENCE = "123A456B789C*0#D"                             # every key once
try:
    CHIP_HZ
except NameError:
    CHIP_HZ = 50_000_000                                      # the Mojo v3; 40_000_000 the Colorlight i9
try:
    WAIT_MS
except NameError:
    WAIT_MS = 15000                                           # for each press and each release


def bit(key):
    for r, row in enumerate(KEYS):
        if key in row:
            return 1 << (4 * (3 - row.index(key)) + r)


def names(m):
    return "".join("[%s]" % KEYS[b % 4][3 - b // 4] for b in range(15, -1, -1) if m & (1 << b)) or "(nothing)"


chip = Chip(CHIP_HZ)
chip.stop(ENG_A)
chip.setup(ENG_B, "keypad", round(CHIP_HZ * 20e-6) - 1, set_base=4, set_count=4, in_base=16)   # 20 us tick; MSB first in
chip.drain(ENG_B)
chip.start(ENG_B)


def next_map(ms):
    t0 = time.ticks_ms()
    while time.ticks_diff(time.ticks_ms(), t0) < ms:
        if chip.rx_level(ENG_B):
            return chip.read(ENG_B, R_RX)
        time.sleep_ms(2)
    return None


print("==== keypad from the Pico: press each key when asked, then let go ====")
good = 0
for k in SEQUENCE:
    print("press %s" % k)
    m = next_map(WAIT_MS)
    while m == 0:                                             # a release left over from the last key
        m = next_map(WAIT_MS)
    ok = m == bit(k)
    r = next_map(WAIT_MS)
    while r is not None and r != 0:                           # a bounce or a second key: keep reading until let go
        ok = False
        r = next_map(WAIT_MS)
    ok = ok and r == 0
    good += ok
    print("  asked %s: map %s %s, then %s   %s" % (k, "----" if m is None else "%04X" % m, "nothing" if m is None else names(m),
                                                 "let go" if r == 0 else "no release", "ok" if ok else "WRONG"))
chip.stop(ENG_B)
print("==== keypad %s: %d of %d keys as asked ====" % ("PASS" if good == len(SEQUENCE) else "FAIL", good, len(SEQUENCE)))
