"""Modbus RTU master over RS-485 to a two-relay, two-input relay board (24 Nov 2026).
Engine A runs programs/uart_tx_de.asm: TX on engine pin TX_PIN, the transceiver's driver enable (DE) on TX_PIN + 1,
high from one bit time before the first start bit to the end of the last stop bit. Engine B runs programs/uart_rx.asm on
RX_PIN. The host builds each frame and its CRC-16, keeps engine A's TX FIFO fed so the frame goes out with no gap, and
checks every reply byte for byte: framing flag, address, function, CRC.
  1. find the board: read the relays (function 01) at ADDR and BAUD; if silent, the other rates and address 1 are tried
  2. both relays off, then relay 1 on, relay 2 on, relay 1 off, relay 2 off (function 05), each read back (function 01)
  3. a frame with a wrong CRC and a frame for another address: both must get no answer
  4. the inputs (function 02): nothing connected, then 12 V on IN1, off, on IN2, off, as the printed lines ask
An auto-direction adapter needs no DE lead; whether the adapter returns our own bytes is found in step 1 and allowed for.
Settings before the file runs: CHIP_HZ, TX_PIN (8; DE = TX_PIN + 1), RX_PIN (16), ADDR (255), BAUD (9600),
INPUTS (1; 0 leaves step 4 out), PAUSE_MS (600: the wait after each relay change, for the ear).
Run:  pwsh D:/ProtocolASIC/pico/run.ps1 -Script modbus_relay.py -Seconds 120 -Pre "CHIP_HZ=35_000_000"
Model check (no hardware):  python model/pico_sim.py pico/modbus_relay.py CHIP_HZ=35_000_000  [RIG=auto] [ECHO=1]"""
import time
from chip_host import Chip, ENG_A, ENG_B, R_TX, R_RX, R_STATUS, R_FILTER

try:
    CHIP_HZ
except NameError:
    CHIP_HZ = 35_000_000
try:
    TX_PIN
except NameError:
    TX_PIN = 8
try:
    RX_PIN
except NameError:
    RX_PIN = 16
try:
    ADDR
except NameError:
    ADDR = 255
try:
    BAUD
except NameError:
    BAUD = 9600
try:
    INPUTS
except NameError:
    INPUTS = 1
try:
    PAUSE_MS
except NameError:
    PAUSE_MS = 600
try:
    IN_WAIT_MS
except NameError:
    IN_WAIT_MS = 30000      # how long step 4 waits for each lead change

FIFO = 4                    # words in an engine's TX and RX FIFOs
errors = 0
echo = None                 # the adapter returns our own bytes: found in step 1
chip = Chip(CHIP_HZ)


def crc16(data):
    c = 0xFFFF
    for b in data:
        c ^= b
        for _ in range(8):
            c = (c >> 1) ^ 0xA001 if c & 1 else c >> 1
    return c


def frame(addr, fn, a, v):
    """address, function, two 16-bit numbers high byte first, then the CRC low byte first."""
    f = bytes((addr, fn, a >> 8, a & 255, v >> 8, v & 255))
    c = crc16(f)
    return f + bytes((c & 255, c >> 8))


def hexs(b):
    return " ".join("%02X" % x for x in b) if b else "nothing"


def check(what, got, want):
    global errors
    ok = got == want
    if not ok:
        errors += 1
    print("  %-58s expect %-24s got %-24s %s" % (what, want, got, "ok" if ok else "WRONG"))
    return ok


def setup(baud):
    div = round(CHIP_HZ / (8.0 * baud)) - 1
    chip.stop(ENG_A); chip.stop(ENG_B)
    chip.write(ENG_A, R_FILTER, 0)
    chip.setup(ENG_B, "uart_rx", div, in_right=True, in_base=RX_PIN, jmp_pin=RX_PIN)
    chip.setup(ENG_A, "uart_tx_de", div, out_base=TX_PIN, out_count=1, set_base=TX_PIN, set_count=2,
               side_base=TX_PIN, out_right=True)
    chip.err(ENG_A, True); chip.err(ENG_B, True)
    chip.start(ENG_A)                                   # TX high and DE low before the receiver listens
    time.sleep_ms(5)
    chip.start(ENG_B)
    time.sleep_ms(5)
    chip.drain(ENG_B)
    return div


