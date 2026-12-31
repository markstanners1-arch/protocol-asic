"""Clock-by-clock model of one engine, written from the v1.0 instruction set (32-bit words; docs/isa.md). Flags and the FIFO patch between engines live in model/cluster.py.

This is the reference ("the calculated values"): the Verilog engine must match it
on every system clock. Keep it plain and literal; speed doesn't matter, clarity does.

    eng = Engine(program, Config(...))
    popped = eng.clock(pins_in, push=word_or_None, pop=False)   # one system clock
    eng.out_val, eng.out_dir    # the program's pin levels and directions after this clock
    eng.pins_out                # the levels on the pins: out_val, with the serialiser's pins while it owns them
  Convenience: eng.tx_put(word) / eng.rx_get() queue a host push / pop for the next clock.
  Host FIFO timing follows docs/isa.md: decided from the state at the start of the clock.

Engine 0 (Config.ser = True) carries the bit-cell serialiser and a deep TX FIFO (Config.ser_depth words: 1024 on the
Tiny Tapeout chip, 64 on the FPGA builds); every engine carries a 32-bit CRC unit (docs/isa.md, "Serialiser" and
"CRC unit"). The deep TX FIFO is a one-port memory behind a head register (docs/isa.md, "Host and FIFO timing"):
tx_hv says the head word, txf[0], is ready for PULL and the serialiser.
"""
from collections import deque
from dataclasses import dataclass

M16 = 0xFFFF
M32 = 0xFFFFFFFF
FIFO_DEPTH = 4                  # RX FIFO, and the TX FIFO of an engine without the serialiser
SER_FIFO_DEPTH = 64             # TX FIFO of the engine with the serialiser on the FPGA builds (Config.ser_depth)
ASIC_SER_DEPTH = 1024           # ... and on the Tiny Tapeout chip (8x4 tiles, 10 Nov 2026)
PWORDS = 64                     # instructions an engine holds; every program address is taken modulo this
END_HALF_BITS = 6               # end-of-frame marker: the line held high for this many half-bits


@dataclass
class Config:
    clkdiv: int = 0
    start: int = 0
    wrap_bottom: int = 0
    wrap_top: int = PWORDS - 1
    out_base: int = 0
    out_count: int = 1
    set_base: int = 0
    set_count: int = 1
    side_base: int = 0
    side_count: int = 0          # 0-3; each instruction says whether it side-sets (its enable bit)
    side_dir: bool = False       # side-set writes directions (open drain) instead of levels
    listen: bool = False         # MISC[10] LISTEN: the engine drives no pin (its directions read 0; the program's are kept)
    in_base: int = 0
    jmp_pin: int = 0
    out_right: bool = True
    in_right: bool = True
    fault_addr: int = 0
    # v0.3: the serialiser (engine 0 only: ser = True) and the CRC unit (every engine)
    ser: bool = False            # this engine has the serialiser and the deep TX FIFO
    ser_depth: int = SER_FIFO_DEPTH   # the deep TX FIFO's words: 64 or 1024
    ser_en: bool = False         # SERCFG[0]: MOV ser starts a frame (else it does nothing)
    manch: bool = False          # SERCFG[1]: Manchester (else NRZ)
    diff: bool = False           # SERCFG[2]: out_base + 1 carries the inverse
    end_marker: bool = False     # SERCFG[3]: line high for 6 half-bits after the last bit
    crc_append: bool = False     # SERCFG[4]: the CRC register follows the data, 32 bits
    crc_cpl: bool = False        # SERCFG[5]: ... complemented
    crc_ser: bool = False        # SERCFG[6]: the CRC watches the serialiser's data bits (else IN bits)
    crc_skip: int = 0            # SERCFG[12:10]: the serialiser's first crc_skip words are not fed to the CRC
    pre: bool = False            # SERCFG[9]: a hardware preamble (seven 0x55 and the SFD 0xD5, LSB first) before a frame
    serdiv: int = 0              # half-bit period in clocks, minus 1
    crcpoly: int = 0             # reflected polynomial
    crcinit: int = 0             # start value
    crc_unit: bool = True        # False: built without the CRC unit (engine.v CRC = 0): the register stays 0
    # v0.4: receive on engine 0 (private design 8 Nov 2026; docs/isa.md when built). The direction itself is engine
    # state (rx_mode), changed only by a keyed host write while idle; these are the receiver's settings (RXCFG, RXGAP).
    rx_pin: int = 0              # RXCFG[4:0]: the input pin
    rx_raw: bool = False         # RXCFG[5]: no preamble hunt, shift from the first taken edge
    rx_both: bool = True         # RXCFG[6]: sample on both clock edges (else rising only)
    rxgap: int = 6               # RXGAP: the 3/4-bit threshold in half-clocks; end of frame at twice this
                                 # (USB mode: one bit in clocks)
    # low-speed USB on engine 0 (10 Nov 2026; model only so far: documented with the Verilog)
    usb: bool = False            # USBCFG[0]: USB mode of the serialiser and receiver, in force in full duplex
    serfrac: int = 0             # SERFRAC [7:0]: 256ths of a clock added to each half-bit (every serialiser mode)

    @classmethod
    def for_program(cls, prog, **kw):
        """Take the wrap and side-set settings from an assembled program."""
        return cls(wrap_bottom=prog.wrap_bottom, wrap_top=prog.wrap_top,
                   side_count=prog.side_count, side_dir=prog.side_dir, **kw)

    @property
    def tx_depth(self):
        return self.ser_depth if self.ser else FIFO_DEPTH

    @property
    def fdx_split(self):
        """Full duplex: the buffer's words for the transmit ring and the receive ring (16 + 48, or half and half)."""
        return fdx_split(self.ser_depth)

    def sercfg_word(self):
        """SERCFG as the host writes it (docs/host_port.md)."""
        return (int(self.ser_en) | int(self.manch) << 1 | int(self.diff) << 2 | int(self.end_marker) << 3
                | int(self.crc_append) << 4 | int(self.crc_cpl) << 5 | int(self.crc_ser) << 6 | int(self.pre) << 9
                | (self.crc_skip & 7) << 10)

    def set_sercfg_word(self, w):
        self.ser_en, self.manch, self.diff, self.end_marker = bool(w & 1), bool(w & 2), bool(w & 4), bool(w & 8)
        self.crc_append, self.crc_cpl, self.crc_ser, self.crc_skip = bool(w & 16), bool(w & 32), bool(w & 64), (w >> 10) & 7
        self.pre = bool(w & 512)
        return self


