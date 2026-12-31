"""Full duplex on engine A, on real wires: a jumper from TD+ (engine pin 1) to engine pin 19 (instruction set v1.0).
Engine A, in full duplex with the hardware preamble, sends a frame from its transmit ring while its own receiver catches
it from pin 19 into the receive ring; the received words are read from RXDATA (0x37) and checked word for word.
  A. 10 Mbit/s (40 MHz, SERDIV 1): a short frame, 14 words + FCS, all in the ring before it starts (one transaction)
  B. a frame longer than the transmit ring, the host topping the ring up as the level allows: on the Mojo a full
     Ethernet frame (30 words + FCS) through the 16-word ring at 20 kbit/s (SERDIV 999); on the Tiny Tapeout chip 600
     words + FCS through the 512-word ring at 625 kbit/s (SERDIV 31)
  C. the rules: a keyed mode change while B's frame goes out is refused; a write without the key changes nothing; idle
     again, the change back to transmit is taken
Two boards, told apart by the chip ID:
- Colorlight i9, the Tiny Tapeout chip (ID 0x0034): no CRC unit, so the host computes the FCS and sends it as the last
  two words (SERCFG without CRC append); rings 512 + 512. Jumper P3 pin 14 (engine pin 1) -> P3 pin 6 (engine pin 19).
- Mojo (ID 0x0032, build.sh ser clk40): the CRC unit appends the FCS; rings 16 + 48. Jumper hole 34 -> hole 74.
Prints PASS or FAIL.
Run:  pwsh D:/ProtocolASIC/pico/run.ps1 -Script fdx_loop.py -Seconds 60 -Pre "CHIP_HZ=40_000_000"
Model check (no hardware):  python model/pico_sim.py pico/fdx_loop.py     (the Mojo: add BOARD=ser)
"""
import time
from chip_host import (Chip, ENG_A, ENG_B, R_STATUS, R_TX, R_SERCFG, R_SERDIV, R_SERSTAT, R_CRCPOLY_LO, R_CRCPOLY_HI,
                       R_CRCINIT_LO, R_CRCINIT_HI, R_RXCFG, R_RXGAP, R_RXSTAT, R_RXDATA, R_SERLEVEL, R_RXWORDS, SER_KEY)

TDP, RXPIN = 1, 19
KEY = SER_KEY                                    # 101 in SERCFG [15:13]
FDX = 0x0100                                     # SERCFG [8]
try:
    CHIP_HZ
except NameError:
    CHIP_HZ = 40_000_000

errors = 0


def check(what, got, want, fmt="0x%04X"):
    global errors
    ok = got == want
    if not ok:
        errors += 1
    print("  %-60s %s  %s" % (what, fmt % got, "ok" if ok else "WRONG, expected " + fmt % want))


def crc32(data):
    c = 0xFFFFFFFF
    for b in data:
        c ^= b
        for _ in range(8):
            c = (c >> 1) ^ 0xEDB88320 if c & 1 else c >> 1
    return c ^ 0xFFFFFFFF


def words_of(b):
    return [b[i] | (b[i + 1] << 8) for i in range(0, len(b), 2)]


chip = Chip(CHIP_HZ, 4_000_000 if CHIP_HZ >= 32e6 else 1_000_000)
CHIP_ID = chip.chip_id()
TT = CHIP_ID == 0x0034                           # the Tiny Tapeout chip (on the i9): no CRC unit, 512 + 512 words
RING = 512 if TT else 16
# enable, Manchester, differential, end marker, hardware preamble [9]; with the CRC unit also CRC append, complement,
# CRC watches SER
SERCFG = 0x020F if TT else 0x027F
print("\n==== full duplex on engine A, loopback TD+ (engine pin 1) -> engine pin 19, %s ====" % (
    "P3 pin 14 -> P3 pin 6 (i9)" if TT else "hole 34 -> hole 74 (Mojo)"))
print("  chip ID 0x%04X" % CHIP_ID)
chip.stop(ENG_B)


def setup(serdiv):
    chip.setup(ENG_A, "eth_tx", out_base=TDP, out_count=2, set_base=TDP, set_count=2, out_right=True, in_right=True)
    chip.write(ENG_A, R_SERCFG, SERCFG)
    chip.write(ENG_A, R_SERDIV, serdiv)
    if not TT:
        chip.write(ENG_A, R_CRCPOLY_LO, 0x8320); chip.write(ENG_A, R_CRCPOLY_HI, 0xEDB8)
        chip.write(ENG_A, R_CRCINIT_LO, 0xFFFF); chip.write(ENG_A, R_CRCINIT_HI, 0xFFFF)
    chip.write(ENG_A, R_RXGAP, 3 * (serdiv + 1))                # 3/4 bit in half-clocks
    chip.start(ENG_A)
    time.sleep_ms(2)
    chip.write(ENG_A, R_SERCFG, SERCFG | KEY | FDX)              # keyed: full duplex (the engine must be running)
    check("SERCFG [9:7]: hardware preamble, full duplex in force", (chip.read(ENG_A, R_SERCFG) >> 7) & 7, 0b110, "%d")
    chip.write(ENG_A, R_RXCFG, RXPIN | 0x40 | 0x80)              # pin 19, both clock edges, arm
    check("RXSTAT: the receiver on, nothing yet", chip.read(ENG_A, R_RXSTAT), 0x8000)


def read_frame(n):
    return [chip.read(ENG_A, R_RXDATA) for _ in range(n)]


