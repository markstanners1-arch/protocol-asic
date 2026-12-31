"""The bench around the chip for model/pico_sim.py: the Pico's own UART lines and PIO pulse, and models of the devices the
Pico scripts talk to through the chip (16 Nov 2026). Each device sees the pins every clock (step) and answers by pulling
pins low (low, a bit mask) or by driving them through the sim (sim.set_drive). Times are the sim's clock (sim.t), so a
device keeps time while the sim skips clocks in which nothing can change (busy() says when that is not allowed).
A device the script asks for through the operator (a printed "press 5") hears the print (heard) and acts, as the person
at the bench would. Models are written from the data sheets' rules, not from the chip's programs.
"""
FAULT = None


class Device:
    low = 0

    def busy(self):
        return False

    def step(self, sim, pins):
        pass

    def heard(self, text):
        pass

    def fingerprint(self):
        return None


# ---------------------------------------------------------------- the Pico's UART and PIO
class UartTx(Device):
    """A Pico UART's TX lead: idle high from the moment the UART is made, 8N1 frames back to back."""
    def __init__(self, sim, pin, baud, uid):
        self.sim, self.pin, self.uart_id = sim, pin, uid
        self.bit = sim.chip_hz / baud
        self.frames = []
        self.cur = None
        self.t0 = 0
        sim.set_drive(pin, 1)

    def queue(self, data):
        for b in data:
            self.frames.append([0] + [(b >> i) & 1 for i in range(8)] + [1])

    def busy(self):
        return self.cur is not None or bool(self.frames)

    def step(self, sim, pins):
        if self.cur is None:
            if not self.frames:
                return
            self.cur, self.t0 = self.frames.pop(0), sim.t
        k = int((sim.t - self.t0) / self.bit)
        if k >= 10:
            if self.frames:
                self.cur, self.t0 = self.frames.pop(0), self.t0 + 10 * self.bit
                k = 0
            else:
                self.cur = None
                sim.set_drive(self.pin, 1)
                return
        sim.set_drive(self.pin, self.cur[k])


class UartRx(Device):
    """A Pico UART's RX lead: 8N1 frames sampled mid-bit. A frame whose stop bit reads 0 is dropped (a floating line, or a
    break, when the chip lets go of the pin)."""
    def __init__(self, sim, pin, baud, uid):
        self.pin, self.uart_id = pin, uid
        self.bit = sim.chip_hz / baud
        self.got = bytearray()
        self.last = (sim.pins >> pin) & 1
        self.start = None

    def busy(self):
        return self.start is not None

    def step(self, sim, pins):
        lv = (pins >> self.pin) & 1
        if self.start is None:
            if self.last and not lv:
                self.start, self.bits, self.n = sim.t, 0, 0
        else:
            k = (sim.t - self.start) / self.bit
            if self.n < 9 and k >= self.n + 1.5:
                if self.n < 8:
                    self.bits |= lv << self.n
                    self.n += 1
                else:
                    if lv:
                        self.got.append(self.bits)
                    self.start = None
        self.last = lv


class PulseGen(Device):
    """regression.py's PIO low_pulse: the pin high, and on each put(x) low for x + 2 PIO cycles."""
    def __init__(self, sim, pin, freq):
        self.sim, self.pin, self.freq = sim, pin, freq
        self.active = False
        self.until = None
        sim.set_drive(pin, 1)

    def put(self, x):
        n = (x + 2) * self.sim.chip_hz / self.freq
        self.from_t, self.until = self.sim.t + 2, self.sim.t + 2 + n

    def busy(self):
        return self.until is not None

    def step(self, sim, pins):
        if self.until is None or not self.active:
            return
        if sim.t >= self.until:
            sim.set_drive(self.pin, 1)
            self.until = None
        elif sim.t >= self.from_t:
            sim.set_drive(self.pin, 0)


