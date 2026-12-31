"""Live levels of engine pins 0-15 as the chip sees them (programs/read_pins.asm on engine B, in_base 0): 1 = high. Prints on every change
and once a second, for 20 s or until Ctrl-C. Handy for checking I2C (pins 2 = SCL, 3 = SDA: both must idle high through the pull-ups)."""
import time
from chip_host import Chip, ENG_A, ENG_B, R_RX

try: BASE
except NameError: BASE = 0
try: CHIP_HZ
except NameError: CHIP_HZ = 40_000_000
chip = Chip(CHIP_HZ)
chip.stop(ENG_A)
chip.setup(ENG_B, "read_pins", in_base=BASE)
chip.drain(ENG_B)
chip.start(ENG_B)
print("==== pins %d..%d as the chip sees them (1 = high), 20 s ====" % (BASE, BASE + 15))
last = None
t0 = time.ticks_ms(); tl = 0
try:
    while time.ticks_diff(time.ticks_ms(), t0) < 20000:
        v = None
        for _ in range(8):
            v = chip.read(ENG_B, R_RX)
        if v != last or time.ticks_diff(time.ticks_ms(), tl) > 1000:
            print("  t=%5d ms  %s   (SCL pin 2 = %d, SDA pin 3 = %d)" % (time.ticks_diff(time.ticks_ms(), t0), "".join(str((v >> i) & 1) for i in range(16)), (v >> 2) & 1, (v >> 3) & 1))
            last = v; tl = time.ticks_ms()
        time.sleep_ms(50)
except KeyboardInterrupt:
    pass
chip.stop(ENG_B)
print("==== done ====")
