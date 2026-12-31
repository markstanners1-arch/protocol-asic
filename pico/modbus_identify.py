"""Identify, then talk (26 Nov 2026): the chip on an RS-485 line it knows nothing about finds the baud rate, judges
that the traffic is Modbus RTU and which address answers, then talks to that board itself and switches relay 1.
Engines: C runs programs/pulse_min.asm on RX_PIN (the shortest pulse of each burst of traffic = one bit time);
D runs uart_rx on RX_PIN at the rate C found (the decoder); A and B (uart_tx_de, uart_rx) are the master's send and
receive. The identify code reads only engines C and D; it is never told the rate or the address.
  1. listen: if another master is polling, C and D hear its traffic. On the bench the other master is engines A and B
     driven by the controller() block below at the board's real settings (CTRL_BAUD, CTRL_ADDR), standing in for a
     building controller. CTRL=0 leaves it out, so the line is quiet.
  2. probe, only if nothing was heard: function 01 at each standard rate and the addresses in PROBE_ADDRS until one
     answers; C measures the answer's bit time, which must agree with the rate asked.
  3. judge: the shortest pulse snapped to a standard rate within 4 %, in at least two bursts; Modbus RTU = at least two
     frames with a good CRC; the address = byte 0 of those frames.
  4. talk: at the identified rate and address, relay 1 on, read back, off, read back.
Each line is expect / got against WANT_BAUD and WANT_ADDR: the board's known settings on the bench, the stand-in's
on the model.
Settings: CHIP_HZ, TX_PIN (8; DE = TX_PIN + 1), RX_PIN (16), WANT_BAUD (9600), WANT_ADDR (255), CTRL (1),
CTRL_BAUD / CTRL_ADDR (the WANT values), PROBE_ADDRS ((255, 1)).
Run:  pwsh pico/run.ps1 -Script modbus_identify.py -Seconds 120 -Pre "CHIP_HZ=35_000_000; TX_PIN=1; RX_PIN=19"
Model:  python model/pico_sim.py pico/modbus_identify.py CHIP_HZ=35_000_000 [BAUD=19200 ADDR=7 WANT_BAUD=19200
        WANT_ADDR=7] [RIG=auto] [ECHO=1] [CTRL=0]"""
import time
from chip_host import Chip, ENG_A, ENG_B, ENG_C, ENG_D, R_TX, R_RX, R_STATUS, R_FILTER

try:
    CHIP_HZ
except NameError:
    CHIP_HZ = 35_000_000
try:
    HOLD_MS          # how long relay 1 stays in each state; above 400 the script says when to look
except NameError:
    HOLD_MS = 400
try:
    TX_PIN
except NameError:
    TX_PIN = 8
try:
    RX_PIN
except NameError:
    RX_PIN = 16
try:
    WANT_BAUD
except NameError:
    WANT_BAUD = 9600
try:
    WANT_ADDR
except NameError:
    WANT_ADDR = 255
try:
    CTRL
except NameError:
    CTRL = 1
try:
    CTRL_BAUD
except NameError:
    CTRL_BAUD = WANT_BAUD
try:
    CTRL_ADDR
except NameError:
    CTRL_ADDR = WANT_ADDR
try:
    PROBE_ADDRS
except NameError:
    PROBE_ADDRS = (255, 1)

RATES = (1200, 2400, 4800, 9600, 19200, 38400, 57600, 115200)
PROBE_ORDER = (9600, 19200, 38400, 57600, 115200, 4800, 2400, 1200)
FIFO = 4
errors = 0
chip = Chip(CHIP_HZ)
pulses = []                 # engine C: the shortest pulse of each burst, in clocks
heard = []                  # engine D: (byte, framing good)


def crc16(data):
    c = 0xFFFF
    for b in data:
        c ^= b
        for _ in range(8):
            c = (c >> 1) ^ 0xA001 if c & 1 else c >> 1
    return c


def frame(addr, fn, a, v):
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
    print("  %-52s expect %-22s got %-22s %s" % (what, want, got, "ok" if ok else "WRONG"))
    return ok


def div_for(baud):
    return round(CHIP_HZ / (8.0 * baud)) - 1


# ---- the listening engines: C always, D once a rate is known
def start_tap():
    chip.setup(ENG_C, "pulse_min", 0, in_base=RX_PIN)
    chip.drain(ENG_C)
    chip.start(ENG_C)


def start_decoder(baud):
    chip.setup(ENG_D, "uart_rx", div_for(baud), in_right=True, in_base=RX_PIN, jmp_pin=RX_PIN)
    chip.err(ENG_D, True)
    chip.start(ENG_D)
    time.sleep_ms(2)
    chip.drain(ENG_D)


