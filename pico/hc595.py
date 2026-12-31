"""SPI to a 74HC595 shift register from the Pico (the ESP32 sketch's 's' test, ported for v1.0, 20 Nov 2026).
Engine A runs programs/spi_master.asm (mode 0, MSB first, SCK about 100 kHz) on engine pins 4-7:
  SCK = engine pin 4 -> 595 pin 11 (SRCLK)      MOSI = engine pin 5 -> 595 pin 14 (SER)
  MISO = engine pin 6 <- 595 pin 9 (QH')        CS   = engine pin 7 -> 595 pin 12 (RCLK): the LEDs update on deselect
The 595's serial output comes back on MISO, so every transfer returns the byte sent the transfer before. Engine B runs
programs/measure_pulse.asm on SCK and times its low half (3 engine ticks). 16 known bytes are sent; then one LED walks
along QA..QH twice and the run ends on 0x55 (QA, QC, QE, QG lit), for the eye.
Run:  pwsh D:/ProtocolASIC/pico/run.ps1 -Script hc595.py -Seconds 40 -Pre "CHIP_HZ=35_000_000"
Model check (no hardware):  python model/pico_sim.py pico/hc595.py CHIP_HZ=35_000_000"""
import time
from chip_host import Chip, ENG_A, ENG_B, R_TX, R_RX, R_FILTER
from programs import LABELS

try:
    CHIP_HZ
except NameError:
    CHIP_HZ = 35_000_000
BASE = 4                                              # engine pins 4 SCK, 5 MOSI, 6 MISO, 7 CS
CLKDIV = max(0, round(CHIP_HZ / (6 * 100_000)) - 1)   # SCK = CHIP_HZ / (6 * (CLKDIV + 1)), about 100 kHz
SEQ = [0xA5, 0x3C, 0x81, 0x55, 0x00, 0xFF, 0x01, 0x02, 0x04, 0x08, 0x10, 0x20, 0x40, 0x80, 0x7E, 0xC3]
errors = 0


def check(what, got, want, fmt="0x%02X"):
    global errors
    ok = got == want
    if not ok:
        errors += 1
    print("  %-52s expect %6s  got %6s  %s" % (what, fmt % want, fmt % got, "ok" if ok else "WRONG"))


chip = Chip(CHIP_HZ)
L = LABELS["spi_master"]
chip.stop(ENG_A); chip.stop(ENG_B)
chip.write(ENG_A, R_FILTER, 0)
chip.setup(ENG_A, "spi_master", CLKDIV, out_base=BASE + 1, out_count=1,   # out = MOSI (1 pin)
           set_base=BASE, set_count=4, side_base=BASE, in_base=BASE + 2)   # set_base = SCK (4 pins), side-set SCK, in = MISO
chip.setup(ENG_B, "measure_pulse", 0, in_base=BASE)                        # B times the low pulses on SCK
chip.drain(ENG_A); chip.drain(ENG_B)
chip.start(ENG_B); chip.start(ENG_A)
time.sleep_ms(5)
chip.drain(ENG_B)                                                          # B saw SCK go from floating to driven low


def xfer(b):
    """Select, one byte out on MOSI, deselect (the LEDs update); returns the byte that came back on MISO."""
    chip.write(ENG_A, R_TX, L["select"] << 11); time.sleep_us(50)
    chip.write(ENG_A, R_TX, L["xfer"] << 11 | (b & 0xFF) << 3)
    t = time.ticks_ms()
    while chip.rx_level(ENG_A) == 0:
        if time.ticks_diff(time.ticks_ms(), t) > 100:
            raise OSError("no reply from engine A")
    got = chip.read(ENG_A, R_RX) & 0xFF
    chip.write(ENG_A, R_TX, L["deselect"] << 11); time.sleep_us(50)
    return got


print("==== SPI to a 74HC595 from the Pico: engine A master on engine pins %d-%d, SCK %.1f kHz (clkdiv %d); engine B timing SCK ===="
      % (BASE, BASE + 3, CHIP_HZ / (6 * (CLKDIV + 1)) / 1000, CLKDIV))
got = [xfer(b) for b in SEQ]
lows = []
while chip.rx_level(ENG_B):
    lows.append(chip.read(ENG_B, R_RX))
print("  first transfer returned 0x%02X (whatever the 595 held before)" % got[0])
for i in range(1, len(SEQ)):
    check("transfer %2d sent 0x%02X: returned the byte before" % (i + 1, SEQ[i]), got[i], SEQ[i - 1])
check("the last byte, read back by one more transfer", xfer(0x00), SEQ[-1])
inner = [w for w in lows[1:] if w < 20 * (CLKDIV + 1)]                     # the gaps between transfers are far longer
check("engine B: SCK low time, chip clocks (%d timed)" % len(inner), min(inner) if inner else 0, 3 * (CLKDIV + 1), "%d")
check("engine B: every SCK low time the same", max(inner) if inner else 0, 3 * (CLKDIV + 1), "%d")
for k in range(16):                                                        # for the eye: one LED walking QA..QH, twice
    xfer(1 << (k & 7)); time.sleep_ms(120)
xfer(0x55)
check("0x55 left in the 595 (QA, QC, QE, QG lit)", xfer(0x55), 0x55)
chip.stop(ENG_A); chip.stop(ENG_B)
print("==== %s (%d problems) ====" % ("FAIL" if errors else "PASS", errors))
