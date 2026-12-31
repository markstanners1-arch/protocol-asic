"""The v1.0 instruction set's new parts from the Pico, each rule read back against its expected value (16 Nov 2026):
  1. the ID (version 3) and the debug window (PC, X, Y, ISR, COUNTS while an engine waits and after it has run)
  2. flags: a FLAGS write that sets and clears one flag at once (the set wins); engine B's `wait 1, flag 0, clear`
     (the host's go, cleared by the engine), its `flag set 1, wait` handshake (the host sees flag 1 and B parked on it,
     then clears it), `jmp flag 2` taking the branch; IRQEN: a flag raises IRQ only when enabled, an engine's RX FIFO
     only when its bit is set
  3. group start: engines B, C, D (as many as the chip has) started in one RUN write time from their first clock until
     flag 3: equal counts; started one CTRL write after another: different counts
  4. FIFO patch: C's TX FIFO fed from B's RX FIFO (TXSRC); B pushes 7, 8, 9 and C, echoing, hands them to the host;
     the host's read of B takes nothing (ERR [2] on B), its write to C is dropped (ERR [1] on C); ERR stays set until
     a write of 1s clears it; with the patch off the host feeds C again. ERR [0]: B pushes 11 words without blocking
     into its 4-word RX FIFO
  5. capture (engine 0 with the buffer): B counts on engine pins 2-7, one step every 8 clocks; A, in capture mode,
     samples 16 pins every 2 clocks into its buffer (1024 words on the Tiny Tapeout chip, 64 on the FPGA serialiser
     builds) once the host sets flag 4; when the buffer is full: frame ready, RXWORDS, IRQ; the host reads it back and
     every value must last exactly 4 samples and step by 1
Wiring: the host port only (CS, SCK, MOSI, MISO, IRQ). Engine pins 2-7 are driven by the chip in part 5: nothing else
may drive them (on the i9 they are free: P3, docs/bench_wiring.md section 15).
Run:  pwsh D:/ProtocolASIC/pico/run.ps1 -Script v1_features.py -Seconds 30 -Pre "CHIP_HZ=40_000_000"
Model check (no hardware):  python model/pico_sim.py pico/v1_features.py    (BOARD=mojo3 or BOARD=ser for the FPGA builds)
"""
import time
from chip_host import (Chip, ENG_A, ENG_B, ENG_C, R_RX, R_TX, R_SERCFG, R_RXCFG, R_RXSTAT, R_RXDATA, R_RXWORDS,
                       R_TXSRC, ID_VERSION, SER_KEY, MODE_CAP, MODE_TX, ERR_PUSH_DROPPED, ERR_TX_DROPPED, ERR_RX_EMPTY)
from programs import PROGRAMS

try:
    CHIP_HZ
except NameError:
    CHIP_HZ = 40_000_000

chip = Chip(CHIP_HZ, 4_000_000 if CHIP_HZ >= 32e6 else 1_000_000)
irq = chip.irq
errors = 0


def check(what, got, want, fmt="%d"):
    global errors
    ok = got == want
    if not ok:
        errors += 1
    print("  %-64s %8s  %s" % (what, fmt % got, "ok" if ok else "WRONG, expected " + fmt % want))


def ok_if(what, cond, detail=""):
    global errors
    if not cond:
        errors += 1
    print("  %-64s %s" % (what, "ok" if cond else "WRONG " + detail))


cid = chip.chip_id()
N_ENG = cid & 15
print("\n==== v1.0 features from the Pico: ID 0x%04X, %d engines ====" % (cid, N_ENG))
check("ID: version 3 (v1.0)", (cid >> 4) & 15, ID_VERSION)
for e in range(N_ENG):
    chip.stop(e)
    chip.err(e, clear=True)                 # ERR is kept until the host clears it: start from a clean slate
chip.irq_enable(0, 0xFF)
chip.set_flags(0, 0xFF)