# Ada-style range declarations: every register and its legal range.
# After every clock, check_ranges() stops the model dead if anything has strayed
# (the Python equivalent of Ada's "type Word is mod 2**16" and "range 0 .. 16").
RANGES = {
    "pc": (0, PWORDS - 1), "x": (0, M16), "y": (0, M16), "osr": (0, M16), "isr": (0, M16),
    "osr_count": (0, 16), "isr_count": (0, 16), "delay": (0, 255), "err": (0, 7), "flag_set": (0, 255), "flag_clr": (0, 255), "sw": (0, M16),
    "div": (0, M16), "out_val": (0, M32), "out_dir": (0, M32), "sync1": (0, M32), "sync2": (0, M32),
    "crc": (0, M32), "ser_phase": (0, 3), "ser_words": (0, M16), "ser_sh": (0, M16), "ser_bit": (0, 31),
    "ser_half": (0, 1), "ser_div": (0, M16), "ser_skip": (0, 7), "ser_pre": (0, 64),
    "rx_state": (0, 3), "rx_gap": (0, M16), "rx_run": (0, 63), "rx_sh": (0, M16), "rx_bits": (0, 15),
    "rx_words": (0, 2047), "rx_left": (0, 15), "rx_f1": (0, 1), "rx_f2": (0, 1), "rx_r1": (0, 1), "rx_r2": (0, 1), "rx_lv": (0, 1), "rx_last": (0, 1),
    "ser_acc": (0, 255), "usb_lvl": (0, 1), "usb_ones": (0, 6), "rx_m1": (0, 1), "rx_m2": (0, 1), "usb_rlast": (0, 1),
    "usb_rones": (0, 6), "usb_nbits": (0, 255), "usb_pid": (0, 255), "usb_crc": (0, M16), "usb_stat": (0, M16),
    "usb_pkts": (0, 3),
}
CHECK_RANGES = True

# serialiser phases
FILL, DATA, CRC, END = 0, 1, 2, 3
# receiver states
RX_IDLE, RX_HUNT, RX_DATA, RX_DONE = 0, 1, 2, 3
RX_LOCK_RUN = 16                # alternating bits needed before the SFD's closing "11" counts
RX_KEY = 5                      # SERCFG[15:13] must hold this for a write to change the mode ([8:7])
MODE_TX, MODE_RX, MODE_FDX, MODE_CAP = 0, 1, 2, 3   # engine 0's mode: transmit, receive, full duplex, capture
FDX_TX_WORDS, FDX_RX_WORDS = 16, 48     # full duplex: the 64-word buffer split into two rings
USB_EOP_J = 4                   # USB mode: the END phase's half-bits 0-3 are SE0, 4-5 J; the receiver listens from 4
USB_CRC16_RESIDUE = 0xB001      # the fixed CRC16 checker's register after a good DATA packet (0x800D unreflected)


