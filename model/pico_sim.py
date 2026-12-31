"""Run a Pico host script (pico/*.py) on the PC against the model of the whole chip, before it goes near the bench
(11 Nov 2026; the whole chip and instruction set v1.0, 16 Nov 2026).

The script runs unchanged, with the real pico/chip_host.py and pico/programs.py. What it talks to is a stand-in:
- machine.SPI and the CS pin: every byte chip_host sends is decoded as the chip's host port does (src/host_spi.v): the
  command word ([15] read, [14:12] engine, [11:6] cluster, [5:0] register), then words, the register moving on after each
  word except on the ports (0x01 PDATA, 0x26 TX, 0x27 RX); a read word is fixed as it starts and an RX FIFO word popped
  once it has gone out. Each byte costs its SPI time of chip time, each MicroPython call CALL_US, and sleep_ms /
  sleep_us / ticks_ms run on the same clock.
- behind the port, the v1.0 register file of src/cluster.v and src/chip.v, register for register: PADDR / PDATA (64 x
  32-bit programs, high half first, ignored while the engine runs), START, FAULT, the debug window (0x04-0x09), ERR,
  TXSRC, CTRL, CLKDIV, WRAP, OUTCFG, MISC, INCFG, TX, RX, STATUS, FILTER, ID, SERCFG (the keyed mode change, capture
  included), SERDIV, CRCPOLY / CRCINIT / CRC, SERSTAT, RXCFG, RXGAP, RXSTAT, RXDATA, SERLEVEL, RXWORDS, FLAGS, IRQEN, RUN.
  An engine number past the last reads 0 and ignores writes. Any other register stops the run.
- the engines: model/engine.py, all of them, in model/cluster.py (the 8 flags, the FIFO patch, the IRQ mask); a stopped
  engine is held in reset (no FIFO words, pins released, pc = START). Inputs pass the chip's glitch filter
  (model/glitch_filter.py) when FILTER is set; engine 0's receiver bypasses it.
- the pins: each of the 32 numbers is driven by the chip (the lowest engine wins), else by the bench (a Pico pin, a Pico
  UART, a PIO pulse, a device), else held by a pull-up, else fed by a jumper, else reads 0; open-drain devices pull low
  (low wins). The bench for each script is bench_for() below: the wiring of docs/bench_wiring.md and the device models
  of model/pico_devices.py. A device the script asks for through the operator (a printed "press 5") hears the print.
- time: when nothing can change (every running engine stalled or parked with its state repeating, no device busy, no
  host action), the clocks are skipped in whole periods of the engines' dividers, so a 2 s sleep costs no PC time.
Boards (BOARD=...): i9 (default: the Tiny Tapeout chip on the Colorlight i9, 4 engines, 1024-word buffer, no CRC unit,
ID 0x0034), mojo3 (3 engines, CRC units, no serialiser, ID 0x0033), ser (2 engines, the serialiser with 64 words, CRC
units, ID 0x0032).
Planted faults (FAULT=name, one at a time): FAULTS below; each script must FAIL with the ones it covers.
Run:  python model/pico_sim.py pico/<script>.py [BOARD=i9] [FAULT=name] [NAME=value ...]
      (each NAME=value is set before the script runs, as pico/run.ps1 -Pre does; CHIP_HZ=4_000_000 runs a slow protocol
      at a lower clock, which the scripts scale for, in a tenth of the PC time)
"""
import builtins
import os
import sys
import types
from collections import deque
from math import gcd

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, HERE)
from engine import Engine, Config, PWORDS, MODE_TX  # noqa: E402
from cluster import Cluster  # noqa: E402
from glitch_filter import Prescaler  # noqa: E402
import pico_devices as dev  # noqa: E402

CALL_US = 8                      # one MicroPython call into the SPI or a pin (interpreter time, roughly)
M16 = 0xFFFF

BOARDS = {
    "i9":    dict(neng=4, ser=True, depth=1024, crc=False, chip_id=0x0034, hz=40_000_000),
    "mojo3": dict(neng=3, ser=False, depth=64, crc=True, chip_id=0x0033, hz=50_000_000),
    "ser":   dict(neng=2, ser=True, depth=64, crc=True, chip_id=0x0032, hz=40_000_000),
}