def frame_words(data):
    """The words the host queues after the count: the data, and on the Tiny Tapeout chip the FCS it computed."""
    return words_of(data + crc32(data).to_bytes(4, "little")) if TT else words_of(data)


# ---- A. 10 Mbit/s, a frame that fits the ring
try:
    SERDIV_A
except NameError:
    SERDIV_A = max(0, round(CHIP_HZ / 20e6) - 1)   # 10 Mbit/s: 1 at 40 MHz, 0 at 20 MHz (35 MHz: 1, 8.75 Mbit/s)
print("\n-- A. %.2f Mbit/s (SERDIV %d), 14 words + FCS, all in the ring before it starts"
      % (CHIP_HZ / 2e6 / (SERDIV_A + 1), SERDIV_A))
setup(SERDIV_A)
data = bytes((0xFF,) * 6 + (0x02, 0x00, 0x00, 0x00, 0x00, 0x01, 0x88, 0xB5)) + bytes(range(0x30, 0x30 + 14))
want = words_of(data + crc32(data).to_bytes(4, "little"))
fw = frame_words(data)
chip.write_burst(ENG_A, R_TX, [len(fw)] + fw)                    # one transaction: the count, then the words
time.sleep_ms(5)
check("SERSTAT after the frame (level, busy, underrun)", chip.read(ENG_A, R_SERSTAT), 0)
st = chip.read(ENG_A, R_RXSTAT)
check("RXSTAT: receiver on, words, ready", st & 0xFF01, 0x8000 | (len(want) << 8) | 1)
got = read_frame(len(want))
check("received words equal the frame sent (destination to FCS)", int(got == want), 1, "%d")
if got != want:
    print("  got  " + " ".join("%04x" % w for w in got))
    print("  want " + " ".join("%04x" % w for w in want))

# ---- B and C. a frame longer than the transmit ring, the host topping it up; the rules while it goes out
if TT:
    SERDIV_B, PAYLOAD = 255, 1186                 # 600 words + FCS through the 512-word rings at 78 kbit/s
else:
    SERDIV_B, PAYLOAD = 999, 46                   # a full Ethernet frame, 30 words + FCS, through 16 words at 20 kbit/s
print("\n-- B. %d words + FCS at SERDIV %d, the host topping up the %d-word ring" % ((14 + PAYLOAD) // 2, SERDIV_B, RING))
setup(SERDIV_B)
data = bytes((0xFF,) * 6 + (0x02, 0x00, 0x00, 0x00, 0x00, 0x01, 0x88, 0xB5)) + bytes((0x30 + i) & 0xFF for i in range(PAYLOAD))
want = words_of(data + crc32(data).to_bytes(4, "little"))
fw = frame_words(data)
feed = [len(fw)] + fw
got = []


def take(got):
    """Read the received words as they come (RXWORDS counts them): the frame is longer than the receive ring on the
    Tiny Tapeout chip."""
    n = chip.read(ENG_A, R_RXWORDS)
    while len(got) < n:
        got.append(chip.read(ENG_A, R_RXDATA))


peak, tried = 0, False
t0 = time.ticks_ms()
while feed and time.ticks_diff(time.ticks_ms(), t0) < 3000:
    lvl = chip.read(ENG_A, R_SERLEVEL)            # the level, not saturated at 127
    peak = max(peak, lvl)
    if lvl < RING:
        chip.write(ENG_A, R_TX, feed.pop(0))
    take(got)
    if not tried and len(feed) < 10:                              # C. mid-frame: a keyed change, and one without the key
        tried = True
        chip.write(ENG_A, R_SERCFG, SERCFG | KEY)                   # keyed: back to transmit, while sending
        st = chip.read(ENG_A, R_RXSTAT)
        check("C. keyed change while the frame goes out: refused flag", (st >> 3) & 1, 1, "%d")
        chip.write(ENG_A, R_SERCFG, SERCFG | 0x0080)                # bit 7 without the key
        check("C. still full duplex after both", (chip.read(ENG_A, R_SERCFG) >> 7) & 3, 2, "%d")
t0 = time.ticks_ms()
while chip.read(ENG_A, R_STATUS) & 0x4000 and time.ticks_diff(time.ticks_ms(), t0) < 2000:
    take(got)
time.sleep_ms(5)
check("transmit ring level never above %d (peak %d)" % (RING, peak), int(peak <= RING), 1, "%d")
check("all words fed, frame sent, no underrun (words left, STATUS [15:14])",
      "%d %d" % (len(feed), chip.read(ENG_A, R_STATUS) >> 14), "0 0", "%s")
st = chip.read(ENG_A, R_RXSTAT)
check("RXSTAT: receiver on, no overrun, ready", st & 0x8003, 0x8001)
check("RXWORDS: the words received", chip.read(ENG_A, R_RXWORDS), len(want), "%d")
take(got)
check("received words equal the frame sent (destination to FCS)", int(got == want), 1, "%d")
if got != want:
    bad = [i for i in range(min(len(got), len(want))) if got[i] != want[i]]
    print("  %d words got, %d wanted; first differences at %s" % (len(got), len(want), bad[:8]))
chip.write(ENG_A, R_SERCFG, SERCFG | KEY)                         # C. idle now: back to transmit
check("C. idle: the keyed change back to transmit is taken", (chip.read(ENG_A, R_SERCFG) >> 7) & 3, 0, "%d")
chip.stop(ENG_A)
print("\n==== %s (%d problems) ====" % ("FAIL" if errors else "PASS", errors))