# ---- 1 and 2. flags, the handshake, the debug window, IRQEN
print("\n-- flags and the debug window (engine B: programs/flag_handshake.asm)")
L = PROGRAMS["flag_handshake"]["labels"]
check("FLAGS after clearing all", chip.flags(), 0, "0x%02X")
chip.set_flags(0x81, 0x01)
check("one write sets 0x81 and clears 0x01: the set wins", chip.flags(), 0x81, "0x%02X")
chip.set_flags(0, 0x81)
check("cleared again", chip.flags(), 0, "0x%02X")
chip.setup(ENG_B, "flag_handshake")
chip.start(ENG_B)
time.sleep_ms(1)
d = chip.debug(ENG_B)
check("B waiting for flag 0: PC", d["pc"], 0)
chip.set_flags(0x01)                                             # go
time.sleep_ms(1)
check("B cleared flag 0 and set flag 1 (FLAGS)", chip.flags(), 0x02, "0x%02X")
check("B parked on its handshake: PC", chip.debug(ENG_B)["pc"], 1)
chip.irq_enable(0x02, 0x00)
check("IRQ with flag 1 enabled in IRQEN", irq.value(), 1)
chip.irq_enable(0x00, 0x00)
check("IRQ with no flag enabled", irq.value(), 0)
chip.set_flags(0x04, 0x02)                                       # flag 2 on, flag 1 off: B goes on, takes the branch
time.sleep_ms(1)
check("B's RX FIFO holds its word; IRQ with its engine bit off", irq.value(), 0)
chip.irq_enable(0x00, 1 << ENG_B)
check("IRQ with B's engine bit on", irq.value(), 1)
d = chip.debug(ENG_B)
check("debug window: PC at done", d["pc"], L["done"])
check("debug window: X = 1000 + 234", d["x"], 1234)
check("debug window: Y", d["y"], 0)
check("debug window: ISR and its count, emptied by the push", d["isr"] | d["isr_count"] << 16, 0, "0x%X")
check("jmp flag 2 took the branch: B pushed ~1234", chip.read(ENG_B, R_RX), 0xFB2D, "0x%04X")
check("flag 2 left set (no clear on that jump)", chip.flags(), 0x04, "0x%02X")
chip.set_flags(0x01, 0x04)
chip.stop(ENG_B); chip.start(ENG_B)                              # again with flag 2 clear (flag 0 already set)
time.sleep_ms(1)
chip.set_flags(0, 0x02)
time.sleep_ms(1)
check("flag 2 clear: the other branch, B pushed 1234", chip.read(ENG_B, R_RX), 1234)
check("FLAGS at the end", chip.flags(), 0, "0x%02X")
chip.stop(ENG_B)
chip.irq_enable(0x00, 0xFF)                                      # the reset value: every engine, no flag

# ---- 3. group start
group = list(range(1, N_ENG))
mask = sum(1 << e for e in group)
print("\n-- group start: engines %s time from their first clock to flag 3 (programs/flag_waiter.asm)" % group)


def waiters(start_together):
    for e in group:
        chip.setup(e, "flag_waiter")                              # a tick every clock: a one-clock skew shows
    if start_together:
        chip.run_mask(mask)
    else:
        for e in group:
            chip.start(e)
    run = chip.run_mask()
    time.sleep_us(500)                                            # well under the stopwatch's 65535 at 50 MHz
    chip.set_flags(0x08)
    time.sleep_ms(1)
    counts = [chip.read(e, R_RX) for e in group]
    chip.set_flags(0, 0x08)
    chip.run_mask(0)
    return run, counts


run, counts = waiters(True)
check("RUN read back after the group write", run, mask, "0x%02X")
ok_if("one RUN write: every count equal %s" % counts, len(set(counts)) == 1 and counts[0] > 0)
run, counts = waiters(False)
ok_if("one CTRL write after another: counts differ %s" % counts, len(group) < 2 or len(set(counts)) == len(group))
check("RUN read back after RUN 0", chip.run_mask(), 0, "0x%02X")