# Planted faults: each changes the chip (or the bench) in one place.
FAULTS = {
    "clkdiv_plus1":     "CLKDIV takes one more than written",
    "wrap_v04":         "WRAP decoded with the v0.4 layout (bottom [9:5], top [14:10])",
    "pdata_lo_first":   "PDATA takes the low half of an instruction first",
    "incfg_v04":        "INCFG [9:5] ignored (jmp_pin stays 0)",
    "filter_off":       "the glitch filter never filters",
    "irq_stuck":        "the IRQ pin stuck low",
    "rx_bit":           "engine 0's buffer reads (RXDATA) flip bit 5 of the 3rd word after each arm",
    "tx_bit":           "engine 0's TX writes flip bit 3 of every 7th word",
    "flag_clear_wins":  "a clear beats a set in the same clock",
    "flag_no_clear":    "the engines' flag clears (FLAG clear, WAIT/JMP clear) are lost",
    "patch_takes_host": "a patched engine still takes the host's TX writes",
    "run_skew":         "RUN starts the engines one clock apart",
    "debug_x_y":        "the debug window's X and Y swapped",
    "err_not_sticky":   "ERR clears itself on read",
    "cap_drop":         "capture mode loses every 100th sample",
    "sda_late":         "the I2C devices sample SDA one clock edge late",
    "eeprom_wp":        "the EEPROM write-protected: it acks every byte and stores none",
    "miso_stuck":       "the SPI flash's MISO stuck high",
    "key_col_swap":     "the keypad's columns 1 and 2 swapped (a lead fault)",
    "ir_drop":          "the IR receiver misses the 20th burst of every frame",
    "uart_rx_pin":      "the Pico's UART RX lead one pin along (engine pin 1, not 0)",
    # the Modbus relay board (pico/modbus_relay.py)
    "mb_silent":        "the relay board never answers",
    "mb_crc_swap":      "the relay board sends its CRC high byte first",
    "mb_relay2_stuck":  "relay 2 never switches (the board still acknowledges)",
    "mb_in_swap":       "the leads to IN1 and IN2 crossed",
    "mb_takes_bad_crc": "the relay board answers a frame whose CRC is wrong",
    "mb_addr_1":        "the relay board at address 1",
    "mb_baud_4800":     "the relay board at 4800 baud",
    "mb_de_stuck":      "the transceiver's driver enable stuck high (our driver never lets go of the pair)",
    # the v1.0 additions of 18-19 Nov (pico/v1_bench.py)
    "id_v04":             "ID reads 0x0024 (the v0.4 chip)",
    "sig_stuck0":         "SIG ignores writes (reads 0)",
    "sig_no_reset":       "SIG kept through the chip's reset",
    "por_no_clear":       "the power-on clear missing: program stores kept through the chip's reset",
    "por_half_clear":     "the power-on clear stops after 32 words",
    "paddr_after_clear":  "PADDR reads 1 after the power-on clear (the counter one past)",
    "listen_ignored":     "MISC[10] LISTEN has no effect",
    "listen_drops_dir":   "clearing LISTEN loses the program's pin directions",
    "stopped_takes_word": "a stopped engine keeps the host's TX writes (no ERR) and runs them once started",
    "patch_drops_word":   "the patch moves a word into a stopped engine, which loses it",
    "err_lost_on_stop":   "ERR cleared when the engine is stopped",
    "stopped_flags":      "a stopped engine acts on its START word's flag set / clear",
}
FAULT = None


class Stopped:
    """An engine slot held in reset: no FIFO words, pins released, no flag requests. It takes no word (a host TX
    write is dropped with ERR bit 1; the patch holds its word in the source, also ERR bit 1), a host RX read finds
    nothing (ERR bit 2), and ERR is kept (only the chip's reset clears it)."""
    stopped = True

    def __init__(self, slot, err=0):
        self.slot = slot
        self.rxf = deque()
        self._push, self._pop = None, False
        self.rx_ready = False
        self.pins_out = self.dirs_out = 0
        self.err = err

    def _start_word_flags(self):
        """FAULT stopped_flags: the START word's FLAG set / clear acts while stopped (the bug formal finding 2 fixed)."""
        if FAULT != "stopped_flags":
            return 0, 0
        w = self.slot.prog[self.slot.cfg.start % PWORDS]
        if w >> 28 != 12:
            return 0, 0
        m = 1 << (w & 7)
        return (0, m) if (w >> 14) & 1 else (m, 0)

    @property
    def flag_set(self):
        return self._start_word_flags()[0]

    @property
    def flag_clr(self):
        return self._start_word_flags()[1]

    def would_accept(self):
        return FAULT == "patch_drops_word"

    def clock(self, push=None, pop=False, err_clr=0, err_set=0, **kw):
        if FAULT == "stopped_takes_word" and push is not None:
            self.slot.pending.append(push)
            push = None
        self.err = (self.err & ~err_clr & 7) | (err_set & 7) | (2 if push is not None else 0) | (4 if pop else 0)


class Slot:
    """One engine's host registers (src/cluster.v, the generate loop) and its engine, or its reset stub."""
    def __init__(self, i, board):
        b = BOARDS[board]
        self.i = i
        self.has_ser = b["ser"] and i == 0
        self.cfg = Config(ser=self.has_ser, ser_depth=b["depth"], crc_unit=b["crc"], rx_both=False)
        self.prog = [0] * PWORDS
        self.paddr, self.p_half, self.p_hi = 0, False, 0
        self.r = {0x02: 0, 0x03: 0, 0x0B: 0, 0x21: 0, 0x22: 0, 0x23: 0, 0x24: 0, 0x25: 0, 0x2C: 0, 0x34: 0, 0x35: 6,
                  0x2D: 0, 0x2E: 0, 0x2F: 0, 0x30: 0}
        self.cfg.wrap_top = 0
        self.sercfg = 0
        self.pending = []                              # FAULT stopped_takes_word: words a stopped engine kept
        self.eng = Stopped(self)
        self.bpops = 0

    @property
    def run(self):
        return not isinstance(self.eng, Stopped)


