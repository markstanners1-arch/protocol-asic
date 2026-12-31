"""The two-engine I2C slave (programs/i2c_slave_watch.asm = engine W, programs/i2c_slave_data.asm = engine D) on the
v1.0 model, in one cluster with an I2C master on the same open-drain bus (wired-AND, pull-ups). Chip clock 40 MHz,
W and D at clkdiv 0.

Part 1, master = an engine running programs/i2c_master.asm (bench-proven), at 100 kHz (clkdiv 39) and 400 kHz (9):
  1. writes 5 bytes to the slave
  2. writes a byte, repeated START, reads 3 bytes (ACK, ACK, NAK), STOP
  3. talks to another device on the bus (model/i2c_slave.py at 0x50): write, then read back with a repeated START;
     then to an address nobody has (NAK); then to us again. The slave must stay silent until it is addressed.
  4. reads with the TX FIFO empty: the slave holds SCL low until the host queues the bytes
  5. writes 8 bytes while the host does not read: the slave holds SCL low while its RX FIFO is full
Part 2, master = a Python bit-level master (PyMaster) with the I2C minimum times, for what the master program cannot
do: STOP or START in the middle of a byte, START then STOP, a START during a read byte, the general call address.
Run at the standard-mode (100 kHz) and fast-mode (400 kHz) minimums, master SDA hold time 0.
Part 3 (with --limits; report only, not pass/fail): the shortest START hold, SCL high and SCL low times the slave survives.

Checks every word the slave gives the host, every reply of the master (byte on the wire << 1 | ACK bit), that W never
drives a pin, and that the slave drives nothing during transactions to other addresses.
    python model/test_i2c_slave.py [--limits]   (I2C_SLAVE_PROGS=<dir> loads the two .asm files from another folder)
"""
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, HERE)
from asm import assemble  # noqa: E402
from engine import Engine, Config  # noqa: E402
from cluster import Cluster  # noqa: E402
from i2c_slave import I2CSlave  # noqa: E402

PROGS = os.environ.get("I2C_SLAVE_PROGS", os.path.join(ROOT, "programs"))
SCL, SDA = 0, 1
ADDR = 0x42                                  # our slave
AW, AR = 0xFF00 | ADDR << 1, 0xFF00 | ADDR << 1 | 1    # what the slave pushes for address + W / + R
STOP = 0xFFFF

mprog = assemble(open(os.path.join(ROOT, "programs", "i2c_master.asm")).read())
wprog = assemble(open(os.path.join(PROGS, "i2c_slave_watch.asm")).read())
dprog = assemble(open(os.path.join(PROGS, "i2c_slave_data.asm")).read())
ML = mprog.labels


def cmd_start():      return ML["start"] << 11
def cmd_stop():       return ML["stop"] << 11
def cmd_send(byte):   return ML["xfer"] << 11 | (byte & 0xFF) << 3 | 1 << 2
def cmd_recv(ack):    return ML["xfer"] << 11 | 0xFF << 3 | (0 if ack else 1) << 2
def reply(byte, ack): return byte << 1 | ack


IDLE_PROG = assemble("idle: jmp idle")