# ---------------------------------------------------------------- I2C
class I2CBus(Device):
    """SCL and SDA with pull-ups; the slaves on it share one bit-level front end (START, STOP, 8 bits, the ACK slot).
    A slave has: address, ack_address() (False while busy), start(), write(b) -> ack, read() -> byte, stop()."""
    def __init__(self, sim, scl, sda):
        self.scl_pin, self.sda_pin = scl, sda
        self.slaves = []
        self.scl = self.sda = 1
        self.state = "idle"
        self.sel = None
        self.drive_low = False
        self.prev_sda = 1

    def add(self, s):
        self.slaves.append(s)
        return s

    def busy(self):
        return self.state != "idle"

    def fingerprint(self):
        return (self.state, self.drive_low, self.scl, self.sda)

    def step(self, sim, pins):
        scl, sda = (pins >> self.scl_pin) & 1, (pins >> self.sda_pin) & 1
        for s in self.slaves:
            s.now = sim.t / sim.chip_hz
        if self.scl and scl and self.sda != sda:              # SDA moving while SCL is high
            if not sda:                                       # START (or repeated START)
                if self.sel is not None:
                    self.sel.start()
                self.state, self.shift, self.n, self.sel = "addr", 0, 0, None
                self.drive_low = False
            else:                                             # STOP
                if self.sel is not None:
                    self.sel.stop()
                self.state, self.sel, self.drive_low = "idle", None, False
        elif not self.scl and scl:
            self._rise(sda)
        elif self.scl and not scl:
            self._fall()
        self.scl, self.sda = scl, sda
        self.low = (1 << self.sda_pin) if self.drive_low else 0

    def _rise(self, sda):
        bit = sda
        if FAULT == "sda_late":
            bit, self.prev_sda = self.prev_sda, sda
        if self.state in ("addr", "write"):
            self.shift = (self.shift << 1 | bit) & 0xFF
            self.n += 1
        elif self.state == "read":
            self.n += 1
        elif self.state == "mack":
            self.master_ack = sda == 0

    def _fall(self):
        st = self.state
        if st == "addr" and self.n == 8:
            self.sel = None
            for s in self.slaves:
                if s.address == self.shift >> 1 and s.ack_address():
                    self.sel = s
            self.reading = bool(self.shift & 1)
            self.state, self.drive_low = "aack", self.sel is not None
            if self.sel is not None:
                self.sel.addressed(self.reading)
        elif st == "aack":
            self.drive_low = False
            if self.sel is None:
                self.state = "idle"
            elif self.reading:
                self._load()
            else:
                self.state, self.shift, self.n = "write", 0, 0
        elif st == "write" and self.n == 8:
            ack = self.sel.write(self.shift)
            self.state, self.drive_low = "wack", ack
        elif st == "wack":
            self.drive_low = False
            self.state, self.shift, self.n = "write", 0, 0
        elif st == "read":
            if self.n == 8:
                self.state, self.drive_low = "mack", False
            else:
                self.drive_low = not (self.byte >> (7 - self.n)) & 1
        elif st == "mack":
            if self.master_ack:
                self._load()
            else:
                self.state, self.drive_low = "idle_rd", False

    def _load(self):
        self.byte = self.sel.read()
        self.state, self.n = "read", 0
        self.drive_low = not (self.byte >> 7) & 1


class I2CSlave:
    now = 0.0

    def ack_address(self):
        return True

    def addressed(self, reading):
        self.first = not reading
        self.count = 0

    def start(self):
        pass

    def stop(self):
        pass