SKIP_KEYS = {"div", "ticks", "events", "cfg", "mem", "bpopped", "clock"}


def eng_state(e):
    return {k: (tuple(v) if isinstance(v, deque) else v) for k, v in vars(e).items() if k not in SKIP_KEYS}


class ChipSim:
    def __init__(self, board="i9", chip_hz=40_000_000):
        b = BOARDS[board]
        self.board, self.neng, self.chip_id = board, b["neng"], b["chip_id"]
        self.chip_hz = chip_hz
        self.t = 0
        self.slots = [Slot(i, board) for i in range(self.neng)]
        self.clu = Cluster([s.eng for s in self.slots])
        self.filter_reg = 0
        self.sig = 0                                   # SIG (0x3C)
        self.pre = Prescaler()
        self.f_out = 0
        self.f_cnt = {}
        self.pins = 0                                  # the pins as they are now (after the last clock)
        self.ext_mask = self.ext_val = 0               # driven by the bench (Pico pins, UARTs, PIO, devices)
        self.pull_mask = 0
        self.jumpers = []                              # (from, to): pin `to` reads pin `from`
        self.devices = []
        self.contention = 0
        self.host = None                               # this clock's host action
        self.flag_set = self.flag_clr = 0
        self.skipped = 0
        self.chip_drv = 0
        self.in_reset = False                          # rst_n held low (the bench's reset lead)
        self.clear_left = 64                           # the power-on clear: clocks left after reset

    def reset_pin(self, level):
        """rst_n from the bench: low resets the chip and holds it; the power-on clear writes 0 into every word of every
        program store through reset and for 64 clocks after it, while RUN, PDATA and PADDR writes are refused."""
        if not level:
            keep = [s.prog for s in self.slots]
            self.slots = [Slot(i, self.board) for i in range(self.neng)]
            for s, p in zip(self.slots, keep):
                if FAULT == "por_no_clear":
                    s.prog = list(p)
                elif FAULT == "por_half_clear":
                    s.prog = [0] * 32 + list(p[32:])
                if FAULT == "paddr_after_clear":
                    s.paddr = 1
            self.clu = Cluster([s.eng for s in self.slots])
            self.filter_reg = 0
            if FAULT != "sig_no_reset":
                self.sig = 0
            self.f_out, self.f_cnt = 0, {}
            self.flag_set = self.flag_clr = 0
            self.host = None
            self.in_reset = True
        elif self.in_reset:
            self.in_reset = False
            self.clear_left = 64

    @property
    def pullups(self):
        return {p for p in range(32) if (self.pull_mask >> p) & 1}

    def add_pullups(self, pins):
        for p in pins:
            self.pull_mask |= 1 << p

    def set_drive(self, pin, v):
        self.ext_mask |= 1 << pin
        self.ext_val = (self.ext_val & ~(1 << pin)) | ((1 if v else 0) << pin)

    def release(self, pin):
        self.ext_mask &= ~(1 << pin)

    # ---- pins
    def resolve(self):
        val = drv = 0
        for e in reversed(self.clu.eng):              # highest first, so the lowest engine has the last word
            d = e.dirs_out
            if d:
                drv |= d
                val = (d & e.pins_out) | (~d & val)
        low = 0
        for d in self.devices:
            low |= d.low
        self.chip_drv = drv                             # the pins the chip drives (a device may need to know)
        if drv & self.ext_mask & (val ^ self.ext_val):
            self.contention += 1
        ext = self.ext_mask & ~drv
        lv = (val & drv) | (self.ext_val & ext) | (self.pull_mask & ~drv & ~self.ext_mask)
        for a, b in self.jumpers:
            if not ((drv | self.ext_mask | self.pull_mask) >> b) & 1:
                lv = (lv & ~(1 << b)) | (((lv >> a) & 1) << b)
        return (lv & ~low) & 0xFFFFFFFF

    def filtered(self, raw):
        n, p = self.filter_reg & 15, (self.filter_reg >> 4) & 15
        if n == 0 or FAULT == "filter_off":
            self.f_out, self.f_cnt = raw, {}
            return raw
        tick = self.pre.tick(p)
        self.pre.clock()
        diff = raw ^ self.f_out
        if not diff:
            self.f_cnt = {}
            return self.f_out
        cnt = {}
        for b in range(32):
            if (diff >> b) & 1:
                c = self.f_cnt.get(b, 0)
                if tick:
                    if c == n:
                        self.f_out ^= 1 << b
                        continue
                    c += 1
                cnt[b] = c
        self.f_cnt = cnt
        return self.f_out

    # ---- time
    def period(self):
        p = 1
        for s in self.slots:
            if s.run:
                q = (s.cfg.clkdiv & M16) + 1
                p = p * q // gcd(p, q)
        return p

    def state(self):
        return ([eng_state(s.eng) if s.run else None for s in self.slots], self.clu.flags, self.pins, self.f_out,
                self.ext_mask, self.ext_val, [d.fingerprint() for d in self.devices])

    def run(self, n):
        """n clocks. Long waits skip whole divider periods once the state stops changing."""
        while n > 0:
            if self.host is None and not any(d.busy() for d in self.devices):
                if all(not s.run for s in self.slots):
                    self.t += n
                    self.skipped += n
                    if not self.in_reset:
                        self.clear_left = max(0, self.clear_left - n)
                    return
                p = self.period()
                if n >= 4 * p and p <= 20000 and not self.filter_reg & 15:
                    s0 = self.state()
                    for _ in range(p):
                        self.clock()
                    n -= p
                    if self.state() == s0 and not any(d.busy() for d in self.devices):
                        k = n // p
                        self.t += k * p
                        self.skipped += k * p
                        self.clear_left = max(0, self.clear_left - k * p)
                        for s in self.slots:
                            if s.run:
                                s.eng.ticks += k * p // ((s.cfg.clkdiv & M16) + 1)   # (a running stopwatch
                                # repeats only once it has saturated)
                        n -= k * p
                    continue
            self.clock()
            n -= 1

    def clock(self):
        raw = self.resolve()
        pins = self.filtered(raw)
        for d in self.devices:
            d.step(self, raw)
        h, self.host = self.host, None
        kws = [{"pins_in": pins} for _ in self.slots]
        if self.slots[0].has_ser:
            kws[0]["pins_rx"] = raw
            kws[0]["pins_fall"] = raw
        fset, fclr = self.flag_set, self.flag_clr
        self.flag_set = self.flag_clr = 0
        if h:
            kws[h["eng"]].update(h["kw"])
        f0 = self.clu.flags
        self.clu.clock(kws, flag_set=fset, flag_clr=fclr)
        if FAULT == "flag_clear_wins":
            sets, clrs = fset, fclr
            for e in self.clu.eng:
                sets |= e.flag_set
                clrs |= e.flag_clr
            self.clu.flags = ((f0 | sets) & ~clrs) & 0xFF
        self.pins = raw
        self.t += 1
        if self.clear_left and not self.in_reset:
            self.clear_left -= 1

    def at_once(self, eng=None, **kw):
        """One clock with a host action on engine `eng`."""
        if eng is not None:
            self.host = {"eng": eng, "kw": kw}
        self.clock()

    # ---- the host register file
    def write(self, eng, reg, v):
        v &= M16
        if self.in_reset or (self.clear_left and reg in (0x00, 0x01, 0x3F)):
            return self.at_once()                                # held in reset, or refused during the clear
        if reg == 0x29:                                          # FILTER (chip-wide)
            self.filter_reg = v & 0xFF
            return self.at_once()
        if reg == 0x3C:                                          # SIG (chip-wide): the host's signature, 0 after reset
            if FAULT != "sig_stuck0":
                self.sig = v
            return self.at_once()
        if reg == 0x3D:                                          # FLAGS
            self.flag_set, self.flag_clr = v & 0xFF, v >> 8
            return self.at_once()
        if reg == 0x3E:                                          # IRQEN
            self.clu.irqen = v
            return self.at_once()
        if reg == 0x3F:                                          # RUN
            for g in range(self.neng):
                if not (v >> g) & 1:
                    self._stop(g)
            for g in range(self.neng):
                if (v >> g) & 1:
                    self._start(g)
                    if FAULT == "run_skew":
                        self.at_once()
            return self.at_once()
        if eng >= self.neng:
            return self.at_once()
        s = self.slots[eng]
        c = s.cfg
        act = {}
        if reg == 0x00:
            s.paddr, s.p_half = v & 63, False
        elif reg == 0x01:                                        # PDATA: only while stopped
            if not s.run:
                if not s.p_half:
                    s.p_hi, s.p_half = v, True
                else:
                    hi, lo = (v, s.p_hi) if FAULT == "pdata_lo_first" else (s.p_hi, v)
                    s.prog[s.paddr] = hi << 16 | lo
                    s.p_half, s.paddr = False, (s.paddr + 1) & 63
        elif reg == 0x02:
            s.r[reg] = v & 0xFF
            c.start = v & 0xFF
        elif reg == 0x03:
            s.r[reg] = v & 0xFF
            c.fault_addr = v & 0xFF
        elif reg == 0x0A:                                        # ERR: write 1 to clear
            act["err_clr"] = v & 7
        elif reg == 0x0B:                                        # TXSRC
            s.r[reg] = v & 15
            src = v & 7
            self.clu.txsrc[eng] = src if (v & 8 and src < self.neng) else None
        elif reg == 0x20:                                        # CTRL
            if v & 1:
                self._start(eng)
            else:
                self._stop(eng)
        elif reg == 0x21:
            s.r[reg] = v
            c.clkdiv = (v + 1) & M16 if FAULT == "clkdiv_plus1" else v
        elif reg == 0x22:
            s.r[reg] = v
            if FAULT == "wrap_v04":
                c.wrap_bottom, c.wrap_top = (v >> 5) & 31, (v >> 10) & 31
            else:
                c.wrap_bottom, c.wrap_top = v & 0xFF, v >> 8
        elif reg == 0x23:
            s.r[reg] = v & 0x7FFF
            c.out_base, c.out_count, c.set_base = v & 31, (v >> 5) & 31, (v >> 10) & 31
        elif reg == 0x24:
            s.r[reg] = v & 0x3FFF
            c.set_count, c.side_base, c.side_count = v & 7, (v >> 3) & 31, (v >> 8) & 3
            c.out_right, c.in_right, c.side_dir = bool(v >> 11 & 1), bool(v >> 12 & 1), bool(v >> 13 & 1)
            was = c.listen
            c.listen = bool(v >> 10 & 1) and FAULT != "listen_ignored"
            if FAULT == "listen_drops_dir" and was and not c.listen and s.run:
                s.eng.out_dir = 0
        elif reg == 0x25:
            s.r[reg] = v & 0x3FF
            c.in_base, c.jmp_pin = v & 31, 0 if FAULT == "incfg_v04" else (v >> 5) & 31
        elif reg == 0x26:                                        # TX FIFO
            if FAULT == "tx_bit" and eng == 0:
                s.bpops += 1
                if s.bpops % 7 == 0:
                    v ^= 8
            act["push"] = v
            if FAULT == "patch_takes_host" and self.clu.txsrc[eng] is not None and s.run and not s.has_ser \
                    and s.eng.would_accept():
                s.eng.txf.append(v)
                return self.at_once()
        elif reg == 0x2B:                                        # SERCFG: the mode changes only with the key
            if s.has_ser:
                c.set_sercfg_word(v)
                s.sercfg = v & 0x1E7F
                if v >> 13 == 5:
                    act["mode_wr"] = (v >> 7) & 3
        elif reg == 0x2C:
            if s.has_ser:
                s.r[reg] = v
                c.serdiv = v
        elif reg in (0x2D, 0x2E, 0x2F, 0x30):                    # CRCPOLY / CRCINIT halves
            if c.crc_unit:
                s.r[reg] = v
                c.crcpoly = s.r[0x2D] | s.r[0x2E] << 16
                c.crcinit = s.r[0x2F] | s.r[0x30] << 16
        elif reg == 0x34:                                        # RXCFG
            if s.has_ser:
                s.r[reg] = v & 0x7F
                c.rx_pin, c.rx_raw, c.rx_both = v & 31, bool(v & 32), bool(v & 64)
                if v & 0x80:
                    act["arm"] = True
                    s.bpops = 0
        elif reg == 0x35:
            if s.has_ser:
                s.r[reg] = v
                c.rxgap = v
        else:
            raise NotImplementedError("write to register 0x%02X (not in the v1.0 map, or not modelled)" % reg)
        if not s.run:
            act.pop("mode_wr", None)                             # an engine in reset ignores them
            act.pop("arm", None)
        self.at_once(eng, **act)

    def _start(self, g):
        s = self.slots[g]
        if not s.run:
            err = s.eng.err
            s.eng = Engine(s.prog, s.cfg)
            s.eng.err = err                                     # ERR is kept across stop and start
            if FAULT == "stopped_takes_word":
                s.eng.txf.extend(s.pending)
                s.pending = []
            if FAULT == "flag_no_clear":
                dev.plant_engine_fault(s.eng, FAULT)
            self.clu.eng[g] = s.eng

    def _stop(self, g):
        s = self.slots[g]
        if s.run:
            s.eng = Stopped(s, 0 if FAULT == "err_lost_on_stop" else s.eng.err)
            self.clu.eng[g] = s.eng

    def read_value(self, eng, reg):
        """The word the port sends for (eng, reg), fixed as it starts; and the host action its sending makes."""
        if self.in_reset:
            return 0, None
        if reg == 0x2A and FAULT == "id_v04":
            return 0x0024, None
        if reg == 0x29:
            return self.filter_reg, None
        if reg == 0x3C:
            return self.sig, None
        if reg == 0x2A:
            return self.chip_id, None
        if reg == 0x3D:
            return self.clu.flags, None
        if reg == 0x3E:
            return self.clu.irqen, None
        if reg == 0x3F:
            return sum(1 << g for g in range(self.neng) if self.slots[g].run), None
        if eng >= self.neng:
            return 0, None
        s = self.slots[eng]
        e = s.eng
        run = s.run
        src = eng in self.clu.sources()
        txl = len(e.txf) if run else 0
        rxl = len(e.rxf)
        busy = int(run and s.has_ser and e.ser_busy)
        under = int(run and s.has_ser and e.ser_under)
        mode = e.mode if run and s.has_ser else MODE_TX
        pc = e.pc if run else s.cfg.start % PWORDS
        if reg == 0x00:
            return s.paddr, None
        if reg == 0x01:
            return 0, None
        if reg in (0x02, 0x03, 0x0B, 0x21, 0x22, 0x23, 0x24, 0x25):
            return s.r[reg], None
        if reg == 0x04:
            return pc, None
        if reg in (0x05, 0x06, 0x07, 0x08):
            if not run:
                return 0, None
            if FAULT == "debug_x_y" and reg in (0x05, 0x06):
                reg ^= 3
            return {0x05: e.x, 0x06: e.y, 0x07: e.isr, 0x08: e.osr}[reg], None
        if reg == 0x09:
            return (e.osr_count << 8 | e.isr_count) if run else 16 << 8, None
        if reg == 0x0A:
            v = e.err
            if FAULT == "err_not_sticky" and run:
                e.err = 0
            return v, None
        if reg == 0x20:
            return int(run), None
        if reg == 0x26:
            if run and mode in (1, 3):
                return None, {"bpop": True}
            return 0, None
        if reg == 0x27:
            if rxl and not src:
                return e.rxf[0], {"pop": True}
            return 0, {"pop": True}
        if reg == 0x28:
            return (under << 15 | busy << 14 | (pc & 31) << 9 | int(run) << 8 | min(rxl, 7) << 4 | min(txl, 7)), None
        if reg == 0x2B:
            return (s.sercfg | mode << 7) if s.has_ser else 0, None
        if reg in (0x2C, 0x34, 0x35):
            return s.r[reg] if s.has_ser else 0, None
        if reg in (0x2D, 0x2E, 0x2F, 0x30):
            return s.r[reg], None
        if reg in (0x31, 0x32):
            crc = e.crc if run else 0
            return (crc & M16) if reg == 0x31 else crc >> 16, None
        if reg == 0x33:
            return (under << 9 | busy << 8 | min(txl, 127)), None
        if reg == 0x36:
            return (e.rxstat if run and s.has_ser else 0), None
        if reg == 0x37:
            if run and mode != 0:
                return None, {"bpop": True}
            return 0, None
        if reg == 0x38:
            return txl, None
        if reg == 0x39:
            return (e.rxwords if run else 0), None
        raise NotImplementedError("read of register 0x%02X (not in the v1.0 map, or not modelled)" % reg)

    def read_done(self, eng, act):
        """The word has gone out: the pop it makes (RX FIFO or the buffer). Returns the buffer's word for a bpop."""
        if not act or eng >= self.neng or (not self.slots[eng].run and "pop" not in act):
            self.at_once()
            return 0
        if "bpop" in act:
            s = self.slots[eng]
            self.at_once(eng, bpop=True)
            w = s.eng.bpopped
            if w is None:
                return 0
            s.bpops += 1
            if FAULT == "rx_bit" and s.bpops == 3:
                w ^= 0x20
            if FAULT == "cap_drop" and s.eng.mode == 3 and s.bpops % 100 == 0:
                self.at_once(eng, bpop=True)
                w = s.eng.bpopped or 0
            return w
        self.at_once(eng, **act)
        return 0

    @property
    def irq(self):
        return 0 if FAULT == "irq_stuck" else int(self.clu.irq)