class PyMaster:
    """A bit-level I2C master, clock by clock. Times in clocks (40 MHz). Honours clock stretching (after letting SCL go
    it waits until SCL reads high). After every operation SCL is left high (released), except 'bits', which ends with
    SCL high too; the next operation starts by pulling SCL low. SDA moves in the same clock as SCL falls (hold time 0)
    unless t['hd'] > 0.
    ops: ("start",)  ("stop",)  ("write", byte) -> the ACK bit seen  ("read", ack) -> the byte  ("bits", [b, ...])
         ("rbits", n): n read bits (SDA let go)  ("idle", n)"""
    STD = dict(low=188, high=160, su_sta=188, hd_sta=160, su_sto=160, buf=188, hd=0)    # 100 kHz minimums
    FAST = dict(low=52, high=24, su_sta=24, hd_sta=24, su_sto=24, buf=52, hd=0)        # 400 kHz minimums

    def __init__(self, t):
        self.t = dict(t)
        self.scl_low = self.sda_low = False
        self.gen = None
        self.got = []                # per op: the ACK bit of a write, the byte of a read
        self.in_xfer = False         # inside a transaction (SCL is ours to pull low)
        self.bus = (1, 1)

    def run(self, ops):
        self.gen = self._ops(ops)

    @property
    def busy(self):
        return self.gen is not None

    def step(self, scl, sda):
        self.bus = (scl, sda)
        if self.gen is not None:
            try:
                next(self.gen)
            except StopIteration:
                self.gen = None
        return self.scl_low, self.sda_low

    def _hold(self, n):
        for _ in range(n):
            yield

    def _rise(self):
        """Let SCL go and wait until it is high (a slave may hold it low)."""
        self.scl_low = False
        yield
        while not self.bus[0]:
            yield

    def _bit(self, b):
        """One clock pulse with SDA at b (1 = let go); returns SDA as sampled at the end of the high time."""
        t = self.t
        self.scl_low = True
        if t["hd"] == 0:
            self.sda_low = not b
        yield
        if t["hd"]:
            yield from self._hold(t["hd"] - 1)
            self.sda_low = not b
        yield from self._hold(t["low"] - max(1, t["hd"]))
        yield from self._rise()
        yield from self._hold(t["high"] - 1)
        return self.bus[1]

    def _ops(self, ops):
        t = self.t
        for op in ops:
            kind = op[0]
            if kind == "idle":
                yield from self._hold(op[1])
            elif kind == "start":
                if self.in_xfer:                         # repeated START: SCL low, SDA let go, SCL high
                    self.scl_low = True
                    yield
                    self.sda_low = False
                    yield from self._hold(t["low"] - 1)
                    yield from self._rise()
                    yield from self._hold(t["su_sta"] - 1)
                self.sda_low = True                      # SDA falls while SCL is high
                yield from self._hold(t["hd_sta"])
                self.in_xfer = True
            elif kind == "stop":
                self.scl_low = True
                self.sda_low = True
                yield from self._hold(t["low"])
                yield from self._rise()
                yield from self._hold(t["su_sto"] - 1)
                self.sda_low = False                     # SDA rises while SCL is high
                yield from self._hold(t["buf"])
                self.in_xfer = False
            elif kind == "write":
                for i in range(7, -1, -1):
                    yield from self._bit((op[1] >> i) & 1)
                self.got.append((yield from self._bit(1)))
            elif kind == "read":
                v = 0
                for _ in range(8):
                    v = v << 1 | (yield from self._bit(1))
                yield from self._bit(0 if op[1] else 1)
                self.got.append(v)
            elif kind == "bits":
                for b in op[1]:
                    yield from self._bit(b)
            elif kind == "rbits":
                for _ in range(op[1]):
                    yield from self._bit(1)


