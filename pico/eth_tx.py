"""Ethernet frames from engine 0's serialiser into a USB Ethernet adapter (instruction set v1.0), sent from the Pico.
The frame: a minimum broadcast frame (destination ff:ff:ff:ff:ff:ff, source 02:00:00:00:00:01, type 0x88b5, payload
0x30..0x5d, 60 bytes), the FCS computed by the host (the Tiny Tapeout chip has no CRC unit), the preamble and SFD from
the serialiser's hardware preamble; Manchester, differential, end marker, LSB first; programs/eth_tx.asm sends a link
pulse every 16.4 ms between frames (its delays are for a 20 MHz chip clock: tick 50 ns, link pulse 100 ns).
Settings may be set before the file runs:  pico/run.ps1 -Script eth_tx.py -Pre "CHIP_HZ=20_000_000; FRAMES=1000"
    CHIP_HZ     20_000_000 (default: the i9's CLK=20 build, SERDIV 0 = exactly 10 Mbit/s), 40_000_000 (SERDIV 1)
    MODE        'full' (default) 10 Mbit/s: the half-bit must be a whole number of clocks of 50 ns, else FAIL
                'slow' half-bit HALF_US (default 1.0 us, 500 kbit/s), for a logic analyser
                'leads' no frames: TD+ high / TD- low, then TD+ low / TD- high, then both low, HOLD_S (8) seconds each;
                        STEP=1, 2 or 3 holds one of them until the next run (meter at leisure)
    FRAMES      frames to send (default 1000); 0 = no frames, link pulses only, engine A left running (bring the link
                up first: the adapter shows Up, then run again with FRAMES)
    PERIOD_MS   one frame every PERIOD_MS (default 20: more than the 16.4 ms link pulse interval is not needed, a frame
                is itself activity, but the old rule "PERIOD_MS > 17" is kept)
    LEAD_MS     link pulses only for this long before the first frame (default 0)
    LOOP        1 (default): full duplex, the chip's own receiver checks every frame through the jumper TD+ (engine pin
                1) -> engine pin 19 (i9: P3 pin 14 -> P3 pin 6); the jumper may stay in with the adapter connected.
                0: transmit only (no jumper), only the serialiser's state is checked
Pins: TD+ = engine pin 1 (i9 P3 pin 14, D2), TD- = engine pin 2 (i9 P3 pin 13, B1); both low between frames.
Every frame: count and words pushed in one SPI burst; afterwards the serialiser idle with no underrun, and (LOOP) the
frame caught whole. The PC's count: Get-NetAdapterStatistics on the adapter before and after (received broadcast
packets rise by FRAMES). Prints PASS or FAIL for the chip's side.
Model check (no hardware):  python model/pico_sim.py pico/eth_tx.py CHIP_HZ=20_000_000 [FAULT=tx_bit]
"""
import time
from chip_host import (Chip, ENG_A, ENG_B, R_TX, R_STATUS, R_SERCFG, R_SERDIV, R_SERSTAT, R_RXCFG, R_RXGAP, R_RXSTAT,
                       R_RXDATA, SER_KEY)

TDP, RXPIN, FDX = 1, 19, 0x0100
SERCFG = 0x020F                     # enable, Manchester, differential, end marker, hardware preamble; host FCS

try:
    CHIP_HZ
except NameError:
    CHIP_HZ = 20_000_000
try:
    MODE
except NameError:
    MODE = "full"
try:
    HALF_US
except NameError:
    HALF_US = 1.0
try:
    FRAMES
except NameError:
    FRAMES = 1000
try:
    PERIOD_MS
except NameError:
    PERIOD_MS = 20
try:
    LEAD_MS
except NameError:
    LEAD_MS = 0
try:
    LOOP
except NameError:
    LOOP = 1

errors = 0


def check(what, got, want, fmt="0x%04X"):
    global errors
    ok = got == want
    if not ok:
        errors += 1
    print("  %-60s expect %8s  got %8s  %s" % (what, fmt % want, fmt % got, "ok" if ok else "WRONG"))
    return ok


def crc32(data):
    c = 0xFFFFFFFF
    for b in data:
        c ^= b
        for _ in range(8):
            c = (c >> 1) ^ 0xEDB88320 if c & 1 else c >> 1
    return c ^ 0xFFFFFFFF