# ---- 4. FIFO patch and ERR
SRC, DST = ENG_B, (ENG_C if N_ENG >= 3 else ENG_A)
print("\n-- FIFO patch: engine %d's TX FIFO fed from engine %d's RX FIFO (fifo_echo.asm, push_789.asm)" % (DST, SRC))
chip.setup(DST, "fifo_echo")
chip.patch(DST, SRC)
check("TXSRC read back", chip.read(DST, R_TXSRC), 8 | SRC, "0x%X")
chip.start(DST)
chip.setup(SRC, "push_789")
chip.start(SRC)
time.sleep_ms(1)
got = [chip.read(DST, R_RX) for _ in range(3)]
ok_if("the host reads 7 8 9 from engine %d: %s" % (DST, got), got == [7, 8, 9])
check("ERR of both before any wrong access", chip.err(SRC) | chip.err(DST) << 4, 0, "0x%02X")
check("the host's read of the patched source reads 0", chip.read(SRC, R_RX), 0)
check("... and sets the source's ERR [2]", chip.err(SRC), ERR_RX_EMPTY)
chip.write(DST, R_TX, 0x1234)
time.sleep_ms(1)
check("the host's write to the patched engine is dropped: nothing echoed", chip.rx_level(DST), 0)
check("... and sets its ERR [1]", chip.err(DST), ERR_TX_DROPPED)
check("ERR stays set until cleared", chip.err(DST, clear=True), ERR_TX_DROPPED)
check("ERR after a write of 1s", chip.err(DST), 0)
chip.patch(DST, None)
chip.write(DST, R_TX, 0x0055)
time.sleep_ms(1)
check("patch off: the host feeds the engine again (echo)", chip.read(DST, R_RX), 0x0055, "0x%04X")
chip.stop(DST)
chip.err(SRC, clear=True)
chip.setup(SRC, "push_noblock")
chip.start(SRC)
time.sleep_ms(1)
check("push noblock into a full RX FIFO: ERR [0]", chip.err(SRC), ERR_PUSH_DROPPED)
got = [chip.read(SRC, R_RX) for _ in range(4)]
ok_if("the four words kept: %s" % got, got == [10, 9, 8, 7])
chip.stop(SRC)

# ---- 5. capture
print("\n-- capture: engine A samples pins 0-15 every 2 clocks into its buffer; B counts on pins 2-7 every 8 clocks")
if not chip.read(ENG_A, R_SERCFG) and cid == 0x0033:
    print("  (this build has no buffer on engine 0: skipped)")
else:
    TT = cid == 0x0034
    N = 1024 if TT else 64
    chip.setup(ENG_B, "count_out", out_base=2, out_count=6)
    chip.setup(ENG_A, "capture16", in_base=0)
    chip.start(ENG_A)
    chip.write(ENG_A, R_SERCFG, SER_KEY | MODE_CAP << 7)          # the mode: only while the engine runs and is idle
    check("SERCFG [8:7]: capture in force", (chip.read(ENG_A, R_SERCFG) >> 7) & 3, MODE_CAP)
    chip.write(ENG_A, R_RXCFG, 0x80)                              # arm: empty the buffer
    check("RXSTAT before: not ready", chip.read(ENG_A, R_RXSTAT) & 1, 0)
    chip.start(ENG_B)
    time.sleep_ms(1)
    chip.set_flags(0x10)                                          # flag 4: A starts sampling
    time.sleep_ms(2)
    check("RXSTAT: frame ready (the buffer full)", chip.read(ENG_A, R_RXSTAT) & 3, 1)
    check("RXWORDS", chip.read(ENG_A, R_RXWORDS), N)
    check("IRQ (engine A's frame ready)", irq.value(), 1)
    chip.stop(ENG_B)
    v = [(chip.read(ENG_A, R_RXDATA) >> 2) & 63 for _ in range(N)]
    steps = [(v[i + 1] - v[i]) % 64 for i in range(N - 1)]
    runs, n = [], 1
    for s in steps:
        if s == 0:
            n += 1
        else:
            runs.append(n)
            n = 1
    inner = runs[1:]                                              # the first run starts wherever the count was
    ok_if("every step 0 or +1 (%d samples, %d steps)" % (N, steps.count(1)), all(s in (0, 1) for s in steps))
    ok_if("every value held exactly 4 samples (runs %s)" % sorted(set(inner)), inner and set(inner) == {4},
          "first odd run at %s" % next((i for i, r in enumerate(inner) if r != 4), None))
    chip.write(ENG_A, R_SERCFG, SER_KEY | MODE_TX << 7)           # idle: back to transmit
    check("SERCFG [8:7]: back to transmit", (chip.read(ENG_A, R_SERCFG) >> 7) & 3, MODE_TX)
    chip.stop(ENG_A)
chip.set_flags(0, 0xFF)
print("\n==== %s (%d problems) ====" % ("FAIL" if errors else "PASS", errors))