class Bus:
    """The cluster (engine 0 the master or idle, 1 = W, 2 = D), an optional model slave and an optional Python master on
    one open-drain SDA / SCL pair. Runs clock by clock and plays the host for all three engines."""
    def __init__(self, mclkdiv=9, model=None, pym=None):
        mcfg = Config.for_program(mprog, clkdiv=mclkdiv, set_base=SDA, set_count=1, side_base=SCL, out_base=SDA,
                                  out_count=1, in_base=SDA, out_right=False, in_right=False)
        m = Engine(mprog, mcfg) if pym is None else Engine(IDLE_PROG, Config())
        w = Engine(wprog, Config.for_program(wprog, in_base=SCL, jmp_pin=SDA, out_right=True))
        d = Engine(dprog, Config.for_program(dprog, set_base=SDA, set_count=1, side_base=SCL, out_base=SDA,
                                             out_count=1, in_base=SDA, jmp_pin=SCL, out_right=False, in_right=False))
        self.clu = Cluster([m, w, d])
        self.m, self.w, self.d = m, w, d
        self.model, self.pym = model, pym
        self.model_low = (False, False)
        self.t = 0
        self.mcmds = []             # command words still to give the master engine
        self.replies = []           # the master engine's pushes
        self.d_tx = [ADDR]          # words still to give D (its address first)
        self.tx_from = 0            # clock from which the host gives D its TX words
        self.rx_from = 0            # clock from which the host reads D's RX FIFO
        self.d_rx = []              # what the host read from D
        self.w_drove = 0            # clocks with W driving any pin
        self.d_drove = 0            # clocks with D driving SDA or SCL
        self.d_stretch = 0          # clocks with D holding SCL low
        self.d_sda = False          # D pulling SDA low, as on the wire last clock
        self.d_sda_t = None         # the clock D last moved SDA
        self.d_sda_hi = 0           # times D moved SDA while SCL was high (a false START or STOP)
        self.setup_min = None       # shortest time from D moving SDA to the next SCL rise, in clocks
        self.last_scl = 1
        self.fall_t = 0             # the clock SCL last fell
        self.held = False           # D has held SCL low since it fell
        self.valid_max = 0          # longest time from SCL falling to D moving SDA (tVD;DAT), not counting stretches

    @staticmethod
    def _pulls(e, pin):
        return (e.out_dir >> pin) & 1 and not (e.out_val >> pin) & 1

    def levels(self):
        scl = sda = 1
        for e in self.clu.eng:
            if self._pulls(e, SCL):
                scl = 0
            if self._pulls(e, SDA):
                sda = 0
        if self.model_low[0] or (self.pym and self.pym.sda_low):
            sda = 0
        if self.model_low[1] or (self.pym and self.pym.scl_low):
            scl = 0
        return scl, sda

    def clock(self):
        if self.mcmds and self.m.tx_put(self.mcmds[0]):
            self.mcmds.pop(0)
        if self.d_tx and self.t >= self.tx_from and self.d.tx_put(self.d_tx[0]):
            self.d_tx.pop(0)
        if self.pym:
            self.pym.step(*self.levels())
        if self.model:
            scl, sda = self.levels()
            self.model_low = self.model.clock(scl, sda)
            self.model_low = (self.model_low[0], self.model_low[1])
        scl, sda = self.levels()
        if self.w.out_dir:
            self.w_drove += 1
        if self.d.out_dir & 3:
            self.d_drove += 1
        if self._pulls(self.d, SCL):
            self.d_stretch += 1
            self.held = True
        if not scl and self.last_scl:
            self.fall_t, self.held = self.t, False
        d_sda = bool(self._pulls(self.d, SDA))
        if d_sda != self.d_sda:
            self.d_sda_t = self.t
            if scl and self.last_scl:
                self.d_sda_hi += 1
            elif not scl and not self.held:
                self.valid_max = max(self.valid_max, self.t - self.fall_t)
        self.d_sda = d_sda
        if scl and not self.last_scl and self.d_sda_t is not None:
            su = self.t - self.d_sda_t
            self.setup_min = su if self.setup_min is None else min(self.setup_min, su)
            self.d_sda_t = None
        self.last_scl = scl
        got = self.m.rx_get()
        if got is not None:
            self.replies.append(got)
        if self.t >= self.rx_from:
            got = self.d.rx_get()
            if got is not None:
                self.d_rx.append(got)
        p = scl << SCL | sda << SDA
        self.clu.clock([dict(pins_in=p)] * 3)
        self.t += 1

    def run(self, cmds=(), ops=None, idle=3000, limit=2_000_000):
        """Give the master engine its commands (or the Python master its operations), run until all is quiet."""
        self.mcmds += list(cmds)
        if ops is not None:
            self.pym.got = []
            self.pym.run(ops)
        quiet = 0
        start = self.t
        while quiet < idle and self.t - start < limit:
            self.clock()
            if self.pym:
                busy = self.pym.busy
            else:
                busy = self.mcmds or self.m.rxf or self.m.txf or not self.m.stalled
            busy = busy or (self.d.rxf and self.t >= self.rx_from)
            quiet = 0 if busy else quiet + 1
        return self


fails = 0


def check(what, got, want):
    global fails
    good = got == want
    fails += not good
    print(f"  {'ok  ' if good else 'FAIL'} {what}" + ("" if good else f": got {got!r}, wanted {want!r}"))


