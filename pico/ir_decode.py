"""NEC remote decoder from the Pico (v1.0, 16 Nov 2026), a scripted sequence: engine B runs programs/ir_nec.asm on the
receiver module's output (engine pin 1) and pushes each frame as two words (address pair, command pair), or 0xFFFF for
a repeat. The script asks for buttons in turn ("press 1"): each press must give a whole frame with both inverse bytes
right; the second round must give the same codes as the first, button for button, and the three buttons must differ;
holding a button must give its frame and then repeats. Any remote that speaks NEC will do: the codes are not known in
advance, only that they come back the same.
Run:  pwsh D:/ProtocolASIC/pico/run.ps1 -Script ir_decode.py -Seconds 120
Model check (no hardware):  python model/pico_sim.py pico/ir_decode.py CHIP_HZ=2_000_000   (the model presses them)
"""
import time
from chip_host import Chip, ENG_A, ENG_B, R_RX

try:
    BUTTONS
except NameError:
    BUTTONS = ("1", "2", "3")
try:
    CHIP_HZ
except NameError:
    CHIP_HZ = 50_000_000                                      # the Mojo v3; 40_000_000 the Colorlight i9
try:
    WAIT_MS
except NameError:
    WAIT_MS = 15000

chip = Chip(CHIP_HZ)
div = round(CHIP_HZ * 50e-6) - 1
chip.stop(ENG_A)
chip.setup(ENG_B, "ir_nec", div, in_right=True, in_base=1, jmp_pin=1)   # LSB first; in_base and jmp_pin the receiver
chip.drain(ENG_B)
chip.start(ENG_B)
print("==== NEC remote from the Pico: receiver on engine pin 1, tick 50 us (clkdiv %d) ====" % div)
errors = 0


def word(ms):
    t0 = time.ticks_ms()
    while time.ticks_diff(time.ticks_ms(), t0) < ms:
        if chip.rx_level(ENG_B):
            return chip.read(ENG_B, R_RX)
        time.sleep_ms(2)
    return None


def frame(ms):
    """(address pair, command pair) of the next frame, or None."""
    w1 = word(ms)
    if w1 is None or w1 == 0xFFFF:
        return None
    w2 = word(60)                                             # the command pair follows within 36 ms
    return None if w2 is None else (w1, w2)


def inverse_ok(w):
    return (w >> 8) == (~w & 0xFF)


def show(f):
    return "address %02X command %02X" % (f[0] & 0xFF, f[1] & 0xFF) if f else "nothing"


rounds = []
for rnd in (1, 2):
    codes = []
    for b in BUTTONS:
        print("press %s (once, briefly)" % b)
        f = frame(WAIT_MS)
        ok = f is not None and inverse_ok(f[0]) and inverse_ok(f[1])
        errors += not ok
        print("  round %d, button %s: %s   %s" % (rnd, b, show(f), "ok" if ok else "WRONG (no frame, or a bad inverse)"))
        codes.append(f)
        time.sleep_ms(300)
        chip.drain(ENG_B)
    rounds.append(codes)
same = rounds[0] == rounds[1]
distinct = len(set(rounds[0])) == len(BUTTONS)
errors += (not same) + (not distinct)
print("  the second round equals the first, button for button   %s" % ("ok" if same else "WRONG"))
print("  the buttons gave different codes                        %s" % ("ok" if distinct else "WRONG"))

print("press %s and hold it for a second" % BUTTONS[0])
f = frame(WAIT_MS)
reps = 0
while word(200) == 0xFFFF:                                    # repeats every 108 ms while held
    reps += 1
ok = f == rounds[0][0] and reps >= 2
errors += not ok
print("  held %s: %s, then %d repeats   %s" % (BUTTONS[0], show(f), reps, "ok" if ok else "WRONG (want its code, then 2 or more repeats)"))
chip.stop(ENG_B)
print("==== NEC remote %s (%d problems) ====" % ("FAIL" if errors else "PASS", errors))