class AT24C(I2CSlave):
    """AT24C32 to AT24C256: two address bytes, a page buffer that wraps inside the page, a 5 ms write cycle after STOP
    in which it does not answer its address (ACK polling), sequential reads wrapping at the top."""
    T_WR = 0.005

    def __init__(self, address, size=32768, page=64):
        self.address, self.size, self.page = address, size, page
        self.mem = bytearray(b"\xff") * size
        self.ptr = 0
        self.busy_until = -1.0
        self.pending = {}

    def ack_address(self):
        return self.now >= self.busy_until

    def addressed(self, reading):
        self.n_addr = 0 if not reading else 2
        self.pending = {}

    def write(self, b):
        if self.n_addr == 0:
            self.ptr = (b << 8) & (self.size - 1)
            self.n_addr = 1
        elif self.n_addr == 1:
            self.ptr = (self.ptr | b) & (self.size - 1)
            self.n_addr = 2
        else:
            base = self.ptr & ~(self.page - 1)
            self.pending[base | (self.ptr + len(self.pending)) % self.page] = b
        return True

    def read(self):
        b = 0xFF if self.now < self.busy_until else self.mem[self.ptr]
        self.ptr = (self.ptr + 1) % self.size
        return b

    def stop(self):
        if self.pending:
            for a, b in self.pending.items():
                if FAULT != "eeprom_wp":                          # the planted fault: write-protected, bytes acked
                    self.mem[a] = b
            self.pending = {}
            self.busy_until = self.now + self.T_WR