def exchange(req, baud=None, wait_ms=300):
    """Send one frame and collect what comes back: (bytes, every byte's framing flag good). Our own bytes, where the
    adapter returns them, are taken off the front. The reply is over after 8 character times of silence."""
    baud = baud or BAUD
    quiet = max(4, 80000 // baud + 2)                   # ms: 8 character times, and the host's own slack
    chip.drain(ENG_B)
    got = []

    def pump():
        n = (chip.read(ENG_B, R_STATUS) >> 4) & 7
        for _ in range(n):
            got.append(chip.read(ENG_B, R_RX))
        return n

    for b in req:
        while chip.tx_level(ENG_A) >= FIFO:
            pump()
        chip.write(ENG_A, R_TX, b)
        pump()
    t0 = time.ticks_ms()
    out_ms = len(req) * 10000 // baud + 2               # the frame is still going out for this long
    last = t0
    while True:
        now = time.ticks_ms()
        if pump():
            last = now
        else:
            time.sleep_us(200)                          # well inside a byte time at any rate used here
        own = len(req) if echo else 0
        if echo is None:                                # step 1: not yet known, so listen for the whole wait
            if time.ticks_diff(now, t0) > out_ms + wait_ms:
                break
        elif len(got) > own:
            if time.ticks_diff(now, last) > quiet:
                break
        elif time.ticks_diff(now, t0) > out_ms + wait_ms:
            break
    flags = all(w & 0x100 for w in got)
    data = bytes(w & 0xFF for w in got)
    if echo is None:
        return data, flags
    if echo:
        if data[:len(req)] != req:
            return data, False
        data = data[len(req):]
    return data, flags


def good(reply, flags, addr, fn, n):
    """A whole reply of n bytes from addr for function fn, every framing flag good and the CRC right."""
    return (flags and len(reply) == n and reply[0] == addr and reply[1] == fn
            and crc16(reply[:-2]) == (reply[-2] | reply[-1] << 8))


def read_bits(fn):
    """Function 01 (relays) or 02 (inputs), eight bits from 0: the byte, or None with the reason printed."""
    r, fl = exchange(frame(ADDR, fn, 0, 8))
    if good(r, fl, ADDR, fn, 6) and r[2] == 1:
        return r[3]
    print("      function %02X: bad reply: %s%s" % (fn, hexs(r), "" if fl else " (framing error)"))
    return None


def bits_text(v):
    return "none" if v is None else "{:02b}".format(v & 3)


def relay(n, on):
    req = frame(ADDR, 5, n - 1, 0xFF00 if on else 0)
    r, fl = exchange(req)
    check("relay %d %s: the board repeats the frame" % (n, "ON " if on else "OFF"), hexs(r) if fl else hexs(r) + " (framing)", hexs(req))


print("\n==== Modbus RTU over RS-485: engine A TX pin %d, DE pin %d; engine B RX pin %d; relay board at address %d, %d baud ===="
      % (TX_PIN, TX_PIN + 1, RX_PIN, ADDR, BAUD))
print("  chip ID 0x%04X" % chip.chip_id())

# ---- 1. find the board
print("-- 1. find the board")
found = None
for baud, addr in [(BAUD, ADDR)] + [(b, a) for b in (9600, 4800, 19200) for a in (255, 1) if (b, a) != (BAUD, ADDR)]:
    div = setup(baud)
    req = frame(addr, 1, 0, 8)
    echo = None
    raw, fl = exchange(req, baud)
    if len(raw) > len(req) and raw[:len(req)] == req:
        echo, reply = True, raw[len(req):]
    elif raw == req:
        echo, reply = True, b""
    else:
        echo, reply = False, raw
    ok = good(reply, fl, addr, 1, 6)
    print("  %5d baud (clkdiv %d), address %3d: sent %s, back %s%s"
          % (baud, div, addr, hexs(req), hexs(reply), "" if fl else " (framing error)"))
    if ok:
        found = (baud, addr)
        break
check("the board answers function 01", "%d baud, address %d" % found if found else "no answer", "%d baud, address %d" % (BAUD, ADDR))
if not found:
    chip.stop(ENG_A); chip.stop(ENG_B)
    print("==== FAIL: no Modbus reply at any rate or address tried (%d problems) ====" % errors)
    raise SystemExit
BAUD, ADDR = found
print("  the adapter returns our own bytes: %s" % ("yes (taken off the front of each reply)" if echo else "no"))

try:
    WANT                                                # WANT = "01": read the inputs once and check them against it
    check("the inputs now: IN2, IN1", bits_text(read_bits(2)), WANT)
    chip.stop(ENG_A); chip.stop(ENG_B)
    print("==== %s (%d problems) ====" % ("FAIL" if errors else "PASS", errors))
    raise SystemExit
except NameError:
    pass
try:
    ONLY                                                # ONLY = 1 or 2: that relay alone on for 5 s, to see which it is
    relay(1, False); relay(2, False)
    relay(ONLY, True)
    check("relay %d alone on, read back: relay 2, relay 1" % ONLY, bits_text(read_bits(1)), "01" if ONLY == 1 else "10")
    time.sleep_ms(5000)
    relay(ONLY, False)
    chip.stop(ENG_A); chip.stop(ENG_B)
    print("==== %s (%d problems) ====" % ("FAIL" if errors else "PASS", errors))
    raise SystemExit
except NameError:
    pass

# ---- 2. the relays, each change read back
print("-- 2. the relays (listen for a click at each ON and OFF)")
relay(1, False); relay(2, False)
check("both relays off, read back (function 01)", bits_text(read_bits(1)), "00")
for n, on, want in ((1, True, "01"), (2, True, "11"), (1, False, "10"), (2, False, "00")):
    relay(n, on)
    check("   read back: relay 2, relay 1", bits_text(read_bits(1)), want)
    time.sleep_ms(PAUSE_MS)

# ---- 3. frames the board must not answer
print("-- 3. frames the board must leave unanswered")
bad = bytearray(frame(ADDR, 5, 0, 0xFF00)); bad[-1] ^= 0xFF
r, fl = exchange(bytes(bad))
check("relay 1 ON with a wrong CRC: no answer", hexs(r), "nothing")
check("   and relay 1 still off", bits_text(read_bits(1)), "00")
other = ADDR ^ 0x55
r, fl = exchange(frame(other, 5, 0, 0xFF00))
check("relay 1 ON sent to address %d: no answer" % other, hexs(r), "nothing")
check("   and relay 1 still off", bits_text(read_bits(1)), "00")

# ---- 4. the inputs
if INPUTS:
    print("-- 4. the inputs (function 02): 12 V from the bench supply to the named terminal when asked")

    def wait_inputs(want, ms=IN_WAIT_MS):
        t = time.ticks_ms()
        v = read_bits(2)
        while v != want and time.ticks_diff(time.ticks_ms(), t) < ms:
            time.sleep_ms(100)
            v = read_bits(2)
        return v

    check("nothing connected: IN2, IN1", bits_text(read_bits(2)), "00")
    for name, on, want in (("IN1", True, "01"), ("IN1", False, "00"), ("IN2", True, "10"), ("IN2", False, "00")):
        print("%s %s" % ("connect" if on else "disconnect", name))
        check("   %s %s: IN2, IN1" % (name, "at 12 V" if on else "open again"), bits_text(wait_inputs(int(want, 2))), want)

check("engine A ERR (a host write lost)", "%d" % chip.err(ENG_A), "0")
check("engine B ERR (a received byte lost)", "%d" % chip.err(ENG_B), "0")
chip.stop(ENG_A); chip.stop(ENG_B)
print("==== %s (%d problems) ====" % ("FAIL" if errors else "PASS", errors))