def words_le(b):
    return [b[i] | (b[i + 1] << 8) for i in range(0, len(b), 2)]


chip = Chip(CHIP_HZ, 4_000_000 if CHIP_HZ >= 32e6 else 1_000_000)
cid = chip.chip_id()

if MODE == "leads":
    try:
        HOLD_S
    except NameError:
        HOLD_S = 8
    print("\n==== lead check: engine A holds engine pins 1 (TD+, i9 P3 pin 14) and 2 (TD-, i9 P3 pin 13) ====")
    print("  chip ID 0x%04X" % cid)
    steps = ((1, "TD+ HIGH, TD- LOW"), (2, "TD+ LOW,  TD- HIGH"), (0, "both LOW"))
    # set pindirs 3 / set pins v / here: jmp here (model/asm.py)
    hold = lambda v: {"words": [0x60008003, 0x60000000 | v, 0x00000002], "wrap_bottom": 0, "wrap_top": 2,
                      "side_count": 0, "side_dir": False, "fault": 0, "labels": {}}
    try:
        STEP
        v, what = steps[STEP - 1]
        chip.setup(ENG_A, hold(v), set_base=TDP, set_count=2)
        chip.write(ENG_A, R_SERCFG, 0)
        chip.start(ENG_A)
        print("  step %d held: %s (until the next run)" % (STEP, what))
        raise SystemExit
    except NameError:
        pass
    t0 = time.ticks_ms()
    for v, what in steps:
        chip.setup(ENG_A, hold(v), set_base=TDP, set_count=2)
        chip.write(ENG_A, R_SERCFG, 0)
        chip.start(ENG_A)
        print("  t = %5.1f s  %s for %d s" % (time.ticks_diff(time.ticks_ms(), t0) / 1000, what, HOLD_S))
        time.sleep(HOLD_S)
    chip.stop(ENG_A)
    print("\n==== PASS (lead check steps sent; read the meter or the scope) ====")
    raise SystemExit

half_s = 50e-9 if MODE == "full" else HALF_US * 1e-6
serdiv = round(CHIP_HZ * half_s) - 1
half_ns = (serdiv + 1) * 1e9 / CHIP_HZ
header = bytes((0xFF,) * 6 + (0x02, 0x00, 0x00, 0x00, 0x00, 0x01, 0x88, 0xB5))
data = header + bytes(range(0x30, 0x30 + 46))
fcs = crc32(data)
frame = data + fcs.to_bytes(4, "little")
words = words_le(frame)
frame_us = (2 * (64 + 16 * len(words)) + 6) * half_ns / 1000
tick_ns = 1e9 / CHIP_HZ
print("\n==== Ethernet frames into the adapter: mode %s, chip %.0f MHz, %s ====" %
      (MODE, CHIP_HZ / 1e6, "checked by the chip's own receiver (jumper P3 14 -> P3 6)" if LOOP else "transmit only"))
print("  chip ID 0x%04X" % cid)
if serdiv < 0 or (MODE == "full" and abs(half_ns - 50) > 0.5):
    print("  10 Mbit/s needs a whole number of clocks per 50 ns half-bit: not possible at %.1f MHz" % (CHIP_HZ / 1e6))
    print("\n==== FAIL (chip clock) ====")
    raise SystemExit
print("  SERDIV %d: half-bit %d clocks = %.1f ns, %.3f Mbit/s; frame on the pair %.1f us (preamble, 64 bytes, TP_IDL)"
      % (serdiv, serdiv + 1, half_ns, 500 / half_ns, frame_us))
print("  link pulse %.0f ns every %.1f ms (eth_tx.asm: 2 ticks; 65535 polls of 5 ticks)" %
      (2 * tick_ns, 65535 * 5 * tick_ns / 1e6))
print("  frame: ff:ff:ff:ff:ff:ff <- 02:00:00:00:00:01, type 0x88b5, 46 bytes 30..5d, FCS 0x%08X (host)" % fcs)

