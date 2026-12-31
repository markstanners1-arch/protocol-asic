"""IR loopback from the Pico, the port of the ESP32 sketch's 't' command. Engine A runs programs/ir_tx.asm and flashes the IR emitter on
engine pin 9 (J4-19 / H14); engine B runs programs/ir_nec.asm on the receiver (engine pin 1, J4-8). Six frames are sent, B's two words
for each are read back and compared with what was sent. The emitter must face the receiver a few cm apart, phones away."""
import time
from chip_host import Chip, ENG_A, ENG_B, R_TX, R_RX, R_STATUS

try:
    CHIP_HZ
except NameError:
    CHIP_HZ = 50_000_000                   # the Mojo v3 (instruction set v1.0); 40_000_000 the Colorlight i9
chip = Chip(CHIP_HZ)
print("ID", "0x%04X" % chip.chip_id())


div_a = round(CHIP_HZ / (3 * 38400)) - 1                      # a third of a 38.4 kHz carrier cycle
div_b = round(CHIP_HZ * 50e-6) - 1                            # the decoder's 50 us tick
chip.setup(ENG_A, "ir_tx", div_a, set_base=9, set_count=1, out_right=True)
chip.setup(ENG_B, "ir_nec", div_b, in_right=True, in_base=1, jmp_pin=1)
chip.drain(ENG_A); chip.drain(ENG_B)
chip.start(ENG_B)
chip.start(ENG_A)
print("==== IR loopback from the Pico: emitter engine pin 9 (clkdiv %d, %.1f kHz) to receiver engine pin 1 ====" % (div_a, CHIP_HZ / (3 * (div_a + 1)) / 1000))

frames = [("address 00 command 45", 0xFF00, 0xBA45),
          ("address 04 command 08 (LG power)", 0xFB04, 0xF708),
          ("address 5A command 3C", 0xA55A, 0xC33C),
          ("all ones", 0xFFFF, 0xFFFF),
          ("all zeros", 0x0000, 0x0000),
          ("raw 2916 5CB7 (the Manhattan's button 1)", 0x2916, 0x5CB7)]
passed = 0
for name, w1, w2 in frames:
    chip.write(ENG_A, R_TX, w1)
    chip.write(ENG_A, R_TX, w2)
    time.sleep_ms(130)                                        # the longest frame is 86 ms
    tx_level = chip.read(ENG_A, R_STATUS) & 0x0F
    rx = chip.rx_level(ENG_B)
    g1 = chip.read(ENG_B, R_RX) if rx >= 1 else 0
    g2 = chip.read(ENG_B, R_RX) if rx >= 2 else 0
    ok = rx == 2 and g1 == w1 and g2 == w2
    passed += ok
    print("  %-42s sent %04X %04X  got %s  %s" % (name, w1, w2, ("%04X %04X" % (g1, g2)) if rx else "nothing", "ok" if ok else
          "WRONG (A's TX FIFO holds %d: %s)" % (tx_level, "A has not sent it" if tx_level else "A sent it")))
    time.sleep_ms(30)
chip.stop(ENG_A)
chip.stop(ENG_B)
print("==== IR loopback %s: %d of %d frames came back exactly ====" % ("PASS" if passed == len(frames) else "FAIL", passed, len(frames)))