SIM = None
SPI_PORT = None
PORTS = (0x01, 0x26, 0x27)


class FakeSPI:
    """machine.SPI: the bytes chip_host sends, decoded as src/host_spi.v does."""
    MSB = 0

    def __init__(self, *a, baudrate=1_000_000, **k):
        self.hz = baudrate
        self.cs_low = False
        self.buf = []
        self.cmd = None
        self.pending = None          # (eng, reg) of a read in progress

    def begin(self):
        self.cs_low, self.buf, self.cmd, self.pending = True, [], None, None

    def end(self):
        self.cs_low = False

    def write(self, b):
        assert self.cs_low, "SPI write with CS high"
        SIM.run(CALL_US * SIM.chip_hz // 1_000_000)
        bt = max(1, 8 * SIM.chip_hz // self.hz) - 1
        for byte in bytes(b):
            SIM.run(bt)
            self.buf.append(byte)
            if len(self.buf) < 2:
                SIM.run(1)
                continue
            w = self.buf[0] << 8 | self.buf[1]
            self.buf = []
            if self.cmd is None:
                self.cmd = w
                if w >> 15 and (w >> 6) & 63 == 0:
                    self.pending = ((w >> 12) & 7, w & 63)
                SIM.run(1)
            else:
                rd, eng, clu, reg = self.cmd >> 15, (self.cmd >> 12) & 7, (self.cmd >> 6) & 63, self.cmd & 63
                if rd:
                    raise RuntimeError("words written in a read transaction")
                if clu == 0:
                    SIM.write(eng, reg, w)
                else:
                    SIM.run(1)
                if reg not in PORTS:
                    self.cmd = (self.cmd & ~63) | ((reg + 1) & 63)

    def read(self, n):
        assert self.cs_low and self.pending is not None and n % 2 == 0, "SPI read outside a read transaction"
        SIM.run(CALL_US * SIM.chip_hz // 1_000_000)
        out = bytearray()
        for _ in range(n // 2):
            eng, reg = self.pending
            val, act = SIM.read_value(eng, reg)
            SIM.run(max(1, 16 * SIM.chip_hz // self.hz) - 1)
            got = SIM.read_done(eng, act)
            if val is None:
                val = got
            out += bytes((val >> 8 & 255, val & 255))
            if reg not in PORTS:
                self.pending = (eng, (reg + 1) & 63)
        return bytes(out)


class FakePin:
    """machine.Pin: GP numbers as wired in this script's bench, the host port's CS (GP17) and IRQ (GP20)."""
    IN, OUT, OPEN_DRAIN, PULL_UP, PULL_DOWN, IRQ_FALLING, IRQ_RISING = 0, 1, 2, 1, 2, 4, 8

    def __init__(self, gp, mode=None, pull=None, value=None):
        self.gp, self.mode = gp, mode
        self.chip_pin = SIM.bench["pico"].get(gp)
        self.kind = ("cs" if gp == 17 else "irq" if gp == 20 else "rst" if gp == SIM.bench.get("rst") else
                     "wire" if self.chip_pin is not None else "free")
        if mode == FakePin.OUT and value is not None:
            self.value(value)

    def init(self, mode=None, pull=None, value=None):
        self.mode = mode
        if value is not None:
            self.value(value)

    def __call__(self, v=None):
        return self.value(v)

    def value(self, v=None):
        if v is None:
            SIM.run(CALL_US * SIM.chip_hz // 1_000_000)
            if self.kind == "irq":
                return SIM.irq
            if self.kind == "wire":
                return (SIM.pins >> self.chip_pin) & 1
            return 0
        if self.kind == "cs":
            (SPI_PORT.end if v else SPI_PORT.begin)()
        elif self.kind == "rst" and self.mode in (FakePin.OUT, FakePin.OPEN_DRAIN):
            SIM.reset_pin(v)
        elif self.kind == "wire" and self.mode == FakePin.OUT:
            SIM.set_drive(self.chip_pin, v)
        SIM.run(CALL_US * SIM.chip_hz // 1_000_000)
        return None

    def on(self):
        self.value(1)

    def off(self):
        self.value(0)


class FakeUART:
    """machine.UART: tx drives its wired engine pin (idle high once made), rx decodes its wired engine pin."""
    def __init__(self, uid, baudrate=9600, tx=None, rx=None, bits=8, parity=None, stop=1, rxbuf=256, **k):
        for d in [d for d in SIM.devices if getattr(d, "uart_id", None) == uid]:
            SIM.devices.remove(d)
        self.tx = self.rx = None
        if tx is not None and tx.kind == "wire":
            self.tx = dev.UartTx(SIM, tx.chip_pin, baudrate, uid)
            SIM.devices.append(self.tx)
        if rx is not None and rx.kind == "wire":
            self.rx = dev.UartRx(SIM, rx.chip_pin, baudrate, uid)
            SIM.devices.append(self.rx)

    def write(self, b):
        SIM.run(CALL_US * SIM.chip_hz // 1_000_000)
        if self.tx is not None:
            self.tx.queue(bytes(b))
        return len(b)

    def read(self, n=None):
        SIM.run(CALL_US * SIM.chip_hz // 1_000_000)
        if self.rx is None or not self.rx.got:
            return None
        got = bytes(self.rx.got)
        self.rx.got.clear()
        return got

    def any(self):
        return len(self.rx.got) if self.rx else 0


class FakeTime(types.ModuleType):
    def __init__(self):
        super().__init__("time")

    @staticmethod
    def sleep_ms(n):
        SIM.run(int(n * SIM.chip_hz // 1000))

    @staticmethod
    def sleep_us(n):
        SIM.run(max(1, int(n * SIM.chip_hz // 1_000_000)))

    @staticmethod
    def sleep(s):
        SIM.run(int(s * SIM.chip_hz))

    @staticmethod
    def ticks_ms():
        SIM.run(CALL_US * SIM.chip_hz // 1_000_000)
        return SIM.t * 1000 // SIM.chip_hz

    @staticmethod
    def ticks_us():
        SIM.run(CALL_US * SIM.chip_hz // 1_000_000)
        return SIM.t * 1_000_000 // SIM.chip_hz

    @staticmethod
    def ticks_diff(a, b):
        return a - b

    @staticmethod
    def ticks_add(a, b):
        return a + b


def fake_rp2():
    """rp2: asm_pio keeps the program's name; StateMachine runs the one the bench scripts use (low_pulse)."""
    m = types.ModuleType("rp2")

    class PIO:
        OUT_HIGH, OUT_LOW, IN_HIGH, IN_LOW = 1, 0, 1, 0

    def asm_pio(**k):
        return lambda f: f.__name__

    class StateMachine:
        def __init__(self, sid, prog, freq=125_000_000, set_base=None, **k):
            if prog != "low_pulse":
                raise NotImplementedError("PIO program %s" % prog)
            self.gen = dev.PulseGen(SIM, set_base.chip_pin, freq)
            SIM.devices.append(self.gen)

        def active(self, v=None):
            if v is not None:
                self.gen.active = bool(v)

        def put(self, x):
            SIM.run(CALL_US * SIM.chip_hz // 1_000_000)
            self.gen.put(x)

    m.PIO, m.asm_pio, m.StateMachine = PIO, asm_pio, StateMachine
    return m


def bench_for(script, sim):
    """The bench of each script: Pico GP -> engine pin wiring (docs/bench_wiring.md), pull-ups, jumpers, devices."""
    name = os.path.splitext(os.path.basename(script))[0]
    b = {"pico": {}, "name": name}
    if name == "regression":
        b["pico"] = {1: 0, 2: 15}                       # GP1 (UART0 RX) <- engine pin 0; GP2 -> engine pin 15
    elif name in ("uart_rx", "baud"):
        b["pico"] = {0: 0}                              # GP0 (UART0 TX) -> engine pin 0
    elif name == "v1_bench":
        b["pico"] = {1: 0}                              # GP1 <- engine pin 0 (the regression lead, read as a plain input)
        b["rst"] = 26                                   # GP26 (pin 31) -> the chip's rst_n (on the i9: P2 pin 3, K18)
        sim.add_pullups(range(8))                       # chip_i9.lpf: engine pins 0-7 and 15-19 pulled up
        sim.add_pullups(range(15, 20))
    elif name in ("net_loop", "fdx_loop", "eth_loop_rate", "eth_tx", "jumper_check", "big_frame", "scope_frame"):
        sim.jumpers.append((1, 19))                     # TD+ -> engine pin 19
    elif name in ("at24c", "eeprom_blank", "i2c_sniff", "ds3231", "mcp4725"):
        sim.add_pullups((2, 3))
        bus = dev.I2CBus(sim, scl=2, sda=3)
        b["eeprom"] = bus.add(dev.AT24C(0x50, size=32768, page=64))
        if name == "ds3231":
            bus.add(dev.DS3231(0x68))
            bus.add(dev.AT24C(0x57, size=4096, page=32))
        if name == "mcp4725":
            b["dac"] = bus.add(dev.MCP4725(0x60))
        sim.devices.append(bus)
    elif name == "w25q":
        sim.devices.append(dev.W25Q(sim, sck=4, mosi=5, miso=6, cs=7))
    elif name == "hc595":
        b["hc595"] = dev.HC595(sim, srclk=4, ser=5, qh=6, rclk=7)
        sim.devices.append(b["hc595"])
    elif name in ("modbus_relay", "modbus_identify"):
        o = sim.opts                                    # RIG=auto: an auto-direction adapter (no DE lead); ECHO=1
        tx, rx = o.get("TX_PIN", 8), o.get("RX_PIN", 16)
        sim.add_pullups(range(8))                       # chip_i9.lpf: engine pins 0-7 and 15-19 pulled up
        sim.add_pullups(range(15, 20))
        b["relay"] = dev.ModbusRelay(sim, tx=tx, de=None if o.get("RIG") == "auto" else tx + 1, rx=rx,
                                     addr=o.get("ADDR", 255), baud=o.get("BAUD", 9600), echo=bool(o.get("ECHO", 0)))
        sim.devices.append(b["relay"])
    elif name == "keypad":
        sim.add_pullups((16, 17, 18, 19))
        sim.devices.append(dev.KeypadDev(sim, cols=(4, 5, 6, 7), rows=(16, 17, 18, 19)))
    elif name == "ir_decode":
        sim.devices.append(dev.NECRemote(sim, out=1))
    elif name == "ir_loopback":
        sim.devices.append(dev.IRLink(sim, led=9, out=1))
    if FAULT == "uart_rx_pin" and 1 in b["pico"]:
        b["pico"][1] = 1
    return b


def main():
    global SIM, FAULT, SPI_PORT
    script = sys.argv[1]
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    g = {"__name__": "__main__"}
    board = "i9"
    for a in sys.argv[2:]:
        k, v = a.split("=", 1)
        if k == "BOARD":
            board = v
        elif k == "FAULT":
            if v not in FAULTS:
                raise SystemExit("unknown fault %s; one of: %s" % (v, ", ".join(FAULTS)))
            FAULT = v
        else:
            try:
                g[k] = int(v.replace("_", ""), 0)
            except ValueError:
                g[k] = float(v) if v.replace(".", "", 1).isdigit() else v
    g.setdefault("CHIP_HZ", BOARDS[board]["hz"])                # the board's clock, unless the run sets another
    SIM = ChipSim(board, g["CHIP_HZ"])
    dev.FAULT = FAULT
    SIM.opts = g
    SIM.bench = bench_for(script, SIM)
    sys.path.insert(0, os.path.join(ROOT, "pico"))
    machine = types.ModuleType("machine")

    class SPIFactory:
        MSB = 0

        def __new__(cls, *a, **k):
            global SPI_PORT
            SPI_PORT = FakeSPI(*a, **k)
            return SPI_PORT

    machine.SPI, machine.Pin, machine.UART = SPIFactory, FakePin, FakeUART
    sys.modules["machine"] = machine
    sys.modules["time"] = FakeTime()
    sys.modules["rp2"] = fake_rp2()

    def sim_print(*a, **k):
        builtins.print(*a, **k)
        text = " ".join(str(x) for x in a)
        for d in SIM.devices:
            d.heard(text)
    g["print"] = sim_print
    src = open(script, encoding="utf-8").read()
    try:
        exec(compile(src, script, "exec"), g)
    except SystemExit:
        pass
    builtins.print("(model: board %s, %.1f ms of chip time at %.0f MHz, %.0f %% skipped%s%s)" % (
        board, SIM.t * 1000 / SIM.chip_hz, SIM.chip_hz / 1e6, 100.0 * SIM.skipped / max(1, SIM.t),
        ", fault " + FAULT if FAULT else "",
        ", %d clocks of pin contention" % SIM.contention if SIM.contention else ""))


if __name__ == "__main__":
    main()
