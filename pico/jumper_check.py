"""Lead check for the loopback jumper TD+ (engine pin 1: Mojo hole 34, i9 P3 pin 14) -> engine pin 19 (Mojo hole 74, i9 P3
pin 6): engine A holds TD+ high, then low (set pindirs / set pins), engine B reads pins 15-19 (programs/read_pins.asm,
in_base 15) each time. Instruction set v1.0.
Run:  pwsh D:/ProtocolASIC/pico/run.ps1 -Script jumper_check.py -Seconds 15 -Pre "CHIP_HZ=40_000_000"
Model check (no hardware):  python model/pico_sim.py pico/jumper_check.py """
import time
from chip_host import Chip, ENG_A, ENG_B, R_RX, R_SERCFG
try:
    CHIP_HZ
except NameError:
    CHIP_HZ = 40_000_000
chip = Chip(CHIP_HZ, 4_000_000)
print("\n==== jumper check: TD+ (engine pin 1) -> engine pin 19 ====")
bad = 0
chip.setup(ENG_B, "read_pins", in_base=15)
chip.write(ENG_A, R_SERCFG, 0)                   # serialiser off: the program's levels on the pins


def hold(v):
    """set pindirs, 1 (TD+) / set pins, v / here: jmp here   (model/asm.py, v1.0)"""
    return {"words": [0x60008001, 0x60000000 | v, 0x00000002], "wrap_bottom": 0, "wrap_top": 2, "side_count": 0,
            "side_dir": False, "fault": 0, "labels": {}}


for v in (1, 0, 1, 0):
    chip.setup(ENG_A, hold(v), out_base=1, out_count=1, set_base=1, set_count=1)
    chip.start(ENG_A)
    chip.stop(ENG_B); chip.start(ENG_B); time.sleep_ms(5)
    for _ in range(5):
        chip.read(ENG_B, R_RX)                   # older words out (read_pins keeps pushing)
    pins = chip.read(ENG_B, R_RX)
    p19 = (pins >> 4) & 1
    ok = p19 == v
    bad += 0 if ok else 1
    print("  TD+ held %d -> engine pin 19 reads %d  (pins 15-19 = %s)  %s" % (v, p19, bin(pins & 31), "ok" if ok else "WRONG"))
chip.stop(ENG_A); chip.stop(ENG_B)
print("\n==== %s ====" % ("PASS: the jumper connects TD+ to pin 19" if bad == 0 else "FAIL: %d of 4 wrong" % bad))