class DS3231(I2CSlave):
    """DS3231: 0x13 registers behind a pointer that wraps; the time (BCD, 24-hour) runs from the sim's clock; 25.25 C."""
    def __init__(self, address=0x68):
        self.address = address
        self.base = 14 * 3600 + 30 * 60          # 14:30:00 at t = 0
        self.date = [4, 0x05, 0x11, 0x26]         # weekday, day, month, year (BCD)
        self.regs = [0] * 0x13
        self.regs[0x0E], self.regs[0x0F], self.regs[0x11], self.regs[0x12] = 0x1C, 0x00, 25, 0x40
        self.ptr = 0

    def _bcd(self, v):
        return (v // 10) << 4 | v % 10

    def _time(self):
        s = int(self.base + self.now) % 86400
        return [self._bcd(s % 60), self._bcd(s // 60 % 60), self._bcd(s // 3600)] + self.date

    def write(self, b):
        if self.first:
            self.ptr, self.first = b % 0x13, False
        else:
            if self.ptr < 7:
                t = self._time()
                t[self.ptr] = b
                bcd = lambda x: (x >> 4) * 10 + (x & 15)
                self.base = bcd(t[2] & 0x3F) * 3600 + bcd(t[1]) * 60 + bcd(t[0] & 0x7F) - self.now
                self.date = t[3:]
            else:
                self.regs[self.ptr] = b
            self.ptr = (self.ptr + 1) % 0x13
        return True

    def read(self):
        b = self._time()[self.ptr] if self.ptr < 7 else self.regs[self.ptr]
        self.ptr = (self.ptr + 1) % 0x13
        return b


class MCP4725(I2CSlave):
    """MCP4725 fast write: pairs [0 0 PD1 PD0 D11..D8] [D7..D0], the output set after the second byte's ACK."""
    def __init__(self, address=0x60):
        self.address = address
        self.code = 0
        self.codes = []
        self.half = None

    def addressed(self, reading):
        self.half = None

    def write(self, b):
        if self.half is None:
            self.half = b
        else:
            self.code = (self.half & 15) << 8 | b
            self.codes.append(self.code)
            self.half = None
        return True

    def read(self):
        return 0xC0 | (self.code >> 8)


# ---------------------------------------------------------------- SPI flash
class W25Q(Device):
    """W25Q32 in SPI mode 0: 9F JEDEC ID, 4B unique ID, 05 status 1, 06 / 04 write enable / disable, 02 page program
    (bits only cleared, inside the 256-byte page, 0.7 ms busy), 03 read, 20 4 KB sector erase (60 ms busy).
    Samples MOSI on SCK rising, changes MISO on SCK falling, puts the first bit out when CS falls."""
    SIZE = 4 << 20

    def __init__(self, sim, sck, mosi, miso, cs):
        self.sim = sim
        self.p = (sck, mosi, miso, cs)
        self.mem = bytearray(b"\xff") * self.SIZE
        self.uid = bytes([0xD2, 0x63, 0x48, 0x01, 0x23, 0x45, 0x67, 0x89])
        self.cs = self.sck = 1
        self.wel = False
        self.busy_until = -1
        self.miso = 1
        self.selected = False

    def busy(self):
        return self.selected

    def fingerprint(self):
        return (self.cs, self.sck, self.selected)

    def _out(self):
        b = self.out[0] if self.out else 0xFF
        return (b >> (7 - self.nb)) & 1

    def step(self, sim, pins):
        sck, mosi, _, cs = [(pins >> p) & 1 for p in self.p]
        busy = sim.t < self.busy_until
        if self.cs and not cs:
            self.selected, self.bytes_in, self.out, self.nb, self.sh = True, [], [], 0, 0
        elif not self.cs and cs:
            self._end()
            self.selected = False
        elif self.selected:
            if not self.sck and sck:
                self.sh = (self.sh << 1 | mosi) & 0xFF
                self.nb += 1
                if self.nb == 8:
                    self.bytes_in.append(self.sh)
                    self.nb = 0
                    if self.out:
                        self.out.pop(0)
                    self._byte(busy)
        self.cs, self.sck = cs, sck
        lv = 1 if (not self.selected or FAULT == "miso_stuck") else self._out()
        sim.set_drive(self.p[2], lv)

    def _byte(self, busy):
        b = self.bytes_in
        cmd = b[0]
        if busy and cmd != 0x05:
            return
        if len(b) == 1:
            if cmd == 0x9F:
                self.out = [0xEF, 0x40, 0x16]
            elif cmd == 0x05:
                self.out = [int(busy) | int(self.wel) << 1] * 300
        elif cmd == 0x4B and len(b) == 5:
            self.out = list(self.uid)
        elif cmd == 0x03 and len(b) == 4:
            a = (b[1] << 16 | b[2] << 8 | b[3]) % self.SIZE
            self.out = [self.mem[(a + i) % self.SIZE] for i in range(300)]

    def _end(self):
        b = self.bytes_in
        if not b or self.sim.t < self.busy_until:
            return
        cmd = b[0]
        if cmd == 0x06 and len(b) == 1:
            self.wel = True
        elif cmd == 0x04:
            self.wel = False
        elif cmd == 0x02 and self.wel and len(b) > 4:
            a = b[1] << 16 | b[2] << 8 | b[3]
            for i, d in enumerate(b[4:]):
                x = (a & ~255) | ((a + i) & 255)
                self.mem[x] &= d
            self.wel, self.busy_until = False, self.sim.t + int(0.0007 * self.sim.chip_hz)
        elif cmd == 0x20 and self.wel and len(b) == 4:
            a = (b[1] << 16 | b[2] << 8 | b[3]) & ~4095
            self.mem[a:a + 4096] = b"\xff" * 4096
            self.wel, self.busy_until = False, self.sim.t + int(0.06 * self.sim.chip_hz)


class HC595(Device):
    """74HC595 shift register: SER is shifted in on SRCLK rising, QH' is the last stage's output (so a byte comes back
    one transfer late), RCLK rising copies the shift register to QA..QH (the LEDs). OE low, SRCLR high."""
    def __init__(self, sim, srclk, ser, qh, rclk):
        self.p = (srclk, ser, qh, rclk)
        self.sh = 0
        self.ck = self.rc = 1
        self.leds = 0
        self.latched = []

    def fingerprint(self):
        return (self.ck, self.rc, self.sh)

    def step(self, sim, pins):
        ck, ser, _, rc = [(pins >> p) & 1 for p in self.p]
        if not self.ck and ck:
            self.sh = (self.sh << 1 | ser) & 0xFF
        if not self.rc and rc:
            self.leds = self.sh
            self.latched.append(self.sh)
        self.ck, self.rc = ck, rc
        sim.set_drive(self.p[2], 1 if FAULT == "miso_stuck" else (self.sh >> 7) & 1)


# ---------------------------------------------------------------- keypad and infrared
class KeypadDev(Device):
    """4x4 keypad: a pressed key joins its row to its column; rows pulled up. KEYS[r][c] as printed. The operator presses
    the key a printed "press X" names (after 150 ms, held 300 ms), as the person at the bench would."""
    KEYS = ("123A", "456B", "789C", "*0#D")

    def __init__(self, sim, cols, rows):
        self.sim, self.cols, self.rows = sim, list(cols), list(rows)
        if FAULT == "key_col_swap":
            self.cols[1], self.cols[2] = self.cols[2], self.cols[1]
        self.pressed = set()
        self.plan = []               # (from, until, (r, c))

    def heard(self, text):
        t = text.strip()
        if t.lower().startswith("press "):
            k = t.split()[1]
            for r, row in enumerate(self.KEYS):
                if k in row:
                    c = row.index(k)
                    t0 = self.sim.t + int(0.15 * self.sim.chip_hz)
                    self.plan.append((t0, t0 + int(0.3 * self.sim.chip_hz), (r, c)))

    def busy(self):
        return bool(self.plan)

    def step(self, sim, pins):
        self.pressed = {k for a, b, k in self.plan if a <= sim.t < b}
        self.plan = [p for p in self.plan if p[1] > sim.t]
        low = 0
        for r, c in self.pressed:                                 # a key joins its row to its column: the row is
            col = self.cols[c]                                    # pulled low only by a column the chip drives low
            if (sim.chip_drv >> col) & 1 and not (pins >> col) & 1:
                low |= 1 << self.rows[r]
        self.low = low


class NECRemote(Device):
    """An NEC remote and a 38 kHz receiver module (output low while the carrier is on) on one pin. BUTTONS: name ->
    (address, command); the operator presses the button a printed "press <name>" names, after 200 ms, once."""
    BUTTONS = {"1": (0x04, 0x11), "2": (0x04, 0x12), "3": (0x04, 0x13), "OK": (0x04, 0x44), "POWER": (0x04, 0x08)}

    def __init__(self, sim, out):
        self.sim, self.pin = sim, out
        self.edges = []              # (time, level) still to play
        self.hold_repeats = 0
        sim.set_drive(out, 1)

    def heard(self, text):
        t = text.strip().split()
        if len(t) >= 2 and t[0].lower() == "press" and t[1] in self.BUTTONS:
            a, c = self.BUTTONS[t[1]]
            hold = "hold" in text.lower()
            self._frame(a, c, self.sim.t + int(0.2 * self.sim.chip_hz), 3 if hold else 0)

    def _frame(self, a, c, t, repeats):
        hz = self.sim.chip_hz
        us = lambda x: int(x * hz / 1e6)
        word = a | (~a & 0xFF) << 8 | c << 16 | (~c & 0xFF) << 24
        e = [(t, 0)]
        t += us(9000); e.append((t, 1)); t += us(4500)
        for i in range(32):
            if not (FAULT == "ir_drop" and i == 18):              # the planted fault: the 20th burst is lost
                e.append((t, 0))
            t += us(562.5); e.append((t, 1))
            t += us(1687.5 if (word >> i) & 1 else 562.5)
        e.append((t, 0)); t += us(562.5); e.append((t, 1))
        start = e[0][0]
        for k in range(repeats):
            r = start + int((k + 1) * 0.108 * hz)
            e += [(r, 0), (r + us(9000), 1), (r + us(11250), 0), (r + us(11812.5), 1)]
        self.edges += e

    def busy(self):
        return bool(self.edges)

    def step(self, sim, pins):
        while self.edges and self.edges[0][0] <= sim.t:
            sim.set_drive(self.pin, self.edges.pop(0)[1])


class IRLink(Device):
    """The IR LED on one pin facing a 38 kHz receiver module on another: the receiver's output is low while the LED has
    flashed within the last 40 us (the module's demodulator)."""
    def __init__(self, sim, led, out):
        self.sim, self.led, self.pin = sim, led, out
        self.last_on = -10 ** 12
        self.hold = int(40e-6 * sim.chip_hz)
        self.bursts = 0              # bursts since the last gap of 5 ms or more (one frame)
        self.prev_on = -10 ** 12     # the LED's last lit clock (last_on: the last one the receiver saw)
        sim.set_drive(out, 1)

    def busy(self):
        return self.sim.t - self.prev_on < self.hold + 2

    def step(self, sim, pins):
        if (pins >> self.led) & 1:
            gap = sim.t - self.prev_on
            if gap >= self.hold:                                  # a new burst
                self.bursts = 1 if gap > 0.005 * sim.chip_hz else self.bursts + 1
            self.prev_on = sim.t
            if not (FAULT == "ir_drop" and self.bursts == 20):    # the planted fault: the 20th burst is lost
                self.last_on = sim.t
        sim.set_drive(self.pin, 0 if sim.t - self.last_on < self.hold else 1)


def plant_engine_fault(eng, fault):
    """Faults planted in an engine model instance as it starts (the sim does the rest)."""
    if fault == "flag_no_clear":
        orig = eng.clock

        def clock(**kw):
            r = orig(**kw)
            eng.flag_clr = 0
            return r
        eng.clock = clock


# ---------------------------------------------------------------- RS-485: a Modbus RTU relay board
def crc16_modbus(data):
    c = 0xFFFF
    for b in data:
        c ^= b
        for _ in range(8):
            c = (c >> 1) ^ 0xA001 if c & 1 else c >> 1
    return c


class ModbusRelay(Device):
    """A two-relay, two-input Modbus RTU slave on an RS-485 pair, with the transceiver on our side of the pair, written
    from the Modbus rules: 8N1, a frame ends after 3.5 character times of silence, a gap of more than 1.5 characters
    inside a frame spoils it, a frame for another address or with a bad CRC gets no answer, an unknown function gets an
    exception reply. Functions: 01 read the relays, 02 read the inputs, 05 switch one relay.
    tx: the engine pin on the transceiver's data input.  de: the engine pin on its driver enable (None: an
    auto-direction adapter, which drives the pair itself whenever tx is low).  rx: the engine pin on its receive output.
    echo: the receive output also returns our own bytes (receiver always on); else it idles high while we drive.
    The operator connects and disconnects 12 V at IN1 / IN2 when a printed line asks ("connect IN1", "disconnect IN1")."""
    def __init__(self, sim, tx, de, rx, addr=255, baud=9600, echo=False):
        self.sim, self.tx, self.de, self.rx, self.echo = sim, tx, de, rx, echo
        self.addr = 1 if FAULT == "mb_addr_1" else addr
        self.bit = sim.chip_hz / (4800 if FAULT == "mb_baud_4800" else baud)
        self.relays = self.inputs = 0
        self.clicks = []                 # (time, relays) at each change
        self.plan = []                   # (time, input mask, level): the operator's hand
        self.buf = bytearray()
        self.spoiled = False
        self.start = None                # the start edge of the byte being received
        self.last_end = None             # when the last byte ended
        self.last = 1
        self.reply = None                # (t0, bits) going out
        self.pending = None              # (time to start, bytes)
        sim.set_drive(rx, 1)

    def heard(self, text):
        t = text.strip().lower().split()
        if len(t) >= 2 and t[0] in ("connect", "disconnect") and t[1] in ("in1", "in2"):
            n = int(t[1][2]) - 1
            if FAULT == "mb_in_swap":
                n ^= 1
            self.plan.append((self.sim.t + int(0.3 * self.sim.chip_hz), 1 << n, t[0] == "connect"))

    def busy(self):
        return bool(self.buf or self.spoiled or self.start is not None or self.reply or self.pending)

    def fingerprint(self):
        return (self.relays, self.inputs, self.last)

    def _answer(self, f):
        if len(f) < 4 or f[0] != self.addr:
            return None
        if crc16_modbus(f[:-2]) != (f[-2] | f[-1] << 8) and FAULT != "mb_takes_bad_crc":
            return None
        fn = f[1]
        a, v = (f[2] << 8 | f[3], f[4] << 8 | f[5]) if len(f) == 8 else (None, None)
        if fn in (1, 2) and a is not None:
            if a + v > 8 or v == 0:
                r = bytes((self.addr, fn | 0x80, 2))
            else:
                bits = self.relays if fn == 1 else self.inputs
                r = bytes((self.addr, fn, 1, (bits >> a) & ((1 << v) - 1)))
        elif fn == 5 and a is not None:
            if a > 1:
                r = bytes((self.addr, 0x85, 2))
            elif v not in (0xFF00, 0x0000):
                r = bytes((self.addr, 0x85, 3))
            else:
                if not (FAULT == "mb_relay2_stuck" and a == 1):
                    new = self.relays | 1 << a if v else self.relays & ~(1 << a)
                    if new != self.relays:
                        self.relays = new
                        self.clicks.append((self.sim.t, new))
                r = bytes(f[:6])
        else:
            r = bytes((self.addr, fn | 0x80, 1))
        c = crc16_modbus(r)
        return r + (bytes((c >> 8, c & 255)) if FAULT == "mb_crc_swap" else bytes((c & 255, c >> 8)))

    def step(self, sim, pins):
        for p in [p for p in self.plan if p[0] <= sim.t]:
            self.inputs = self.inputs | p[1] if p[2] else self.inputs & ~p[1]
            self.plan.remove(p)
        txl = (pins >> self.tx) & 1
        if self.de is None:
            driving = not txl                                 # the adapter drives the 0s, the bias holds the 1s
        else:
            driving = FAULT == "mb_de_stuck" or bool((pins >> self.de) & 1)
        out = 1                                               # what the board puts on the pair
        if self.reply:
            k = int((sim.t - self.reply[0]) / self.bit)
            if k >= len(self.reply[1]):
                self.reply = None
            else:
                out = self.reply[1][k]
        elif self.pending and sim.t >= self.pending[0]:
            bits = []
            for b in self.pending[1]:
                bits += [0] + [(b >> i) & 1 for i in range(8)] + [1]
            self.reply, self.pending = (sim.t, bits), None
        bus = txl if driving else out                         # our driver wins a clash
        sim.set_drive(self.rx, bus if (self.echo or not driving) else 1)
        # the board's own receiver: off while it answers
        lv = 1 if self.reply else bus
        if self.start is None:
            if self.last and not lv:
                if self.last_end is not None and self.buf and sim.t - self.last_end > 1.5 * 10 * self.bit:
                    self.spoiled = True                       # a gap inside the frame
                self.start, self.bits, self.n = sim.t, 0, 0
            elif (self.buf or self.spoiled) and sim.t - self.last_end >= 3.5 * 10 * self.bit:
                r = None if self.spoiled else self._answer(bytes(self.buf))
                self.buf, self.spoiled = bytearray(), False
                if r and FAULT != "mb_silent":
                    self.pending = (sim.t + int(0.002 * sim.chip_hz), r)
        else:
            k = (sim.t - self.start) / self.bit
            if k >= self.n + 1.5:
                if self.n < 8:
                    self.bits |= lv << self.n
                    self.n += 1
                else:
                    if lv:
                        self.buf.append(self.bits)
                    else:
                        self.spoiled = True                   # a framing error
                    self.last_end = self.start + 10 * self.bit
                    self.start = None
        self.last = lv
