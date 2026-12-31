"""MicroPython host for the protocol chip (instruction set v1.0), on a Raspberry Pi Pico 2 (RP2350). The same job
esp32/chip_test does, in Python, and the job the Tiny Tapeout demo board's RP2350 will do for the real chip: everything goes
through the 16-bit SPI host port (docs/host_port.md): command [15] read, [14:12] engine, [11:6] cluster, [5:0] register, then
16-bit words. In one transaction the register number moves on after each word, except on the ports (TX FIFO 0x26, RX FIFO
0x27, PDATA 0x01), which stay put.

v1.0 (the register map in docs/host_port.md):
- programs are 64 instructions of 32 bits, written through PADDR (0x00) and PDATA (0x01): one transaction writes PADDR = 0
  and then two words per instruction, the high half first (load_program);
- START (0x02) and FAULT (0x03) have their own registers; WRAP (0x22) is [7:0] bottom, [15:8] top; MISC (0x24) [10] is
  LISTEN (the engine drives no pin; side-set enable is in each instruction); INCFG (0x25) is [4:0] in_base, [9:5] jmp_pin;
- the debug window 0x04-0x09 (PC, X, Y, ISR, OSR, COUNTS), ERR (0x0A), TXSRC (0x0B, the FIFO patch);
- chip-wide FLAGS (0x3D), IRQEN (0x3E), RUN (0x3F); ID (0x2A) [7:4] version 3; SIG (0x3C), 0 after reset: the host writes
  its signature once everything is set up (mark_ready) and checks it from time to time (healthy): a reset or a supply
  dip that scrambled the flip-flops shows as a wrong signature, and the host then resets the chip and sets it up again.
setup() loads a program from its record in programs.py (words, wrap, side-set width and direction, fault label) and
writes every setting register, so no script packs WRAP, MISC or INCFG by hand.

Wiring (Pico pin -> chip; SPI0 on its default pins): GP17 (pin 22) CS, GP18 (pin 24) SCK, GP19 (pin 25) MOSI,
GP16 (pin 21) MISO, GP20 (pin 26) IRQ, GND. The board's own pins: docs/bench_wiring.md.
Copy to the Pico with pico/put.ps1, run with pico/run.ps1. On the PC: python model/pico_sim.py pico/<script>.py.
"""
from machine import Pin, SPI
import time

# per engine
R_PADDR, R_PDATA, R_START, R_FAULT = 0x00, 0x01, 0x02, 0x03
R_PC, R_X, R_Y, R_ISR, R_OSR, R_COUNTS = 0x04, 0x05, 0x06, 0x07, 0x08, 0x09
R_ERR, R_TXSRC = 0x0A, 0x0B
R_CTRL, R_CLKDIV, R_WRAP, R_OUTCFG, R_MISC, R_INCFG = 0x20, 0x21, 0x22, 0x23, 0x24, 0x25
R_TX, R_RX, R_STATUS, R_FILTER, R_ID = 0x26, 0x27, 0x28, 0x29, 0x2A
R_SERCFG, R_SERDIV = 0x2B, 0x2C
R_CRCPOLY_LO, R_CRCPOLY_HI, R_CRCINIT_LO, R_CRCINIT_HI, R_CRC_LO, R_CRC_HI, R_SERSTAT = 0x2D, 0x2E, 0x2F, 0x30, 0x31, 0x32, 0x33
R_RXCFG, R_RXGAP, R_RXSTAT, R_RXDATA, R_SERLEVEL, R_RXWORDS = 0x34, 0x35, 0x36, 0x37, 0x38, 0x39
# chip-wide (any engine number reaches them)
R_SIG, R_FLAGS, R_IRQEN, R_RUN = 0x3C, 0x3D, 0x3E, 0x3F
SIGNATURE = 0xA5C3          # what mark_ready writes to SIG (any value but 0 would do)
ENG_A, ENG_B, ENG_C, ENG_D = 0, 1, 2, 3
PWORDS = 64                  # instructions an engine holds
ID_VERSION = 3               # ID [7:4] on a v1.0 chip
ERR_PUSH_DROPPED, ERR_TX_DROPPED, ERR_RX_EMPTY = 1, 2, 4
SER_KEY = 0xA000             # SERCFG [15:13] = 101: the write may change engine 0's mode ([8:7])
MODE_TX, MODE_RX, MODE_FDX, MODE_CAP = 0, 1, 2, 3