def pump_listeners():
    n = (chip.read(ENG_C, R_STATUS) >> 4) & 7
    for _ in range(n):
        pulses.append(chip.read(ENG_C, R_RX))
    if chip.running(ENG_D):
        n = (chip.read(ENG_D, R_STATUS) >> 4) & 7
        for _ in range(n):
            w = chip.read(ENG_D, R_RX)
            heard.append((w & 0xFF, bool(w & 0x100)))


# ---- the master's engines A and B (used by the controller stand-in, the probe and the talk step)
def master(baud):
    d = div_for(baud)
    chip.stop(ENG_A); chip.stop(ENG_B)
    chip.write(ENG_A, R_FILTER, 0)
    chip.setup(ENG_B, "uart_rx", d, in_right=True, in_base=RX_PIN, jmp_pin=RX_PIN)
    chip.setup(ENG_A, "uart_tx_de", d, out_base=TX_PIN, out_count=1, set_base=TX_PIN, set_count=2,
               side_base=TX_PIN, out_right=True)
    chip.err(ENG_A, True); chip.err(ENG_B, True)
    chip.start(ENG_A)
    time.sleep_ms(5)
    chip.start(ENG_B)
    time.sleep_ms(5)
    chip.drain(ENG_B)


def exchange(req, baud, wait_ms=150):
    """Send one frame from engine A and collect engine B's bytes until 8 character times of quiet after the last one
    (or wait_ms after the frame if nothing comes). The listening engines are pumped all the while."""
    quiet = max(4, 80000 // baud + 2)
    chip.drain(ENG_B)
    got = []

    def pump():
        pump_listeners()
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
    out_ms = len(req) * 10000 // baud + 2
    last = None
    while True:
        now = time.ticks_ms()
        if pump():
            last = now
        else:
            time.sleep_us(200)
        if last is not None and time.ticks_diff(now, last) > quiet and time.ticks_diff(now, t0) > out_ms:
            break
        if last is None and time.ticks_diff(now, t0) > out_ms + wait_ms:
            break
    return bytes(w & 0xFF for w in got), all(w & 0x100 for w in got)


echo = None                 # the adapter returns our own bytes: learnt from the first read of the talk step


def reply_of(raw, req):
    """The board's reply, with our own bytes taken off the front where the adapter returns them. Unknown echo: taken
    off only if more follows (a function 05 answer repeats the request, so it cannot tell)."""
    if raw[:len(req)] == req and (echo or (echo is None and len(raw) > len(req))):
        return raw[len(req):]
    return raw


def controller(polls):
    """Stand-in for a building controller already on the line: reads the relays every 100 ms. It knows its board;
    the identify code below never reads CTRL_BAUD or CTRL_ADDR."""
    master(CTRL_BAUD)
    for _ in range(polls):
        exchange(frame(CTRL_ADDR, 1, 0, 8), CTRL_BAUD)
        t = time.ticks_ms()
        while time.ticks_diff(time.ticks_ms(), t) < 100:
            pump_listeners()
            time.sleep_us(500)


# ---- the judge
def snap(clocks):
    """A pulse length in clocks to a standard rate within 4 %, else None."""
    if not clocks or clocks >= 65535:
        return None
    r = CHIP_HZ / clocks
    for s in RATES:
        if abs(r - s) <= 0.04 * s:
            return s
    return None


def judge_rate(ps):
    """The rate of the shortest pulses that snap, if it is seen in at least two bursts."""
    snapped = [snap(p) for p in ps]
    votes = {}
    for s in snapped:
        if s:
            votes[s] = votes.get(s, 0) + 1
    good = [s for s in votes if votes[s] >= 2]
    return max(good) if good else None        # the fastest well-seen rate: a slower one is two bits run together


def frames_in(bs):
    """Cut a byte stream into Modbus RTU frames by the length rules, keeping those whose CRC is good."""
    out, i = [], 0
    while i + 4 <= len(bs):
        fn = bs[i + 1]
        if fn & 0x80:
            lens = (5,)
        elif fn in (1, 2, 3, 4):
            lens = (8, 5 + bs[i + 2])
        elif fn in (5, 6):
            lens = (8,)
        elif fn in (15, 16):
            lens = (8, 9 + (bs[i + 6] if i + 6 < len(bs) else 0))
        else:
            lens = ()
        for n in lens:
            f = bs[i:i + n]
            if len(f) == n and crc16(f[:-2]) == (f[-2] | f[-1] << 8):
                out.append(f)
                i += n
                break
        else:
            i += 1
    return out


print("\n==== identify, then talk: RS-485 on engine pins TX %d, DE %d, RX %d; the identify code is told nothing ===="
      % (TX_PIN, TX_PIN + 1, RX_PIN))
print("  chip ID 0x%04X" % chip.chip_id())
for e in (ENG_A, ENG_B, ENG_C, ENG_D):
    chip.stop(e)
start_tap()

# ---- 1. listen
print("-- 1. listen (%s)" % ("a controller is polling the board" if CTRL else "nobody else on the line"))
if CTRL:
    controller(4)
else:
    t = time.ticks_ms()
    while time.ticks_diff(time.ticks_ms(), t) < 500:
        pump_listeners()
        time.sleep_ms(1)
baud = judge_rate(pulses)
print("  shortest pulse of each burst, clocks: %s" % (pulses[:12] or "none"))
addr = None
how = None
if baud:
    print("  rate heard: %d baud (%.1f us a bit)" % (baud, 1e6 / baud))
    start_decoder(baud)
    if CTRL:
        controller(3)
    good = frames_in(bytes(b for b, f in heard))
    print("  frames with a good CRC: %d  %s" % (len(good), "  ".join(hexs(f) for f in good[:3])))
    if len(good) >= 2:
        addrs = [f[0] for f in good]
        addr = max(set(addrs), key=addrs.count)
        how = "listening"
    chip.stop(ENG_D)

# ---- 2. probe
if addr is None:
    print("-- 2. probe: function 01 at each rate and address %s until one answers" % (PROBE_ADDRS,))
    for b in PROBE_ORDER:
        master(b)
        for a in PROBE_ADDRS:
            del pulses[:]
            req = frame(a, 1, 0, 8)
            raw, fl = exchange(req, b)
            r = reply_of(raw, req)
            if fl and len(r) >= 5 and r[0] == a and crc16(r[:-2]) == (r[-2] | r[-1] << 8):
                t = time.ticks_ms()
                while time.ticks_diff(time.ticks_ms(), t) < 20:
                    pump_listeners()
                    time.sleep_ms(1)
                measured = snap(min(pulses)) if pulses else None
                print("  %6d baud, address %3d: answer %s; its bit time measured as %s baud"
                      % (b, a, hexs(r), measured or "unclear"))
                check("the answer's measured rate agrees with the rate asked", "%s" % measured, "%d" % b)
                baud, addr, how = b, a, "probing"
                break
        if addr is not None:
            break

# ---- 3. what was identified
print("-- 3. identified")
check("baud rate", "%s" % baud if addr is not None else "none", "%d" % WANT_BAUD)
check("protocol", "Modbus RTU" if addr is not None else "not identified", "Modbus RTU")
check("address that answers", "%s" % addr, "%d" % WANT_ADDR)
if addr is None:
    for e in (ENG_A, ENG_B, ENG_C, ENG_D):
        chip.stop(e)
    print("==== FAIL: nothing identified (%d problems) ====" % errors)
    raise SystemExit
print("  found by %s" % how)

# ---- 4. talk
print("-- 4. talk: %d baud, address %d, relay 1 on and off, each read back" % (baud, addr))
master(baud)


def learn_echo():
    global echo
    req = frame(addr, 1, 0, 8)
    raw, fl = exchange(req, baud)
    echo = len(raw) > len(req) and raw[:len(req)] == req
    print("  the adapter returns our own bytes: %s" % ("yes" if echo else "no"))


def ask(req):
    raw, fl = exchange(req, baud)
    return reply_of(raw, req), fl


def relays():
    r, fl = ask(frame(addr, 1, 0, 8))
    if fl and len(r) == 6 and r[0] == addr and r[1] == 1 and crc16(r[:-2]) == (r[-2] | r[-1] << 8):
        return "{:02b}".format(r[3] & 3)
    return "bad reply: " + hexs(r)


learn_echo()
for on, want in ((True, "01"), (False, "00")):
    req = frame(addr, 5, 0, 0xFF00 if on else 0)
    r, fl = ask(req)
    check("relay 1 %s: the board repeats the frame" % ("ON " if on else "OFF"), hexs(r) if fl else hexs(r) + " (framing)", hexs(req))
    check("   read back: relay 2, relay 1", relays(), want)
    if HOLD_MS > 400:
        state, led = ("ON", "lit") if on else ("OFF", "dark")
        print("  >>> relay 1 should now be %s (top relay, its LED %s) for %d s" % (state, led, HOLD_MS // 1000))
    time.sleep_ms(HOLD_MS)
check("engine C, D ERR (a word lost)", "%d %d" % (chip.err(ENG_C), chip.err(ENG_D)), "0 0")
check("engine A, B ERR", "%d %d" % (chip.err(ENG_A), chip.err(ENG_B)), "0 0")
for e in (ENG_A, ENG_B, ENG_C, ENG_D):
    chip.stop(e)
print("==== %s (%d problems) ====" % ("FAIL" if errors else "PASS", errors))