def part1(mclkdiv):
    khz = 40_000 // (10 * (mclkdiv + 1))
    print(f"Master engine (programs/i2c_master.asm) at {khz} kHz (clkdiv {mclkdiv}), slave at 0x{ADDR:02X}")
    model = I2CSlave(address=0x50)
    bus = Bus(mclkdiv, model=model)
    # 1. write 5 bytes
    data = [0x00, 0xFF, 0xA5, 0x5A, 0x81]
    bus.run([cmd_start(), cmd_send(ADDR << 1)] + [cmd_send(b) for b in data] + [cmd_stop()])
    print(" 1. write 5 bytes")
    check("master: address and every byte ACKed", bus.replies, [reply(ADDR << 1, 0)] + [reply(b, 0) for b in data])
    check("host: address + W, the 5 bytes, STOP", bus.d_rx, [AW] + data + [STOP])
    check("the model device at 0x50 saw it and kept quiet", model.events,
          [("start", None), ("addr", ADDR << 1), ("stop", None)])
    # 2. write one byte, repeated START, read three
    bus.replies.clear(); bus.d_rx.clear(); model.events.clear()
    rd = [0x3C, 0x00, 0xFF]
    bus.d_tx += rd
    bus.run([cmd_start(), cmd_send(ADDR << 1), cmd_send(0x07), cmd_start(), cmd_send(ADDR << 1 | 1),
             cmd_recv(True), cmd_recv(True), cmd_recv(False), cmd_stop()])
    print(" 2. write 0x07, repeated START, read 3 bytes (ACK, ACK, NAK), STOP")
    check("master: 3 ACKed sends, then the 3 queued bytes, the last NAKed",
          bus.replies, [reply(ADDR << 1, 0), reply(0x07, 0), reply(ADDR << 1 | 1, 0)]
          + [reply(b, 0) for b in rd[:-1]] + [reply(rd[-1], 1)])
    check("host: address + W, 0x07, address + R, STOP", bus.d_rx, [AW, 0x07, AR, STOP])
    check("D's TX FIFO empty (each byte taken once)", (len(bus.d.txf), bus.d_tx), (0, []))
    # 3. other devices: the model at 0x50 (write, read back), then nobody at 0x23, then us
    bus.replies.clear(); bus.d_rx.clear(); model.events.clear()
    drove = bus.d_drove
    regs = [0x11, 0x22, 0x33, 0x44]
    bus.run([cmd_start(), cmd_send(0x50 << 1), cmd_send(3)] + [cmd_send(b) for b in regs] + [cmd_stop()])
    bus.run([cmd_start(), cmd_send(0x50 << 1), cmd_send(3), cmd_start(), cmd_send(0x50 << 1 | 1)]
            + [cmd_recv(True)] * 3 + [cmd_recv(False), cmd_stop()])
    bus.run([cmd_start(), cmd_send(0x23 << 1), cmd_send(0x99), cmd_stop()])
    print(" 3. another device (0x50: write 4, read them back), nobody (0x23), then us")
    check("master: the write to 0x50 all ACKed", bus.replies[:6], [reply(0xA0, 0), reply(3, 0)] + [reply(b, 0) for b in regs])
    check("master: the read-back from 0x50", bus.replies[6:13],
          [reply(0xA0, 0), reply(3, 0), reply(0xA1, 0)] + [reply(b, 0) for b in regs[:-1]] + [reply(regs[-1], 1)])
    check("master: 0x23 NAKed (and the byte after it)", bus.replies[13:], [reply(0x46, 1), reply(0x99, 1)])
    check("the slave drove neither line, gave the host nothing", (bus.d_drove - drove, bus.d_rx), (0, []))
    bus.replies.clear()
    bus.run([cmd_start(), cmd_send(ADDR << 1), cmd_send(0x5E), cmd_stop()])
    check("then us: ACKed, host gets address + W, 0x5E, STOP",
          (bus.replies, bus.d_rx), ([reply(ADDR << 1, 0), reply(0x5E, 0)], [AW, 0x5E, STOP]))
    # 4. read with nothing queued: the slave stretches SCL until the host queues the bytes
    bus.replies.clear(); bus.d_rx.clear()
    st = bus.d_stretch
    wait = 4000
    bus.tx_from = bus.t + 20 * 10 * (mclkdiv + 1) + wait      # 2 bytes' time after the START, then 4000 more
    bus.d_tx += [0xC3, 0x18]
    bus.run([cmd_start(), cmd_send(ADDR << 1 | 1), cmd_recv(True), cmd_recv(False), cmd_stop()])
    print(f" 4. read 2 bytes, the host queues them {wait} clocks after the master would have wanted them")
    check("master: address ACKed, 0xC3, 0x18 (NAKed)", bus.replies, [reply(ADDR << 1 | 1, 0), reply(0xC3, 0), reply(0x18, 1)])
    check("host: address + R, STOP", bus.d_rx, [AR, STOP])
    check(f"the slave held SCL low for at least {wait} clocks", bus.d_stretch - st >= wait, True)
    # 5. write 8 bytes while the host is not reading: RX FIFO (4) full, the slave stretches until the host reads
    bus.replies.clear(); bus.d_rx.clear()
    st = bus.d_stretch
    bus.rx_from = bus.t + 30000
    data = [0x10, 0x20, 0x30, 0x40, 0x50, 0x60, 0x70, 0x80]
    bus.run([cmd_start(), cmd_send(ADDR << 1)] + [cmd_send(b) for b in data] + [cmd_stop()], idle=40000)
    print(" 5. write 8 bytes, the host reads nothing for 30000 clocks")
    check("master: every byte ACKed", bus.replies, [reply(ADDR << 1, 0)] + [reply(b, 0) for b in data])
    check("host: address + W, the 8 bytes in order, STOP", bus.d_rx, [AW] + data + [STOP])
    check("the slave held SCL low while its RX FIFO was full", bus.d_stretch - st > 10000, True)
    check("W never drove a pin", bus.w_drove, 0)
    timing(bus, 10 if mclkdiv > 9 else 4)


