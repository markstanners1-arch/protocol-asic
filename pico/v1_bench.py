"""The v1.0 additions of 18-19 Nov 2026 on the real chip, each rule as a line with its expected and actual value:
  1. ID 0x0034 (version 3, 4 engines); SIG (0x3C) written and read back
  2. the chip's reset from the Pico (GP26 -> rst_n): the host port answers again, SIG reads 0 (the reset arrived)
  3. the power-on clear: every engine was loaded with 64 x `jmp 33` before the reset; after it PADDR reads 0, and
     started at each of the 64 addresses every engine's PC reads 0 (each word is `jmp 0`; an old word sends it to 33);
     an unloaded engine drives nothing (engine pin 0 reads high through the board's pull-up)
  4. LISTEN (MISC[10]): engine B drives engine pin 0 low (drive_low.asm); the Pico (GP1) and engine C (read_pins.asm)
     see 0; LISTEN on: 1 (the pull-up), the engine still running; LISTEN off: 0 again (the program's direction kept)
  5. a stopped engine takes no word: a host TX write to a stopped engine sets its ERR bit 1, ERR stays set while it is
     stopped and through a start, and nothing is echoed once it runs; patched from B (push_789) while stopped, the
     words wait in B (B's RX level 3) with the destination's ERR bit 1, and come out 7 8 9 once it runs
  6. a stopped engine asks for no flag change: its START word `flag set 3` leaves FLAGS 0, `flag clear 3` leaves the
     host's flag 3 set; started, the same word does set flag 3 (the control)
Wiring: the host port (CS, SCK, MOSI, MISO, IRQ, GND) as for regression.py, plus GP1 <- engine pin 0 (regression.py's
lead, read here as a plain input) and GP26 -> the chip's rst_n (on the i9: P2 pin 3). Without the reset lead run
with -Pre "NO_RESET=1": parts 2 and 3 are skipped (and the run says so).
Run:  pwsh D:/ProtocolASIC/pico/run.ps1 -Script v1_bench.py -Seconds 30 -Pre "CHIP_HZ=35_000_000"
Model check (no hardware):  python model/pico_sim.py pico/v1_bench.py CHIP_HZ=35_000_000 [FAULT=name]
"""
import time
from machine import Pin
from chip_host import (Chip, ENG_A, ENG_B, ENG_C, R_PADDR, R_START, R_PC, R_MISC, R_TX, R_RX, R_STATUS, R_SIG,
                       SIGNATURE, ERR_TX_DROPPED, PWORDS, misc_reg)

try:
    CHIP_HZ
except NameError:
    CHIP_HZ = 35_000_000
try:
    NO_RESET
except NameError:
    NO_RESET = 0

EXPECT_ID = 0x0034
# Small programs assembled with model/asm.py (20 Nov 2026), so that the record in programs.py stays generated:
JMP33 = 0x00000021                                    # jmp 33
FLAGS3 = {"words": [0xC0000003, 0x00000001, 0xC0004003],   # flag set 3 / here: jmp here / flag clear 3
          "wrap_bottom": 0, "wrap_top": 2, "side_count": 0, "side_dir": False, "fault": 0, "labels": {"here": 1}}
DRIVE_LOW = {"words": [0x60008001, 0x60000000, 0x00000001],   # programs/drive_low.asm: set pindirs 1; hold0: set pins 0
             "wrap_bottom": 0, "wrap_top": 2, "side_count": 0, "side_dir": False, "fault": 0, "labels": {"hold0": 1}}

chip = Chip(CHIP_HZ, 4_000_000 if CHIP_HZ >= 32e6 else 1_000_000)
pin0 = Pin(1, Pin.IN)                                 # engine pin 0, no pull on the Pico side (the board pulls it up)
errors = 0


def check(what, got, want, fmt="%d"):
    global errors
    ok = got == want
    if not ok:
        errors += 1
    print("  %-66s expect %8s  got %8s  %s" % (what, fmt % want, fmt % got, "ok" if ok else "WRONG"))
    return ok


def status_rx(eng):
    return (chip.read(eng, R_STATUS) >> 4) & 7