def wrap_reg(bottom, top):
    """WRAP (0x22): [7:0] wrap_bottom, [15:8] wrap_top."""
    return (bottom & 0xFF) | (top & 0xFF) << 8


def outcfg_reg(out_base=0, out_count=0, set_base=0):
    """OUTCFG (0x23): [4:0] out_base, [9:5] out_count (0-16), [14:10] set_base."""
    return (out_base & 31) | (out_count & 31) << 5 | (set_base & 31) << 10


def misc_reg(set_count=0, side_base=0, side_count=0, out_right=False, in_right=False, side_dir=False, listen=False):
    """MISC (0x24): [2:0] set_count, [7:3] side_base, [9:8] side_count (0-3), [10] LISTEN (drive no pin), [11] out_right,
    [12] in_right, [13] side_dir."""
    return ((set_count & 7) | (side_base & 31) << 3 | (side_count & 3) << 8 | int(bool(listen)) << 10
            | int(bool(out_right)) << 11 | int(bool(in_right)) << 12 | int(bool(side_dir)) << 13)


def incfg_reg(in_base=0, jmp_pin=0):
    """INCFG (0x25): [4:0] in_base, [9:5] jmp_pin."""
    return (in_base & 31) | (jmp_pin & 31) << 5


class Chip:
    def __init__(self, chip_hz=40_000_000, spi_hz=1_000_000):
        self.chip_hz = chip_hz
        self.spi = SPI(0, baudrate=spi_hz, polarity=0, phase=0, bits=8, firstbit=SPI.MSB,
                       sck=Pin(18), mosi=Pin(19), miso=Pin(16))
        self.cs = Pin(17, Pin.OUT, value=1)
        self.irq = Pin(20, Pin.IN)

    @staticmethod
    def cmd(rd, eng, reg):
        return (0x8000 if rd else 0) | ((eng & 7) << 12) | (reg & 0x3F)

    def _send(self, b):
        self.cs(0); time.sleep_us(2)
        self.spi.write(b)
        time.sleep_us(2); self.cs(1); time.sleep_us(5)

    def write(self, eng, reg, value):
        c = self.cmd(False, eng, reg)
        self._send(bytes((c >> 8, c & 255, (value >> 8) & 255, value & 255)))

    def write_burst(self, eng, reg, values):
        """One transaction: the command, then every word (to reg, reg + 1, ...; a port takes them all)."""
        b = bytearray(2 + 2 * len(values))
        c = self.cmd(False, eng, reg)
        b[0], b[1] = c >> 8, c & 255
        for i, v in enumerate(values):
            b[2 + 2 * i], b[3 + 2 * i] = (v >> 8) & 255, v & 255
        self._send(b)

    def read(self, eng, reg):
        c = self.cmd(True, eng, reg)
        self.cs(0); time.sleep_us(2)
        self.spi.write(bytes((c >> 8, c & 255)))
        d = self.spi.read(2)
        time.sleep_us(2); self.cs(1); time.sleep_us(5)
        return (d[0] << 8) | d[1]

    def load_program(self, eng, words):
        """The engine must be stopped (PDATA is ignored while it runs). One transaction: PADDR = 0, then PDATA, the high
        half and the low half of each instruction; unused words are zero (JMP 0), so a stray pc lands at the start."""
        if len(words) > PWORDS:
            raise ValueError("%d instructions: an engine holds %d" % (len(words), PWORDS))
        v = [0]
        for w in list(words) + [0] * (PWORDS - len(words)):
            v.append((w >> 16) & 0xFFFF)
            v.append(w & 0xFFFF)
        self.write_burst(eng, R_PADDR, v)

    def setup(self, eng, prog, clkdiv=0, out_base=0, out_count=0, set_base=0, set_count=0, side_base=0,
              out_right=False, in_right=False, in_base=0, jmp_pin=0, start=0):
        """Stop the engine, load a program from its record (programs.PROGRAMS[name], or the name, looked up there) and
        write every setting: START, FAULT (the record's fault label, else 0), CLKDIV, WRAP, OUTCFG, MISC (side-set width
        and direction from the record), INCFG. `start` is an address or a label name. Returns the record. The engine is
        left stopped."""
        if isinstance(prog, str):
            from programs import PROGRAMS
            prog = PROGRAMS[prog]
        if isinstance(start, str):
            start = prog["labels"][start]
        self.stop(eng)
        self.load_program(eng, prog["words"])
        self.write(eng, R_START, start)
        self.write(eng, R_FAULT, prog["fault"])
        self.write(eng, R_CLKDIV, clkdiv)
        self.write(eng, R_WRAP, wrap_reg(prog["wrap_bottom"], prog["wrap_top"]))
        self.write(eng, R_OUTCFG, outcfg_reg(out_base, out_count, set_base))
        self.write(eng, R_MISC, misc_reg(set_count, side_base, prog["side_count"], out_right, in_right, prog["side_dir"]))
        self.write(eng, R_INCFG, incfg_reg(in_base, jmp_pin))
        return prog

    def chip_id(self):
        return self.read(ENG_A, R_ID)

    def mark_ready(self, sig=SIGNATURE):
        """Write the signature to SIG (0x3C) once every engine is set up."""
        self.write(ENG_A, R_SIG, sig)

    def healthy(self, expect_id, sig=SIGNATURE):
        """True while the chip still holds what the host gave it: the ID reads as expected and SIG still holds the
        signature. False after a reset, or a supply dip that scrambled the flip-flops: then reset the chip (rst_n) and
        set it up again."""
        return self.read(ENG_A, R_ID) == expect_id and self.read(ENG_A, R_SIG) == sig

    def drain(self, eng):
        while self.read(eng, R_STATUS) & 0x70:
            self.read(eng, R_RX)

    def rx_level(self, eng):
        return (self.read(eng, R_STATUS) >> 4) & 7

    def tx_level(self, eng):
        return self.read(eng, R_STATUS) & 7

    def running(self, eng):
        return (self.read(eng, R_STATUS) >> 8) & 1

    def stop(self, eng):
        self.write(eng, R_CTRL, 0)

    def start(self, eng):
        self.write(eng, R_CTRL, 1)

    # ---- v1.0: chip-wide flags, IRQ mask, group start; per engine the debug window, ERR and the FIFO patch
    def flags(self):
        return self.read(ENG_A, R_FLAGS) & 0xFF

    def set_flags(self, set_mask=0, clear_mask=0):
        """FLAGS write: [7:0] set these, [15:8] clear these (a set beats a clear)."""
        self.write(ENG_A, R_FLAGS, (set_mask & 0xFF) | (clear_mask & 0xFF) << 8)

    def run_mask(self, mask=None):
        """RUN (0x3F): with a mask, every engine's run bit in one write (group start and stop); returns the bits."""
        if mask is not None:
            self.write(ENG_A, R_RUN, mask & 0xFF)
        return self.read(ENG_A, R_RUN) & 0xFF

    def irq_enable(self, flag_mask=0, engine_mask=0xFF):
        """IRQEN: [7:0] the flags that raise IRQ, [15:8] the engines whose RX FIFO (engine 0: or a frame) does."""
        self.write(ENG_A, R_IRQEN, (flag_mask & 0xFF) | (engine_mask & 0xFF) << 8)

    def debug(self, eng):
        """The debug window: the engine's registers now."""
        counts = self.read(eng, R_COUNTS)
        return {"pc": self.read(eng, R_PC), "x": self.read(eng, R_X), "y": self.read(eng, R_Y),
                "isr": self.read(eng, R_ISR), "osr": self.read(eng, R_OSR),
                "isr_count": counts & 31, "osr_count": (counts >> 8) & 31}

    def err(self, eng, clear=False):
        """ERR (sticky): [0] a PUSH noblock dropped, [1] a host TX write dropped, [2] a host RX read found it empty."""
        e = self.read(eng, R_ERR) & 7
        if clear and e:
            self.write(eng, R_ERR, e)
        return e

    def patch(self, eng, source=None):
        """TXSRC: feed this engine's TX FIFO from engine `source`'s RX FIFO (None: from the host again)."""
        self.write(eng, R_TXSRC, 0 if source is None else 8 | (source & 7))