def timing(bus, su):
    """D moves SDA only while SCL is low, at least su clocks before SCL rises (tSU;DAT: 250 ns standard mode,
    100 ns fast mode), and within 0.9 us (36 clocks: fast mode's tVD;DAT) of SCL falling."""
    check("D never moved SDA while SCL was high", bus.d_sda_hi, 0)
    check(f"D moved SDA within 36 clocks of SCL falling (longest {bus.valid_max})", bus.valid_max <= 36, True)
    check(f"D's SDA set-up before SCL rises at least {su} clocks (shortest {bus.setup_min})", (bus.setup_min or 0) >= su, True)


def part2(name, t):
    print(f"Python master, {name} minimum times (SCL low {t['low']}, high {t['high']}, START hold {t['hd_sta']} clocks)")
    pym = PyMaster(t)
    bus = Bus(pym=pym)

    def go(ops, tx=()):
        bus.d_rx.clear()
        bus.d_tx += list(tx)
        bus.run(ops=ops)
        return list(pym.got), list(bus.d_rx)

    W_, R_ = ADDR << 1, ADDR << 1 | 1
    S, P = ("start",), ("stop",)
    bus.run(ops=[("idle", 100)], idle=10)                 # the engines start on an idle bus
    got = go([S, ("write", W_), ("write", 0x12), ("write", 0xED), P])
    check("write 2 bytes: ACKs; host gets address, bytes, STOP", got, ([0, 0, 0], [AW, 0x12, 0xED, STOP]))
    got = go([S, ("write", W_), ("write", 0x12), ("bits", [1, 0, 1]), P])
    check("STOP after 3 bits of a byte: the part byte dropped", got, ([0, 0], [AW, 0x12, STOP]))
    got = go([S, ("write", W_), ("bits", [0, 1, 1, 0]), S, ("write", W_), ("write", 0x56), P])
    check("repeated START after 4 bits of a byte", got, ([0, 0, 0], [AW, AW, 0x56, STOP]))
    got = go([S, ("bits", [1, 0, 0]), P, S, ("write", W_), ("write", 0x77), P])
    check("STOP in the address byte, then a write", got, ([0, 0], [AW, 0x77, STOP]))
    got = go([S, ("bits", [1, 0, 0, 0, 0]), S, ("write", W_), ("write", 0x11), P])
    check("repeated START in the address byte", got, ([0, 0], [AW, 0x11, STOP]))
    got = go([S, ("write", W_), P])
    check("STOP straight after the address", got, ([0], [AW, STOP]))
    got = go([S, P, S, ("write", W_), ("write", 0x22), P])
    check("START then STOP (no bits), then a write", got, ([0, 0], [AW, 0x22, STOP]))
    drove = bus.d_drove
    got = go([S, ("write", 0x23 << 1), ("write", 0xFF), ("write", 0x00), P, S, ("write", 0x00), ("write", 0x42), P,
              S, ("write", (ADDR + 1) << 1 | 1), ("read", False), P])
    check("other addresses (0x23 W, general call, 0x43 R): all NAKed / read 0xFF, host gets nothing",
          got, ([1, 1, 1, 1, 1, 1, 0xFF], []))
    check("... and the slave drove neither line", bus.d_drove - drove, 0)
    got = go([S, ("write", R_), ("read", True), ("read", True), ("read", False), P], tx=[0xA5, 0x00, 0xFF])
    check("read 3 (ACK, ACK, NAK)", got, ([0, 0xA5, 0x00, 0xFF], [AR, STOP]))
    got = go([S, ("write", R_), ("read", False), S, ("write", W_), ("write", 0x33), P], tx=[0x96])
    check("read 1 (NAK), repeated START, write", got, ([0, 0x96, 0, 0], [AR, AW, 0x33, STOP]))
    got = go([S, ("write", R_), ("rbits", 3), S, ("write", W_), ("write", 0x99), P], tx=[0xFF])
    check("START during a read byte (SDA let go for a 1), then a write", got, ([0, 0, 0], [AR, AW, 0x99, STOP]))
    check("... the slave let SDA go", bus.d.out_dir & (1 << SDA), 0)
    check("W never drove a pin", bus.w_drove, 0)
    timing(bus, 10 if t["low"] > 100 else 4)