chip.stop(ENG_B)
chip.setup(ENG_A, "eth_tx", out_base=TDP, out_count=2, set_base=TDP, set_count=2, out_right=True, in_right=True)
chip.write(ENG_A, R_SERCFG, SERCFG)
chip.write(ENG_A, R_SERDIV, serdiv)
chip.write(ENG_A, R_RXGAP, 3 * (serdiv + 1))                  # 3/4 bit in half-clocks
check("SERCFG read back (0 = no serialiser in this build)", chip.read(ENG_A, R_SERCFG) & 0x7F, SERCFG & 0x7F)
check("SERDIV read back", chip.read(ENG_A, R_SERDIV), serdiv, "%d")
chip.start(ENG_A)
time.sleep_ms(2)
if LOOP:
    chip.write(ENG_A, R_SERCFG, SERCFG | SER_KEY | FDX)       # keyed: full duplex (the engine must be running)
    check("SERCFG [9:7]: hardware preamble, full duplex in force", (chip.read(ENG_A, R_SERCFG) >> 7) & 7, 0b110, "%d")
check("engine A running, serialiser idle (STATUS [8], [14], [15])", chip.read(ENG_A, R_STATUS) & 0xC100, 0x0100)
if FRAMES == 0:
    print("  no frames: engine A left running, a link pulse every %.1f ms (until the next run)" %
          (65535 * 5 * tick_ns / 1e6))
    raise SystemExit
time.sleep_ms(LEAD_MS)

burst = bytearray(2 + 2 * (1 + len(words)))
c = Chip.cmd(False, ENG_A, R_TX)
burst[0], burst[1] = c >> 8, c & 255
for i, w in enumerate([len(words)] + words):
    burst[2 + 2 * i], burst[3 + 2 * i] = w >> 8, w & 255

print("  sending %d frames, one every %d ms" % (FRAMES, PERIOD_MS))
bad_stat, caught, nothing, wrong_bits, first_bad, first_st = 0, 0, 0, 0, None, None
t_start = time.ticks_ms()
for n in range(FRAMES):
    t0 = time.ticks_ms()
    if LOOP:
        chip.write(ENG_A, R_RXCFG, RXPIN | 0x40 | 0x80)       # pin 19, both clock edges, arm (empties the ring)
    chip.cs(0); time.sleep_us(2)
    chip.spi.write(burst)
    time.sleep_us(2); chip.cs(1)
    time.sleep_us(int(frame_us) + 200)
    while chip.read(ENG_A, R_STATUS) & 0x4000 and time.ticks_diff(time.ticks_ms(), t0) < PERIOD_MS + 100:
        pass
    if chip.read(ENG_A, R_STATUS) & 0xC000 or chip.read(ENG_A, R_SERSTAT) & 0x7F:
        bad_stat += 1
    if LOOP:
        st = chip.read(ENG_A, R_RXSTAT)
        if not st & 1 or st & 2:
            nothing += 1
            if first_st is None:
                first_st = st
        else:
            got = [chip.read(ENG_A, R_RXDATA) for _ in range((st >> 8) & 0x7F)]
            if got == words:
                caught += 1
            else:
                wrong_bits += sum(bin(a ^ b).count("1") for a, b in zip(got, words)) + 16 * abs(len(got) - len(words))
                if first_bad is None:
                    first_bad = got
    while time.ticks_diff(time.ticks_ms(), t0) < PERIOD_MS:
        pass
secs = time.ticks_diff(time.ticks_ms(), t_start) / 1000
print("  %d frames in %.1f s" % (FRAMES, secs))
check("frames with the serialiser busy, underrun or words left after", bad_stat, 0, "%d")
if LOOP:
    check("frames caught whole by the chip's own receiver", caught, FRAMES, "%d")
    if nothing or first_bad is not None:
        print("  no frame caught: %d (first RXSTAT 0x%04X); wrong bits in the others: %d"
              % (nothing, first_st or 0, wrong_bits))
    if first_bad is not None:
        print("  first wrong: " + " ".join("%04x" % w for w in first_bad))
        print("  expected:    " + " ".join("%04x" % w for w in words))
    chip.write(ENG_A, R_SERCFG, SERCFG | SER_KEY)            # back to transmit mode
print("  the PC's side: received broadcast packets on the adapter should have risen by %d" % FRAMES)
chip.start(ENG_A)                                              # left running: link pulses keep the link up
print("\n==== %s (%d problems) ====" % ("FAIL" if errors else "PASS", errors))
