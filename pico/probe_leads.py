# probe_leads.py: what each host lead reads at the Pico with its own pull-down, then pull-up, nothing driven.
# "0 1" = follows the pull: nothing is driving that pin (lead out, or the far end is an input / not driving).
# "1 1" = held high by the far end.  "0 0" = held low by the far end (or on ground).
from machine import Pin
import time
NAMES = [(16, "GP16 MISO     (Pico 2 pin 21 -> i9 P2 pin 12)"),
         (17, "GP17 CS       (Pico 2 pin 22 -> i9 P2 pin 15)"),
         (18, "GP18 SCK      (Pico 2 pin 24 -> i9 P2 pin 14)"),
         (19, "GP19 MOSI     (Pico 2 pin 25 -> i9 P2 pin 13)"),
         (20, "GP20 IRQ      (Pico 2 pin 26 -> i9 P2 pin 16)"),
         (26, "GP26 rst_n    (Pico 2 pin 31 -> i9 P2 pin 3)"),
         (1,  "GP1  eng pin0 (Pico 2 pin 2  -> i9 P3 pin 15)"),
         (2,  "GP2  eng pin15(Pico 2 pin 4  -> i9 P3 pin 9)")]
for gp, name in NAMES:
    p = Pin(gp, Pin.IN, Pin.PULL_DOWN); time.sleep_ms(5); a = p.value()
    p = Pin(gp, Pin.IN, Pin.PULL_UP); time.sleep_ms(5); b = p.value()
    p = Pin(gp, Pin.IN)
    print("  %-48s pull-down %d  pull-up %d" % (name, a, b))
print("==== PASS (probe only) ====")
