"""Bit errors at the pin, measured by the chip's own receiver (instruction set v1.0): engine A sends the same short frame
at 10 Mbit/s REPEAT times in full duplex, its receiver catches each one from a jumper TD+ (engine pin 1) -> engine pin 19,
and every frame is compared word for word. The RJ45 lead to the adapter may stay connected: this tells whether the frames
leave the chip's pin correct, apart from the cable and the network card.
The FCS is computed by the host and the preamble is the serialiser's hardware preamble (SERCFG 0x020F), as on the Tiny
Tapeout chip, which has no CRC unit.
Boards: Colorlight i9 (the Tiny Tapeout chip, ID 0x0034): jumper P3 pin 14 (engine pin 1) -> P3 pin 6 (engine pin 19);
the CLK=20 build gives exactly 10 Mbit/s at SERDIV 0, the 40 MHz build at SERDIV 1. Mojo `ser clk40`: hole 34 -> hole 74.
Settings: CHIP_HZ (default 20_000_000), REPEAT (default 500), SERDIV (default: the nearest to 10 Mbit/s).
Run:  pwsh D:/ProtocolASIC/pico/run.ps1 -Script eth_loop_rate.py -Seconds 60 -Pre "CHIP_HZ=20_000_000"
Model check (no hardware):  python model/pico_sim.py pico/eth_loop_rate.py CHIP_HZ=20_000_000 [FAULT=rx_bit]
"""
import time
from chip_host import (Chip, ENG_A, ENG_B, R_TX, R_STATUS, R_SERCFG, R_SERDIV, R_RXCFG, R_RXGAP, R_RXSTAT, R_RXDATA,
                       SER_KEY)

TDP, RXPIN, FDX, SERCFG = 1, 19, 0x0100, 0x020F
try:
    CHIP_HZ
except NameError:
    CHIP_HZ = 20_000_000
try:
    REPEAT
except NameError:
    REPEAT = 500
try:
    SERDIV
except NameError:
    SERDIV = max(0, round(CHIP_HZ / 20e6) - 1)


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
mbit = CHIP_HZ / 2e6 / (SERDIV + 1)
print("\n==== bit errors at the pin: %d frames at %.3f Mbit/s (SERDIV %d, %.0f MHz), TD+ (engine pin 1) -> engine pin 19 ===="
      % (REPEAT, mbit, SERDIV, CHIP_HZ / 1e6))
print("  chip ID 0x%04X" % chip.chip_id())
chip.stop(ENG_B)
chip.setup(ENG_A, "eth_tx", out_base=TDP, out_count=2, set_base=TDP, set_count=2, out_right=True, in_right=True)
chip.write(ENG_A, R_SERCFG, SERCFG)
chip.write(ENG_A, R_SERDIV, SERDIV)
chip.write(ENG_A, R_RXGAP, 3 * (SERDIV + 1))                   # 3/4 bit in half-clocks
chip.start(ENG_A)
time.sleep_ms(2)
chip.write(ENG_A, R_SERCFG, SERCFG | SER_KEY | FDX)            # keyed: full duplex (the engine must be running)
mode_ok = ((chip.read(ENG_A, R_SERCFG) >> 7) & 7) == 0b110
print("  full duplex with the hardware preamble in force: %s" % ("ok" if mode_ok else "WRONG"))

data = bytes((0xFF,) * 6 + (0x02, 0x00, 0x00, 0x00, 0x00, 0x01, 0x88, 0xB5)) + bytes(range(0x30, 0x30 + 14))
want = words_of(data + crc32(data).to_bytes(4, "little"))
burst = bytearray(2 + 2 * (1 + len(want)))
c = Chip.cmd(False, ENG_A, R_TX)
burst[0], burst[1] = c >> 8, c & 255
for i, w in enumerate([len(want)] + want):
    burst[2 + 2 * i], burst[3 + 2 * i] = w >> 8, w & 255

good, nothing, bad_bits, under, first_bad = 0, 0, 0, 0, None
for n in range(REPEAT):
    chip.write(ENG_A, R_RXCFG, RXPIN | 0x40 | 0x80)              # pin 19, both clock edges, arm
    chip.cs(0); time.sleep_us(2); chip.spi.write(burst); time.sleep_us(2); chip.cs(1)
    time.sleep_ms(2)
    if chip.read(ENG_A, R_STATUS) & 0xC000:                      # still busy, or an underrun
        under += 1
    st = chip.read(ENG_A, R_RXSTAT)
    if not st & 1 or st & 2:
        nothing += 1
        continue
    got = [chip.read(ENG_A, R_RXDATA) for _ in range((st >> 8) & 0x7F)]
    if got == want:
        good += 1
    else:
        bad_bits += sum(bin(a ^ b).count("1") for a, b in zip(got, want)) + 16 * abs(len(got) - len(want))
        if first_bad is None:
            first_bad = got
print("  frames received word for word: %d of %d; no frame seen: %d; wrong bits in the others: %d; busy/underrun: %d"
      % (good, REPEAT, nothing, bad_bits, under))
if first_bad is not None:
    print("  first wrong: " + " ".join("%04x" % w for w in first_bad))
    print("  expected:    " + " ".join("%04x" % w for w in want))
chip.write(ENG_A, R_SERCFG, SERCFG | SER_KEY)                  # back to transmit mode
chip.stop(ENG_A)
print("\n==== %s ====" % ("PASS" if good == REPEAT and mode_ok and not under else "FAIL"))