def pin_c():
    """Engine pin 0 as engine C sees it. read_pins pushes without blocking, so its 4-word FIFO holds old samples (the
    new ones dropped while it is full): read 4 to make room, then the next one was sampled after those reads."""
    for _ in range(4):
        chip.read(ENG_C, R_RX)
    return chip.read(ENG_C, R_RX) & 1


def stop_all():
    for e in range(n_eng):
        chip.stop(e)
        chip.patch(e, None)
    chip.set_flags(0, 0xFF)


# ---- 1. ID and SIG
cid = chip.chip_id()
n_eng = cid & 15 if (cid >> 4) & 15 == 3 else 4
print("\n==== v1.0 bench checks (LISTEN, stopped engine, power-on clear, SIG): %d MHz ====" % (CHIP_HZ // 1_000_000))
print("-- 1. ID and SIG")
check("ID (version 3, 4 engines)", cid, EXPECT_ID, "0x%04X")
stop_all()
chip.mark_ready()
check("SIG read back after the host writes its signature", chip.read(ENG_A, R_SIG), SIGNATURE, "0x%04X")
check("healthy(): ID and SIG as the host left them", int(chip.healthy(EXPECT_ID)), 1)

# ---- 2 and 3. the chip's reset and the power-on clear
if NO_RESET:
    print("-- 2, 3. SKIPPED: NO_RESET=1 (no lead GP26 -> rst_n); the power-on clear is not checked")
else:
    print("-- 2. the chip's reset from the Pico (GP26 -> rst_n)")
    for e in range(n_eng):                            # every store full of `jmp 33`, PADDR left at 37
        chip.load_program(e, [JMP33] * PWORDS)
        chip.write(e, R_PADDR, 37)
    check("PADDR of engine A before the reset", chip.read(ENG_A, R_PADDR), 37)
    rst = Pin(26, Pin.OUT, value=1)
    rst(0)
    time.sleep_ms(2)
    rst(1)
    time.sleep_ms(2)
    check("ID after the reset (the host port answers)", chip.chip_id(), EXPECT_ID, "0x%04X")
    if not check("SIG after the reset (0: the reset arrived)", chip.read(ENG_A, R_SIG), 0, "0x%04X"):
        print("  (SIG kept: either the reset lead GP26 -> P2 pin 3 is not reaching, or SIG survived a reset)")
    check("healthy() after the reset: False", int(chip.healthy(EXPECT_ID)), 0)
    print("-- 3. the power-on clear (each store was 64 x jmp 33)")
    for e in range(n_eng):
        check("engine %d PADDR after the clear" % e, chip.read(e, R_PADDR), 0)
    for e in range(n_eng):
        pcs = []
        for a in range(PWORDS):
            chip.write(e, R_START, a)
            chip.start(e)
            time.sleep_us(5)
            pcs.append(chip.read(e, R_PC))
            chip.stop(e)
        chip.write(e, R_START, 0)
        bad = [a for a in range(PWORDS) if pcs[a] != 0]
        check("engine %d started at each of 64 addresses: PC 0 (bad: %s)" % (e, bad[:4] if bad else "none"),
              PWORDS - len(bad), PWORDS)
    chip.start(ENG_A)
    time.sleep_ms(1)
    check("an unloaded engine A running drives nothing: engine pin 0 (GP1)", pin0.value(), 1)
    check("... and FLAGS untouched", chip.flags(), 0, "0x%02X")
    chip.stop(ENG_A)

# ---- 4. LISTEN
print("-- 4. LISTEN (MISC[10]): engine B drives engine pin 0 low, engine C reads the pins")
stop_all()
chip.setup(ENG_C, "read_pins", in_base=0)
chip.start(ENG_C)
chip.setup(ENG_B, DRIVE_LOW, set_base=0, set_count=1)
check("B stopped: engine pin 0 at the Pico (GP1), the pull-up", pin0.value(), 1)
chip.start(ENG_B)
time.sleep_ms(1)
check("B drives it low: GP1", pin0.value(), 0)
check("B drives it low: engine C sees", pin_c(), 0)
chip.write(ENG_B, R_MISC, misc_reg(set_count=1, listen=True))
time.sleep_ms(1)
check("MISC read back with LISTEN", chip.read(ENG_B, R_MISC), misc_reg(set_count=1, listen=True), "0x%04X")
check("LISTEN on: GP1 (the pull-up)", pin0.value(), 1)
check("LISTEN on: engine C sees", pin_c(), 1)
check("LISTEN on: B still running", chip.running(ENG_B), 1)
chip.write(ENG_B, R_MISC, misc_reg(set_count=1))
time.sleep_ms(1)
check("LISTEN off: GP1 (B's direction kept, low again)", pin0.value(), 0)
check("LISTEN off: engine C sees", pin_c(), 0)
stop_all()
time.sleep_ms(1)
check("B stopped: GP1 back to the pull-up", pin0.value(), 1)

# ---- 5. a stopped engine takes no word
print("-- 5. a stopped engine takes no word (ERR bit 1, kept while stopped and through a start)")
chip.setup(ENG_C, "fifo_echo")
chip.err(ENG_C, clear=True)
check("C stopped: ERR before", chip.err(ENG_C), 0)
chip.write(ENG_C, R_TX, 0x1234)
check("host TX write to stopped C: C's TX level", chip.read(ENG_C, R_STATUS) & 7, 0)
check("... C's ERR (bit 1: the write dropped)", chip.err(ENG_C), ERR_TX_DROPPED)
chip.stop(ENG_C)
check("... ERR kept after another stop", chip.err(ENG_C), ERR_TX_DROPPED)
chip.start(ENG_C)
time.sleep_ms(1)
check("... ERR kept through the start", chip.err(ENG_C), ERR_TX_DROPPED)
check("C running fifo_echo: nothing echoed (the word was not taken)", status_rx(ENG_C), 0)
chip.stop(ENG_C)
check("C stopped again from running: ERR kept", chip.err(ENG_C), ERR_TX_DROPPED)
chip.err(ENG_C, clear=True)
check("ERR after the host's write of 1s", chip.err(ENG_C), 0)
chip.patch(ENG_C, ENG_B)
chip.setup(ENG_B, "push_789")
chip.start(ENG_B)
time.sleep_ms(1)
check("C patched from B, C stopped: the words wait in B (B's RX level)", status_rx(ENG_B), 3)
check("... C's ERR (bit 1: the patch holds words for it)", chip.err(ENG_C), ERR_TX_DROPPED)
check("... B's ERR", chip.err(ENG_B), 0)
chip.start(ENG_C)
time.sleep_ms(1)
got = [chip.read(ENG_C, R_RX) for _ in range(3)]
check("C started: the host reads B's words through C (7 8 9 as 0x070809)",
      got[0] << 16 | got[1] << 8 | got[2], 0x070809, "0x%06X")
check("... B's RX level after", status_rx(ENG_B), 0)
stop_all()
chip.err(ENG_B, clear=True)
chip.err(ENG_C, clear=True)

# ---- 6. a stopped engine asks for no flag change
print("-- 6. a stopped engine asks for no flag change (START word flag set 3 / flag clear 3)")
chip.setup(ENG_B, FLAGS3, start=0)
check("FLAGS cleared by the host", chip.flags(), 0, "0x%02X")
time.sleep_ms(1)
check("B stopped, START word `flag set 3`: FLAGS", chip.flags(), 0, "0x%02X")
chip.set_flags(0x08)
chip.write(ENG_B, R_START, 2)
time.sleep_ms(1)
check("B stopped, START word `flag clear 3`, host set flag 3: FLAGS", chip.flags(), 0x08, "0x%02X")
check("... B's ERR", chip.err(ENG_B), 0)
chip.set_flags(0, 0x08)
chip.write(ENG_B, R_START, 0)
chip.start(ENG_B)
time.sleep_ms(1)
check("control: B started at `flag set 3`: FLAGS", chip.flags(), 0x08, "0x%02X")
check("control: B parked at here: PC", chip.read(ENG_B, R_PC), 1)
stop_all()
chip.write(ENG_B, R_START, 0)
check("FLAGS at the end", chip.flags(), 0, "0x%02X")
print("\n==== %s (%d problems)%s ====" % ("FAIL" if errors else "PASS", errors,
                                         ", parts 2 and 3 skipped" if NO_RESET else ""))