def works(t):
    """One write with a repeated START in the middle of a byte, and a read, at these times: all right?"""
    pym = PyMaster(t)
    bus = Bus(pym=pym)
    bus.d_tx += [0x5A]
    bus.run(ops=[("idle", 100), ("start",), ("write", ADDR << 1), ("write", 0xC6), ("bits", [1, 0]), ("start",),
                 ("write", ADDR << 1), ("write", 0x39), ("start",), ("write", ADDR << 1 | 1), ("read", False), ("stop",)],
            limit=60000)
    return pym.got == [0, 0, 0, 0, 0, 0x5A] and bus.d_rx == [AW, 0xC6, AW, 0x39, AR, STOP]


def part3():
    print("Limits (report only): the shortest time the slave survives, the others at the fast-mode minimums")
    for key, lo in (("hd_sta", 1), ("high", 2), ("low", 2), ("su_sta", 1), ("su_sto", 1)):
        n = next((n for n in range(lo, 60) if all(works(dict(PyMaster.FAST, **{key: m})) for m in range(n, n + 4))), None)
        need = PyMaster.FAST[key]
        print(f"  {key:7s} shortest {n} clocks ({n * 25} ns); fast mode asks at least {need} ({need * 25} ns)")
    print("  (data right; at the shortest SCL low the slave's set-up time before the rise is not met)")


if __name__ == "__main__":
    print(f"W {len(wprog.words)} words, D {len(dprog.words)} words (of 64)")
    for div in (39, 9):
        part1(div)
    part2("100 kHz", PyMaster.STD)
    part2("400 kHz", PyMaster.FAST)
    if "--limits" in sys.argv:
        part3()
    print("PASS" if fails == 0 else f"FAIL ({fails})")
    sys.exit(1 if fails else 0)