def fdx_split(depth):
    """Full duplex rings (transmit, receive): 16 + 48 of 64 words; half and half of a larger buffer (512 + 512)."""
    return (FDX_TX_WORDS, FDX_RX_WORDS) if depth == 64 else (depth // 2, depth - depth // 2)


class RangeError(Exception):
    pass


def _bitrev16(v):
    return int(f"{v & M16:016b}"[::-1], 2)


def crc_step(crc, poly, bit):
    """One bit through the right-shifting (reflected) CRC: docs/isa.md, CRC unit."""
    if (crc ^ bit) & 1:
        return ((crc >> 1) ^ poly) & M32
    return crc >> 1


class Engine:
    def __init__(self, program, cfg):
        words = program.words if hasattr(program, "words") else list(program)
        self.mem = [w & M32 for w in (list(words) + [0] * PWORDS)[:PWORDS]]
        self.cfg = cfg
        self.reset()

    def reset(self):
        c = self.cfg
        self.pc = c.start % PWORDS
        self.x = self.y = 0
        self.osr, self.osr_count = 0, 16
        self.isr, self.isr_count = 0, 0
        self.delay = 0
        self.sw, self.sw_run = 0, False
        self.fwait = False          # FLAG set-and-wait: the flag has been set, waiting for it to clear
        self.err = 0                # ERR (sticky): [0] PUSH noblock dropped, [1] host TX write dropped, [2] host RX read empty
        self._err_set = 0
        self._flags0 = 0            # the cluster's flags at the start of this clock
        self.flag_set = self.flag_clr = 0   # this clock's requests to the cluster's flags
        self._tx0 = 0
        self._cap_wrote = False
        self.div = 0
        self.out_val = 0
        self.out_dir = 0
        self.txf = deque()
        self.tx_hv = False          # deep FIFO: the head register holds txf[0]
        self._tx_ready0 = self._tx_popped = False
        self.rxf = deque()
        self.sync1 = self.sync2 = 0
        self.ticks = 0
        self.stalled = False
        self._push = None
        self._pop = False
        # CRC unit
        self.crc = (c.crcinit & M32) if c.crc_unit else 0
        # serialiser
        self.ser_busy = False
        self.ser_under = False
        self.ser_phase = FILL
        self.ser_words = 0
        self.ser_sh = 0
        self.ser_bit = 0
        self.ser_half = 0
        self.ser_div = 0
        self.ser_skip = 0
        self.ser_wskip = False      # the word being sent is one of the crc_skip unwatched words
        self.ser_pre = 0            # preamble bits still to send before the first word's bits (hardware preamble)
        self.ser_acc = 0            # SERFRAC accumulator: a carry makes that half-bit one clock longer
        # USB mode, transmit: the NRZI level (0 J, 1 K), the 1s in a row, the bit on the line is a stuff bit, the last
        # word sends its low byte only
        self.usb_lvl, self.usb_ones, self.usb_stuff, self.usb_odd = 0, 0, False, False
        # USB mode, receive: D- synchroniser, the last symbol (0 J, 1 K), 1s in a row, data bits so far, the PID, the
        # fixed CRC16 checker, stuff error, SE1 or a bad end, SE0 seen (waiting for J); the latched USBSTAT [7:0] and
        # [15:10], the "ACK it" flag (status bit 10), packets received (USBSTAT [15:14])
        self.rx_m1 = self.rx_m2 = 0
        self.usb_rlast, self.usb_rones, self.usb_nbits, self.usb_pid, self.usb_crc = 0, 0, 0, 0, 0xFFFF
        self.usb_serr = self.usb_bad = self.usb_eop = False
        self.usb_stat, self.usb_ack, self.usb_pkts = 0, False, 0
        # receiver (engine 0): the direction, the falling-edge sampler, the decoder, the frame status
        self.mode = MODE_TX         # transmit (the reset state), receive, or full duplex
        self.rxb = deque()          # full duplex: the receive ring (the transmit ring is txf)
        self.rb_hv = False          # ... and its head register holds rxb[0]
        self.rx_hold = None         # full duplex: a received word waiting for the memory port
        self._hold_free = False     # (per clock) the held word is written this clock
        self._new_hold = None       # (per clock) a word the receiver produced this clock, for the hold register
        self.rx_refused = False     # a direction change while busy, or MOV ser in receive mode, was refused
        self.rx_f1 = self.rx_f2 = 0 # the receive pin at the falling edge (a latch outside), then two rising-edge stages
        self.rx_r1 = self.rx_r2 = 0 # the receive pin at the rising edge, unfiltered, then two stages (the chip's glitch
                                    # filter is bypassed: receive never depends on FILTER)
        self.rx_lv = 0              # the line level after the last sample (kept through an arm or a change)
        self._rx_reset()
        self.bpopped = None         # the word a host buffer read took this clock (receive mode)
        self._accept = False        # a direction change is taken this clock
        # per-clock requests from the instruction to the units
        self._start = None          # MOV ser value
        self._crc_clr = False       # TIME 5 (or a frame start)
        self._crc_in = None         # the IN bit for the CRC (IN mode)
        # coverage counters (for the random tests' report; not state)
        self.events = {"start": 0, "abort": 0, "done": 0, "underrun": 0, "crc_sent": 0, "end_sent": 0,
                       "in_crc": 0, "time_crc": 0, "wait_ser": 0, "pull_busy": 0,
                       "refill_blocked": 0, "pull_not_ready": 0, "under_not_ready": 0,
                       "rx_change": 0, "rx_refused": 0, "rx_lock": 0, "rx_frame": 0, "rx_over": 0, "rx_bpop": 0,
                       "fdx": 0, "fdx_held": 0, "fdx_both": 0, "tx_full": 0,
                       # v1.0
                       "hi_pc": 0, "long_delay": 0, "side3": 0, "setx": 0, "addx": 0, "alu": 0, "jmp_new": 0,
                       "flag_req": 0, "flag_wait": 0, "wait_flag": 0, "cap_push": 0, "cap_full": 0, "cap_drop": 0,
                       "err0": 0, "err1": 0, "err2": 0}

    def _rx_reset(self, armed=False):
        """The receiver's decoder and frame status back to the start (the samplers and the direction are kept)."""
        self.rx_armed = armed
        self.rx_state = RX_IDLE
        self.rx_gap = 0             # half-clocks since the last taken (mid-bit) edge
        self.rx_run = 0             # alternating bits seen while hunting the preamble
        self.rx_last = 0            # the last bit taken while hunting
        self.rx_sh = 0
        self.rx_bits = 0            # bits in rx_sh not yet written
        self.rx_words = 0           # words written this frame (saturating at twice the buffer, less one)
        self.rx_left = 0            # bits in the last, partial word (0 = whole words)
        self.rx_ready = False       # a frame has ended: its words are in the buffer
        self.rx_over = False        # the buffer was full: words dropped

    @property
    def rx_mode(self):
        """Receive or capture (the buffer is filling for the host): the interlocks that keep the program's PULL, MOV ser
        and the host's writes out."""
        return self.mode in (MODE_RX, MODE_CAP)

    @property
    def rx_on(self):
        """The receiver listens: receive or full duplex."""
        return self.mode in (MODE_RX, MODE_FDX)

    @property
    def tx_cap(self):
        """Words the transmit buffer holds: the transmit ring in full duplex, else the whole buffer."""
        return self.cfg.fdx_split[0] if (self.cfg.ser and self.mode == MODE_FDX) else self.cfg.tx_depth

    @property
    def rx_idle(self):
        """Nothing in flight: no frame going out, none coming in (direction changes are allowed only then)."""
        return not self.ser_busy and self.rx_state not in (RX_HUNT, RX_DATA)

    @property
    def rxstat(self):
        """RXSTAT as the host reads it."""
        return (int(self.rx_ready) | int(self.rx_over) << 1 | int(self.rx_state == RX_DATA) << 2
                | int(self.rx_refused) << 3 | (self.rx_left & 15) << 4 | min(127, self.rx_words) << 8
                | int(self.rx_on) << 15)

    @property
    def usb_on(self):
        """USB mode in force: engine 0, USBCFG[0], full duplex."""
        return self.cfg.ser and self.cfg.usb and self.mode == MODE_FDX

    @property
    def usbstat(self):
        """USBSTAT (0x3B): the last received packet ([3:0] PID, [4] PID check good, [5] CRC16 good, [6] stuff error,
        [7] not whole bytes, SE1 or a bad end, [13:10] bytes saturating at 15, [15:14] packets received) and the line
        now ([9] D+, [8] D-: 01 J, 00 SE0, 10 K)."""
        if not self.cfg.ser:
            return 0
        return self.usb_stat | self.rx_r2 << 9 | self.rx_m2 << 8

    @property
    def dirs_out(self):
        """The pin directions: the program's, with D+ and D- driven while the serialiser owns them in USB mode; none
        while LISTEN is on."""
        if self.cfg.listen:
            return 0
        if self.usb_on and self.ser_own:
            return self._write(self.out_dir, self.cfg.out_base, 2, 3)
        return self.out_dir

    @property
    def serlevel(self):
        """SERLEVEL (0x38) as the host reads it: the TX FIFO level, unsaturated (SERSTAT [6:0] stops at 127)."""
        return len(self.txf)

    @property
    def rxwords(self):
        """RXWORDS (0x39): the words received this frame, unsaturated (RXSTAT [14:8] stops at 127)."""
        return self.rx_words if self.cfg.ser else 0

    # ---- host side ----
    def would_accept(self):
        """A host push in this clock would be taken (decided on the state at the start of the clock)."""
        return len(self.txf) < self.tx_cap and not (self.cfg.ser and self.rx_mode)

    def tx_put(self, word):
        """Queue a host push for the next clock. False if it would be refused."""
        if len(self.txf) >= self.tx_cap or self._push is not None:
            return False
        self._push = word & M16
        return True

    def rx_get(self):
        """Queue a host pop for the next clock and return the word it will take (None if empty)."""
        if not self.rxf or self._pop:
            return None
        self._pop = True
        return self.rxf[0]

    # ---- pins ----
    def _pin(self, n):
        return (self.sync2 >> (n % 32)) & 1

    def _pins_from(self, base, count):
        return sum(self._pin(base + i) << i for i in range(count))

    @staticmethod
    def _write(reg, base, count, data):
        for i in range(count):
            p = (base + i) % 32
            reg = (reg & ~(1 << p)) | (((data >> i) & 1) << p)
        return reg & M32

    # ---- the serialiser's view of the pins ----
    @property
    def ser_own(self):
        """The serialiser owns out_base (and out_base + 1 if differential) while it is shifting."""
        return self.ser_busy and self.ser_phase != FILL

    def ser_line(self):
        """The encoded level the serialiser puts on out_base this clock (meaningful while ser_own)."""
        c = self.cfg
        if self.ser_phase == END:
            return 1
        if self.ser_phase == DATA and self.ser_pre:     # hardware preamble: 1 0 1 0 ... ending 1 1 (bit 63 of 64)
            b = 1 if (self.ser_pre == 1 or self.ser_pre % 2 == 0) else 0
        elif self.ser_phase == DATA:
            b = self.ser_sh & 1 if c.out_right else (self.ser_sh >> 15) & 1
        else:                                            # CRC: the register, bit 0 first (right) or bit 31 first
            b = (self.crc >> (self.ser_bit if c.out_right else 31 - self.ser_bit)) & 1
            if c.crc_cpl:
                b ^= 1
        if c.manch:
            return b if self.ser_half else b ^ 1         # first half = the inverse, second half = the bit
        return b

    def usb_pins(self):
        """USB mode: (D+, D-) while the serialiser owns them: K (1, 0) or J (0, 1) by the NRZI level; the EOP SE0 for
        half-bits 0-3 of the END phase, J for 4-5."""
        if self.ser_phase == END:
            return (0, 0) if self.ser_bit < USB_EOP_J else (0, 1)
        return (1, 0) if self.usb_lvl else (0, 1)

    @property
    def pins_out(self):
        if not self.ser_own:
            return self.out_val
        if self.usb_on:
            dp, dm = self.usb_pins()
            return self._write(self._write(self.out_val, self.cfg.out_base, 1, dp), self.cfg.out_base + 1, 1, dm)
        line = self.ser_line()
        v = self._write(self.out_val, self.cfg.out_base, 1, line)
        if self.cfg.diff:
            v = self._write(v, self.cfg.out_base + 1, 1, line ^ 1)
        return v

    # ---- one system clock ----
    def clock(self, pins_in=0, push=None, pop=False, pins_fall=None, mode_wr=None, arm=False, bpop=False, pins_rx=None,
              flags=0, err_clr=0, err_set=0):
        """One system clock. Returns the word the host popped, or None.
        pins_fall: the pins at the falling edge before this rising edge (default: pins_in).
        pins_rx: the pins at this rising edge as the receiver sees them, before the chip's filter (default: pins_in).
        Engine 0 only: mode_wr = 0 / 1 / 2, a keyed SERCFG write asking for transmit / receive / full duplex; arm = an
        RXCFG write with the arm bit; bpop = a host read of a received word (0x26 in receive mode, 0x37 in receive or
        full duplex; the word is left in self.bpopped).
        flags: the cluster's 8 flags at the start of this clock; this clock's requests are left in flag_set / flag_clr.
        err_clr: a host write of 1s to ERR; err_set: ERR bits the cluster sets (a patched engine's host access). A set
        beats a clear in the same clock."""
        c = self.cfg
        if self._push is not None:
            push, self._push = self._push, None
        if self._pop:
            pop, self._pop = True, False
        # host requests are judged on the state at the start of the clock
        tx0 = len(self.txf)
        mem_fifo = c.ser                              # the deep FIFO: a one-port memory behind a head register
        hv0 = self.tx_hv if mem_fifo else tx0 > 0     # the head word is ready (PULL and the serialiser take it)
        self._tx_ready0, self._tx_popped = hv0, False
        rx0 = c.ser and self.rx_mode                  # receive or capture mode at the start of the clock
        fdx0 = c.ser and self.mode == MODE_FDX        # full duplex at the start of the clock
        cap0 = self.tx_cap
        rb0, rhv0, hold0 = len(self.rxb), self.rb_hv, self.rx_hold
        self._rb_popped = False
        idle0 = self.rx_idle
        self._accept = c.ser and mode_wr is not None and idle0   # a direction change taken this clock: it also stops
        # the serialiser, overriding a MOV ser in the same clock (else MOV ser and the change could cross)
        push_ok = push is not None and tx0 < cap0 and not rx0             # the host cannot fill the buffer while receiving
        # full duplex, the port's turns: the host's push, then the held received word, then the two head refills
        self._hold_free = fdx0 and hold0 is not None and not push_ok
        self._new_hold = None
        self._cap0 = cap0
        pop_ok = pop and len(self.rxf) > 0
        self._err_set = (err_set & 7) | (2 if push is not None and not push_ok else 0) | (4 if pop and not pop_ok else 0)
        self._flags0, self.flag_set, self.flag_clr = flags & 0xFF, 0, 0
        self._tx0, self._cap_wrote = tx0, False
        popped = self.rxf[0] if pop_ok else None
        self.bpopped = None
        self._start, self._crc_clr, self._crc_in = None, False, None
        if self.div == 0:
            self.div = c.clkdiv
            self._tick()
        else:
            self.div -= 1
        ser_bit = self._ser_clock(tx0, hv0)
        self._crc_clock(ser_bit)
        rx_wrote = self._rx_clock()
        if rx0 and bpop and hv0:                      # the host reads the received frame, head word first
            self.bpopped = self.txf.popleft()
            self.events["rx_bpop"] += 1
            self._tx_popped = True
        elif fdx0 and bpop and rhv0:                  # full duplex: from the receive ring
            self.bpopped = self.rxb.popleft()
            self.events["rx_bpop"] += 1
            self._rb_popped = True
        if mem_fifo and fdx0:
            # full duplex, one port: the push, else the held received word, else the transmit head's refill, else the
            # receive head's refill
            busy = push_ok or self._hold_free
            want_t = (not hv0 or self._tx_popped) and tx0 - int(hv0) > 0
            want_r = (not rhv0 or self._rb_popped) and rb0 - int(rhv0) > 0
            read_t = not busy and want_t
            read_r = not busy and not want_t and want_r
            if want_t and want_r and not busy:
                self.events["fdx_both"] += 1
            self.tx_hv = True if read_t else (False if self._tx_popped else hv0)
            self.rb_hv = True if read_r else (False if self._rb_popped else rhv0)
            if self._hold_free:
                self.rxb.append(hold0)
            self.rx_hold = self._new_hold if self._new_hold is not None else (None if self._hold_free else hold0)
            if self.rx_hold is not None and self._new_hold is None:
                self.events["fdx_held"] += 1
        elif mem_fifo:
            # the one memory port: a push or a received word writes; else, if the head is empty or taken, the next
            # unread word is read
            port_w = push_ok or rx_wrote or self._cap_wrote
            unread = tx0 - int(hv0)
            read = not port_w and (not hv0 or self._tx_popped) and unread > 0
            if port_w and (not hv0 or self._tx_popped) and unread > 0:
                self.events["refill_blocked"] += 1
            self.tx_hv = True if read else (False if self._tx_popped else hv0)
        if push_ok:
            self.txf.append(push & M16)
            if len(self.txf) == cap0:
                self.events["tx_full"] += 1                # (coverage) the host filled the transmit buffer
        if pop_ok:
            self.rxf.popleft()
        # the direction and the arm (engine 0), decided on the state at the start of the clock, taking effect now
        if c.ser and mode_wr is not None:
            if idle0:                                 # accepted (the serialiser is idle): a clean start, buffer emptied
                self.mode = mode_wr
                self.txf.clear()
                self.tx_hv = False
                self.rxb.clear()
                self.rb_hv = False
                self.rx_hold = None
                if mode_wr == MODE_FDX:
                    self.events["fdx"] += 1
                self._rx_reset()
                self.rx_refused = False
                self.events["rx_change"] += 1
            else:
                self.rx_refused = True                # a frame is in flight: refused, nothing changes
                self.events["rx_refused"] += 1
        elif c.ser and arm and (rx0 or fdx0):         # arm: empty the received words and listen for one frame
            if rx0:
                self.txf.clear()
                self.tx_hv = False
            else:                                     # full duplex: the receive ring only (sending carries on)
                self.rxb.clear()
                self.rb_hv = False
                self.rx_hold = None
            self._rx_reset(armed=True)
            self.rx_refused = False
        # synchroniser: the engine sees pins as they were 2 clocks ago; the falling-edge sample path is one stage
        # longer (latch, then two rising-edge stages)
        self.sync2, self.sync1 = self.sync1, pins_in & M32
        self.rx_f2, self.rx_f1 = self.rx_f1, ((pins_in if pins_fall is None else pins_fall) >> c.rx_pin) & 1
        self.rx_r2, self.rx_r1 = self.rx_r1, ((pins_in if pins_rx is None else pins_rx) >> c.rx_pin) & 1
        self.rx_m2, self.rx_m1 = self.rx_m1, ((pins_in if pins_rx is None else pins_rx) >> ((c.rx_pin + 1) % 32)) & 1
        self.err = (self.err & ~err_clr & 7) | self._err_set
        for k in range(3):
            if self._err_set >> k & 1:
                self.events[f"err{k}"] += 1
        if self.flag_set or self.flag_clr:
            self.events["flag_req"] += 1
        if self.pc >= 32:
            self.events["hi_pc"] += 1
        if CHECK_RANGES:
            self.check_ranges()
        return popped

    def check_ranges(self):
        for name, (lo, hi) in RANGES.items():
            v = getattr(self, name)
            if not (isinstance(v, int) and lo <= v <= hi):
                raise RangeError(f"{name} = {v!r} is outside {lo} .. {hi} (pc {self.pc}, tick {self.ticks})")
        if not (len(self.txf) <= self.tx_cap and len(self.rxf) <= FIFO_DEPTH and len(self.rxb) <= self.cfg.fdx_split[1]
                and self.rx_words <= 2 * self.cfg.ser_depth - 1):
            raise RangeError(f"FIFO over depth: tx {len(self.txf)} rx {len(self.rxf)}")
        for w in list(self.txf) + list(self.rxf):
            if not 0 <= w <= M16:
                raise RangeError(f"FIFO word {w!r} outside 0 .. 65535")

    # ---- the serialiser: one system clock (docs/isa.md, Serialiser) ----
    def _ser_reload(self):
        """The next half-bit's length less one: SERDIV, one clock more when the SERFRAC accumulator carries."""
        s = self.ser_acc + (self.cfg.serfrac & 0xFF)
        self.ser_acc = s & 0xFF
        return min(M16, self.cfg.serdiv + (s >> 8))

    def _usb_bit(self, b):
        """USB mode: a data bit starts: NRZI (a 0 changes the level) and the count of 1s for stuffing."""
        if b == 0:
            self.usb_lvl ^= 1
        self.usb_ones = self.usb_ones + 1 if b else 0

    def _ser_load(self, first=False, div=None):
        """Pull the next word of the frame into the shift register and start its first bit. Returns the first bit
        (None if it is not fed to the CRC now: a skipped word, or the first word behind a hardware preamble)."""
        c = self.cfg
        self.ser_sh = self.txf.popleft()
        self._tx_popped = True
        self.ser_words -= 1
        self.ser_bit, self.ser_half, self.ser_phase = 0, 0, DATA
        self.ser_div = self._ser_reload() if div is None else div
        self.ser_wskip = self.ser_skip > 0
        if self.ser_skip > 0:
            self.ser_skip -= 1
        if self.usb_on:                                  # USB: the first bit of the word, no CRC unit
            self.ser_pre = 0
            self._usb_bit(self.ser_sh & 1 if c.out_right else (self.ser_sh >> 15) & 1)
            return None
        if first:                                        # a frame's first word: the preamble counter is set
            self.ser_pre = 64 if c.pre else 0            # afresh (an aborted frame leaves nothing behind)
            if c.pre:
                return None
        return None if self.ser_wskip else (self.ser_sh & 1 if c.out_right else (self.ser_sh >> 15) & 1)

    def _ser_clock(self, tx0, hv0):
        """Returns the data bit the serialiser started this clock (for the CRC), or None."""
        c = self.cfg
        if not (c.ser and c.ser_en):
            return None
        if self._accept:
            self._start = 0                              # a direction change: stop, whatever MOV ser asked
        if self.rx_mode and not self._accept:            # receive mode: the serialiser cannot take the pins
            if self._start is not None:
                self.rx_refused = True
            return None
        if self._start is not None:                      # MOV ser: restart with the new count; 0 stops
            if self._start == 0:
                self.ser_busy, self.ser_phase = False, FILL
                self.events["abort"] += 1
            else:
                self.ser_busy, self.ser_under, self.ser_phase = True, False, FILL
                self.ser_words, self.ser_skip = self._start, c.crc_skip
                self._crc_clr = True
                self.ser_acc = 0
                self.events["start"] += 1
                if self.usb_on:                          # [7:0] bytes, [15] keep-alive (the EOP alone)
                    nbytes = 0 if self._start & 0x8000 else self._start & 0xFF
                    self.ser_words, self.usb_odd = (nbytes + 1) // 2, bool(nbytes & 1)
                    self.usb_lvl, self.usb_ones, self.usb_stuff = 0, 0, False
                    self.rx_armed, self.rx_state = False, RX_IDLE      # the receiver sleeps while we send
            return None
        if not self.ser_busy:
            return None
        if self.ser_phase == FILL:                       # waiting for the whole frame to be in the FIFO
            if self.usb_on and self.ser_words == 0:      # USB keep-alive: the EOP alone
                self.ser_phase, self.ser_bit, self.ser_div = END, 0, self._ser_reload()
                self.events["end_sent"] += 1
                return None
            if (tx0 >= self.ser_words or tx0 == self._cap0) and hv0:
                return self._ser_load(first=True)
            return None
        if self.ser_div != 0:                            # inside a half-bit
            self.ser_div -= 1
            return None
        self.ser_div = self._ser_reload()                # a half-bit boundary
        if self.ser_phase == END:
            if self.ser_bit < END_HALF_BITS - 1:
                self.ser_bit += 1
                if self.usb_on and self.ser_bit == USB_EOP_J:   # our EOP's J: the receiver listens (the ring kept)
                    self._rx_reset(armed=True)
                    self.usb_eop = False
            else:
                self.ser_busy = False
                self.events["done"] += 1
            return None
        if self.ser_half == 0:
            self.ser_half = 1
            return None
        self.ser_half = 0                                # a bit boundary
        if self.usb_on and self.ser_phase == DATA:
            return self._usb_boundary(hv0)
        if self.ser_phase == DATA and self.ser_pre:     # a preamble bit has ended
            self.ser_pre -= 1
            if self.ser_pre == 0:                        # the first word's first bit starts now
                return None if self.ser_wskip else (self.ser_sh & 1 if c.out_right else (self.ser_sh >> 15) & 1)
            return None
        if self.ser_phase == DATA:
            if self.ser_bit < 15:
                self.ser_bit += 1
                if c.out_right:
                    self.ser_sh >>= 1
                    b = self.ser_sh & 1
                else:
                    self.ser_sh = (self.ser_sh << 1) & M16
                    b = (self.ser_sh >> 15) & 1
                return None if self.ser_wskip else b
            if self.ser_words > 0:                       # the word is done: the next one
                if hv0:
                    return self._ser_load(div=self.ser_div)
                self.ser_busy, self.ser_under = False, True
                self.events["underrun"] += 1
                if tx0:
                    self.events["under_not_ready"] += 1  # words in the FIFO, none in the head yet
            elif c.crc_append:
                self.ser_phase, self.ser_bit = CRC, 0
                self.events["crc_sent"] += 1
            elif c.end_marker:
                self.ser_phase, self.ser_bit = END, 0
                self.events["end_sent"] += 1
            else:
                self.ser_busy = False
                self.events["done"] += 1
            return None
        # CRC phase
        if self.ser_bit < 31:
            self.ser_bit += 1
        elif c.end_marker:
            self.ser_phase, self.ser_bit = END, 0
            self.events["end_sent"] += 1
        else:
            self.ser_busy = False
            self.events["done"] += 1
        return None

    def _usb_boundary(self, hv0):
        """USB mode, a bit boundary in the DATA phase: a stuff bit after six 1s, else the next bit, the next word (its
        low byte only if it is the last of an odd count), or the EOP."""
        c = self.cfg
        if self.usb_ones == 6:                           # a stuff bit: a 0, the shift register held
            self.usb_stuff, self.usb_ones = True, 0
            self.usb_lvl ^= 1
            return None
        self.usb_stuff = False
        last = 7 if (self.usb_odd and self.ser_words == 0) else 15
        if self.ser_bit < last:
            self.ser_bit += 1
            if c.out_right:
                self.ser_sh >>= 1
                b = self.ser_sh & 1
            else:
                self.ser_sh = (self.ser_sh << 1) & M16
                b = (self.ser_sh >> 15) & 1
            self._usb_bit(b)
        elif self.ser_words > 0:
            if hv0:
                return self._ser_load(div=self.ser_div)
            self.ser_busy, self.ser_under = False, True
            self.events["underrun"] += 1
        else:
            self.ser_phase, self.ser_bit = END, 0        # the EOP
            self.events["end_sent"] += 1
        return None

    # ---- the receiver: one system clock (private design 8 Nov 2026) ----
    def _rx_clock(self):
        """Two samples of the receive pin per clock, the falling-edge one first (or only the rising one, with the
        falling slot holding the last level). Returns True if a word was written to the buffer."""
        c = self.cfg
        if not (c.ser and self.rx_on):
            return False
        if self.usb_on:
            return self._usb_rx_clock()
        rs = self.rx_r2
        fs = self.rx_f2 if c.rx_both else self.rx_lv
        wrote = self._rx_sample(fs)
        return self._rx_sample(rs) or wrote

    def _rx_sample(self, s):
        """One half-clock. Manchester: a mid-bit edge carries the bit (rising 1, falling 0); after it, edges are
        ignored for 3/4 of a bit (RXGAP half-clocks); no taken edge for 1.5 bits ends the frame."""
        c = self.cfg
        edge = s != self.rx_lv
        self.rx_lv = s
        if not self.rx_armed or self.rx_state == RX_DONE:
            return False
        self.rx_gap = min(M16, self.rx_gap + 1)
        if self.rx_state == RX_IDLE:
            if edge:                                     # the first edge after idle is taken as a mid-bit edge
                self.rx_state = RX_DATA if c.rx_raw else RX_HUNT
                return self._rx_take(s)
            return False
        if edge and self.rx_gap >= c.rxgap:
            return self._rx_take(s)
        if self.rx_gap >= 2 * c.rxgap:
            return self._rx_end()
        return False

    def _rx_take(self, bit):
        c = self.cfg
        self.rx_gap = 0
        if self.rx_state == RX_HUNT:                     # the preamble 1010..., ended by the SFD's "11"
            if self.rx_run > 0 and bit == self.rx_last:
                if self.rx_run >= RX_LOCK_RUN and bit == 1:
                    self.rx_state = RX_DATA              # locked: the next bit is the frame's first
                    self.events["rx_lock"] += 1
                    return False
                self.rx_run = 1
            else:
                self.rx_run = min(63, self.rx_run + 1)
            self.rx_last = bit
            return False
        if c.in_right:
            self.rx_sh = (self.rx_sh >> 1) | (bit << 15)
        else:
            self.rx_sh = ((self.rx_sh << 1) | bit) & M16
        self.rx_bits += 1
        if self.rx_bits == 16:
            self.rx_bits = 0
            return self._rx_write(self.rx_sh)
        return False

    def _rx_end(self):
        c = self.cfg
        if self.rx_state == RX_HUNT:                     # a lone pulse or noise: back to waiting
            self.rx_state, self.rx_run = RX_IDLE, 0
            return False
        wrote = False
        if self.rx_bits:                                 # a partial last word, its bits brought down to bit 0
            w = (self.rx_sh >> (16 - self.rx_bits)) if c.in_right else self.rx_sh & ((1 << self.rx_bits) - 1)
            self.rx_left, self.rx_bits = self.rx_bits, 0
            wrote = self._rx_write(w)
        self.rx_ready, self.rx_state = True, RX_DONE
        self.events["rx_frame"] += 1
        return wrote

    # ---- the receiver's USB mode: one sample a clock, D+ and D- ----
    def _usb_rx_clock(self):
        """A D+ edge sets the bit-phase counter to half a bit; at 0 the pair is sampled and the counter set to one bit
        (RXGAP clocks). Returns True if a word was written (never in full duplex: words go to the hold register)."""
        c = self.cfg
        dp, dm = self.rx_r2, self.rx_m2
        edge = dp != self.rx_lv
        self.rx_lv = dp
        if not self.rx_armed or self.rx_state == RX_DONE:
            return False
        if self.rx_state == RX_IDLE:
            if edge:                                     # leaving J: SYNC's first K
                self.rx_state, self.rx_run, self.usb_rlast = RX_HUNT, 0, 0
                self.rx_gap = c.rxgap >> 1
            return False
        if edge:
            self.rx_gap = c.rxgap >> 1
            return False
        if self.rx_gap:
            self.rx_gap -= 1
            return False
        self.rx_gap = max(0, c.rxgap - 1)
        return self._usb_sample(dp, dm)

    def _usb_sample(self, dp, dm):
        c = self.cfg
        sym = {(0, 1): 0, (1, 0): 1}.get((dp, dm))       # 0 J, 1 K, None SE0 or SE1
        if self.rx_state == RX_HUNT:                     # SYNC: three or more 0s, then a 1
            if sym is None:
                self.rx_state, self.rx_run = RX_IDLE, 0
                return False
            bit = int(sym == self.usb_rlast)
            self.usb_rlast = sym
            if bit == 0:
                self.rx_run = min(63, self.rx_run + 1)
            elif self.rx_run >= 3:
                self.rx_state = RX_DATA
                self.events["rx_lock"] += 1
                self.usb_rones, self.usb_nbits, self.usb_pid, self.usb_crc = 1, 0, 0, 0xFFFF
                self.usb_serr = self.usb_bad = self.usb_eop = False
                self.rx_sh, self.rx_bits = 0, 0
            else:
                self.rx_state, self.rx_run = RX_IDLE, 0
            return False
        if self.usb_eop:                                 # SE0 seen: the first other sample ends the packet
            if (dp, dm) == (0, 0):
                return False
            self._usb_end(good_j=(sym == 0))
            return False
        if (dp, dm) == (0, 0):                           # SE0: the EOP; any partial word is written
            self.usb_eop = True
            if self.rx_bits:
                w = (self.rx_sh >> (16 - self.rx_bits)) if c.in_right else self.rx_sh & ((1 << self.rx_bits) - 1)
                self.rx_left, self.rx_bits = self.rx_bits, 0
                return self._rx_write(w)
            return False
        if sym is None:                                  # SE1
            self.usb_bad = True
            return False
        bit = int(sym == self.usb_rlast)
        self.usb_rlast = sym
        if self.usb_rones == 6:                          # the stuff bit: dropped; a 1 here is seven 1s
            if bit:
                self.usb_serr = True
            self.usb_rones = 0
            return False
        self.usb_rones = self.usb_rones + 1 if bit else 0
        self.rx_sh = (self.rx_sh >> 1) | (bit << 15) if c.in_right else ((self.rx_sh << 1) | bit) & M16
        self.usb_nbits = min(255, self.usb_nbits + 1)
        if self.usb_nbits == 8:
            self.usb_pid = (self.rx_sh >> 8) & 0xFF if c.in_right else self.rx_sh & 0xFF
        elif self.usb_nbits > 8:                         # the fixed CRC16 checker, from the bit after the PID
            self.usb_crc = crc_step(self.usb_crc, 0xA001, bit) & M16
        self.rx_bits += 1
        if self.rx_bits == 16:
            self.rx_bits = 0
            return self._rx_write(self.rx_sh)
        return False

    def _usb_end(self, good_j):
        """The packet has ended: USBSTAT and the ACK-it flag latched, the frame ready (WAIT 25)."""
        nb, pid = self.usb_nbits, self.usb_pid
        pid_ok = nb >= 8 and (pid >> 4) == ((pid & 15) ^ 15)
        crc_ok = nb >= 24 and self.usb_crc == USB_CRC16_RESIDUE
        bad = nb % 8 != 0 or self.usb_bad or not good_j
        self.usb_pkts = (self.usb_pkts + 1) & 3
        self.usb_stat = ((pid & 15) | int(pid_ok) << 4 | int(crc_ok) << 5 | int(self.usb_serr) << 6 | int(bad) << 7
                         | min(15, nb // 8) << 10 | self.usb_pkts << 14)
        self.usb_ack = pid_ok and (pid & 15) in (0x3, 0xB) and crc_ok and not self.usb_serr and not bad
        self.usb_eop = False
        self.rx_ready, self.rx_state = True, RX_DONE
        self.events["rx_frame"] += 1

    def _rx_write(self, w):
        if self.mode == MODE_FDX:                     # full duplex: into the hold register, then the receive ring
            held = self.rx_hold is not None
            if len(self.rxb) + int(held) >= self.cfg.fdx_split[1] or (held and not self._hold_free):
                self.rx_over = True
                self.events["rx_over"] += 1
                return False
            self._new_hold = w & M16
            self.rx_words = min(2 * self.cfg.ser_depth - 1, self.rx_words + 1)
            return False
        if len(self.txf) >= self.cfg.tx_depth:
            self.rx_over = True
            self.events["rx_over"] += 1
            return False
        self.txf.append(w & M16)
        self.rx_words = min(2 * self.cfg.ser_depth - 1, self.rx_words + 1)
        return True

    # ---- the CRC unit: one system clock (docs/isa.md, CRC unit) ----
    def _crc_clock(self, ser_bit):
        c = self.cfg
        if not c.crc_unit:
            return
        if self._crc_clr:
            self.crc = c.crcinit & M32
        elif c.ser and c.crc_ser:
            if ser_bit is not None:
                self.crc = crc_step(self.crc, c.crcpoly, ser_bit)
        elif self._crc_in is not None:
            self.crc = crc_step(self.crc, c.crcpoly, self._crc_in)

    def _tick(self):
        self.ticks += 1
        if self.sw_run:
            self.sw = min(M16, self.sw + 1)
        if self.delay > 0:
            self.delay -= 1
            return
        self._execute(self.mem[self.pc])

    def _next_pc(self):
        return self.cfg.wrap_bottom % PWORDS if self.pc == self.cfg.wrap_top % PWORDS else (self.pc + 1) % PWORDS

    def _flag(self, n):
        return (self._flags0 >> (n & 7)) & 1

    def _tx_takeable(self):
        """A PULL would take a word now: the head is ready, the serialiser is not busy, the buffer is the program's."""
        return self._tx_ready0 and not self.ser_busy and not self.rx_mode

    def _status(self):
        return (min(len(self.txf), 15) | ((len(self.rxf) & 15) << 4) | int(self.ser_busy) << 8
                | int(self.ser_under) << 9 | int(self.usb_on and self.usb_ack) << 10)

    def _execute(self, w):
        c = self.cfg
        op = (w >> 28) & 15
        side_en = (w >> 27) & 1 and c.side_count > 0
        side_val = (w >> 24) & ((1 << c.side_count) - 1)
        delay = (w >> 16) & 0xFF
        a = w & M16
        if delay > 31:
            self.events["long_delay"] += 1
        if side_en and c.side_count == 3:
            self.events["side3"] += 1
        if op in (8, 9):
            self.events["setx"] += 1
        elif op in (10, 11):
            self.events["addx"] += 1
        elif op == 0 and (a >> 12) >= 8:
            self.events["jmp_new"] += 1
        elif op == 5 and (a >> 8) & 7 >= 3 and (a >> 12) & 15 in (1, 2, 6, 7):
            self.events["alu"] += 1
        elif op == 1 and (a >> 11) & 7 == 2:
            self.events["wait_flag"] += 1
        elif op == 12 and a >> 14 == 2:
            self.events["flag_wait"] += 1

        jump = None        # new pc if this instruction jumps
        stall = False

        if op == 0:                                    # JMP
            cond, clear, fl, addr = a >> 12, (a >> 11) & 1, (a >> 8) & 7, a & 0xFF
            if cond == 0:    take = True
            elif cond == 1:  take = self.x == 0
            elif cond == 2:  take = self.x != 0; self.x = (self.x - 1) & M16
            elif cond == 3:  take = self.y == 0
            elif cond == 4:  take = self.y != 0; self.y = (self.y - 1) & M16
            elif cond == 5:  take = self.x != self.y
            elif cond == 6:  take = self._pin(c.jmp_pin) == 1
            elif cond == 7:  take = self.osr_count < 16
            elif cond == 8:  take = self._flag(fl) == 1
            elif cond == 9:  take = self._flag(fl) == 0
            elif cond == 10: take = self._pin(c.jmp_pin) == 0
            elif cond == 11: take = self.x < self.y
            elif cond == 12: take = self.x == self.y
            elif cond == 13: take = self._tx_takeable()
            else:            take = False                  # 14, 15 reserved: never
            if take:
                jump = addr
                if cond == 8 and clear:
                    self.flag_clr |= 1 << fl

        elif op == 1:                                  # WAIT
            level, timeout, src, clear, idx = a >> 15, (a >> 14) & 1, (a >> 11) & 7, (a >> 10) & 1, a & 31
            if src == 0:   v = self._pin(idx)
            elif src == 1: v = self._pin(c.in_base + idx)
            elif src == 2: v = self._flag(idx)
            elif src == 3:
                v = int(c.ser and self.ser_busy)
                if c.ser:
                    self.events["wait_ser"] += 1
            elif src == 4: v = int(c.ser and self.rx_ready)
            else:          v = 0                         # 5-7 reserved: read 0
            if v != level:
                if timeout and self.y == 0:
                    jump = c.fault_addr
                else:
                    if timeout:
                        self.y = (self.y - 1) & M16
                    stall = True
            elif src == 2 and clear and level == 1:
                self.flag_clr |= 1 << (idx & 7)

        elif op == 2:                                  # IN
            src, n = (a >> 13) & 7, (a & 15) or 16
            data = {0: lambda: self._pins_from(c.in_base, 16), 1: lambda: self.x, 2: lambda: self.y,
                    3: lambda: 0, 4: lambda: self.isr, 5: lambda: self.osr,
                    6: lambda: self.sw, 7: lambda: self.crc & M16}[src]()
            if src == 7:
                self.events["in_crc"] += 1
            data &= (1 << n) - 1
            if c.in_right:
                self.isr = ((self.isr >> n) | (data << (16 - n))) & M16 if n < 16 else data
            else:
                self.isr = ((self.isr << n) | data) & M16
            self.isr_count = min(16, self.isr_count + n)
            # the CRC unit (IN mode) takes the first bit shifted in: bit 0 (right) or bit n-1 (left)
            self._crc_in = data & 1 if c.in_right else (data >> (n - 1)) & 1

        elif op == 3:                                  # OUT
            dst, n = (a >> 13) & 7, (a & 15) or 16
            mask = (1 << n) - 1
            if c.out_right:
                data = self.osr & mask
                self.osr = (self.osr >> n) & M16 if n < 16 else 0
            else:
                data = (self.osr >> (16 - n)) & mask
                self.osr = (self.osr << n) & M16
            self.osr_count = min(16, self.osr_count + n)
            if dst == 0:   self.out_val = self._write(self.out_val, c.out_base, n, data)
            elif dst == 1: self.x = data
            elif dst == 2: self.y = data
            elif dst == 4: self.out_dir = self._write(self.out_dir, c.out_base, n, data)
            elif dst == 5: jump = data & 0xFF
            elif dst == 6: self.isr, self.isr_count = data, n

        elif op == 4:                                  # PUSH / PULL
            is_pull, cond, block = a >> 15, (a >> 14) & 1, (a >> 13) & 1
            if not is_pull:
                cap = c.ser and self.mode == MODE_CAP      # capture: engine 0's PUSH fills the buffer
                full = (self._tx0 >= c.tx_depth) if cap else len(self.rxf) >= FIFO_DEPTH
                if cond and self.isr_count < 16:
                    pass
                elif full:
                    if block:
                        stall = True
                    else:
                        self._err_set |= 1                 # dropped
                        if cap:
                            self.events["cap_drop"] += 1
                            self.rx_over = True
                            self.events["rx_over"] += 1
                elif cap:
                    self.events["cap_push"] += 1
                    self.txf.append(self.isr)
                    self._cap_wrote = True
                    self.rx_words = min(2 * c.ser_depth - 1, self.rx_words + 1)
                    if self._tx0 + 1 >= c.tx_depth:
                        self.rx_ready = True               # the buffer is full
                        self.events["cap_full"] += 1
                    self.isr, self.isr_count = 0, 0
                else:
                    self.rxf.append(self.isr)
                    self.isr, self.isr_count = 0, 0
            else:
                if self.ser_busy:
                    self.events["pull_busy"] += 1
                if cond and self.osr_count < 16:
                    pass
                elif not self._tx_takeable():          # while the serialiser is busy, or in receive or capture
                    # mode, the FIFO is not the program's: PULL finds it empty
                    if self.txf and not self.ser_busy:
                        self.events["pull_not_ready"] += 1
                    if block:
                        stall = True
                    else:
                        self.osr, self.osr_count = self.x, 0
                else:
                    self.osr, self.osr_count = self.txf.popleft(), 0
                    self._tx_popped = True

        elif op == 5:                                  # MOV
            dst, mop, src = (a >> 12) & 15, (a >> 8) & 7, a & 15
            v = {0: lambda: self._pins_from(c.in_base, 16), 1: lambda: self.x, 2: lambda: self.y,
                 3: lambda: 0, 4: lambda: self.sw, 5: self._status, 6: lambda: self.isr, 7: lambda: self.osr,
                 8: lambda: self._flags0}.get(src, lambda: 0)()
            if mop == 1:
                v = ~v & M16
            elif mop == 2:
                v = _bitrev16(v)
            elif mop >= 3 and dst in (1, 2, 6, 7):     # the ALU: the destination's value op= the source
                d = {1: self.x, 2: self.y, 6: self.isr, 7: self.osr}[dst]
                v = {3: d + v, 4: d - v, 5: d ^ v, 6: d & v, 7: d | v}[mop] & M16
            if dst == 0:   self.out_val = self._write(self.out_val, c.out_base, c.out_count, v)
            elif dst == 1: self.x = v
            elif dst == 2: self.y = v
            elif dst == 3: self._start = v             # mov ser: start a frame of v words (0 stops); engine 0 only
            elif dst == 5: jump = v & 0xFF
            elif dst == 6: self.isr, self.isr_count = v, 0
            elif dst == 7: self.osr, self.osr_count = v, 0

        elif op == 6:                                  # SET
            dst, v = (a >> 13) & 7, a & 31
            if dst == 0:   self.out_val = self._write(self.out_val, c.set_base, c.set_count, v)
            elif dst == 1: self.x = v
            elif dst == 2: self.y = v
            elif dst == 4: self.out_dir = self._write(self.out_dir, c.set_base, c.set_count, v)

        elif op == 7:                                  # TIME
            act = (a >> 13) & 7
            if act == 0:   self.sw, self.sw_run = 0, True
            elif act == 1: self.sw_run = False
            elif act == 2: self.x = self.sw
            elif act == 3: self.y = self.sw
            elif act == 4: self.isr, self.isr_count = self.sw, 16
            elif act == 5:
                self._crc_clr = True                   # time crc reset
                self.events["time_crc"] += 1

        elif op == 8:  self.x = a                      # SETX
        elif op == 9:  self.y = a                      # SETY
        elif op == 10: self.x = (self.x + a) & M16     # ADDX
        elif op == 11: self.y = (self.y + a) & M16     # ADDY

        elif op == 12:                                 # FLAG
            act, fl = a >> 14, a & 7
            if act == 0:
                self.flag_set |= 1 << fl
            elif act == 1:
                self.flag_clr |= 1 << fl
            elif act == 2:                             # set, then wait until clear
                if not self.fwait:
                    self.flag_set |= 1 << fl
                    self.fwait = True
                    stall = True
                elif self._flag(fl):
                    stall = True
                else:
                    self.fwait = False
        # 13-15 reserved: nothing

        # side-set happens on every executed step, stalled or not, and wins over the instruction
        if side_en and c.side_dir:
            self.out_dir = self._write(self.out_dir, c.side_base, c.side_count, side_val)
        elif side_en:
            self.out_val = self._write(self.out_val, c.side_base, c.side_count, side_val)

        self.stalled = stall
        if stall:
            return
        self.delay = delay
        self.pc = jump % PWORDS if jump is not None else self._next_pc()
