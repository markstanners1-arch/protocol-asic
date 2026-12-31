"""programs/can_tx.asm (engine 0) and programs/can_rx.asm (engine 1) as one CAN 2.0A node on the engine model (v1.0
instruction set, model/cluster.py for the shared flags), with the reference node model/can_node.py on the same bus.

The bus: each node drives through a transceiver (2 clocks from TXD to the bus) and hears it through the same transceiver
(2 clocks from the bus to RXD); the bus is the wired AND of the drivers (0 dominant). The chip's TXD is engine pin 0,
driven open drain by both engines' directions (the lowest engine driving a pin wins; both drive 0); RXD is engine pin 1.
The host (this test) packs each frame for can_tx (word N, then the bits from ID10 to the CRC, inverted, MSB first),
reads can_tx's reply words and unpacks can_rx's words back into frames.

Checks, at 500 kbit/s (clkdiv 0, 80 clocks a bit) and 125 kbit/s (clkdiv 3, 320 clocks a bit):
  1. the chip sends, the reference receives and acknowledges: 0, 1, 3 and 8 data bytes, identifiers and data with long
     runs of equal bits (stuffing), DLC 12 (8 bytes), frames queued back to back; can_tx replies 1; can_rx hands the
     host each frame (its own) with status 1; the chip's falling edges on TXD sit on the 80-tick grid to the tick
  2. the reference sends, the chip receives and acknowledges (the same frames); the reference's clock 0.5 % fast and slow
     (resynchronisation); can_rx's sample points 55-85 % into the reference's bits
  3. arbitration: both start in the same clock, the chip has the lower identifier: the chip wins and is acknowledged, the
     reference loses, then sends its frame, which the chip receives; and the other way round: the chip loses (reply 2),
     receives and acknowledges the winner's frame, then the host queues its frame again and it goes out; a pair that
     differs only in the last identifier bit, with stuff bits inside the arbitration field
  4. both have a frame waiting when the last frame ends: the chip starts in the third intermission bit, the reference
     joins at once (its rule for a start of frame in intermission bit 3), the lower identifier wins
  5. no acknowledgement (the reference does not ACK): reply 0; a frame from the reference with a bad CRC: the chip's
     status word is not 1, it does not ACK
  6. both directions with the reference's clock 0.5 % fast and slow, ten random frames each way; arbitration with the
     reference's clock off
  7. built without the CRC unit (the Tiny Tapeout chip): frames still go both ways, but every status word reads 1, so a
     bad CRC is acknowledged and only the host's own CRC-15 check finds it
Run:  python model/test_can.py [500|125 ...]   (default both)   "quick" runs a shorter list (for the planted-bug check)
Set CAN_DIR to load the .asm files from another directory (the planted-bug check runs on copies).
"""
import os
import sys
from collections import deque

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, HERE)
from asm import assemble  # noqa: E402
from engine import Engine, Config  # noqa: E402
import engine as engine_mod  # noqa: E402
from cluster import Cluster  # noqa: E402
from can_node import CanNode, frame_bits, crc15, rev15  # noqa: E402

engine_mod.CHECK_RANGES = False            # speed: the ranges are checked by the other tests
PROG_DIR = os.environ.get("CAN_DIR", os.path.join(ROOT, "programs"))
TX_PROG = assemble(open(os.path.join(PROG_DIR, "can_tx.asm")).read())
RX_PROG = assemble(open(os.path.join(PROG_DIR, "can_rx.asm")).read())
TXD, RXD = 0, 1
TICKS_A_BIT = 80
LINE = 2                                   # transceiver delay each way, clocks
SYNC = 2                                   # the engines' input synchroniser, clocks
SAMP = RX_PROG.labels["samp"]


def ticks_up(clocks, clkdiv):
    return -(-clocks // (clkdiv + 1))


def timed_rx_prog(clkdiv):
    """The host's bit-timing step, as it would set a CAN controller's bit timing: can_rx's start-of-frame delay (sof_d)
    set for the rate and the transceiver so that can_tx's start of frame lasts 80 ticks on TXD. can_tx's edge reaches
    can_rx's WAIT LINE + LINE + SYNC clocks after TXD moved, counted in whole ticks."""
    words = list(RX_PROG.words)
    a = RX_PROG.labels["sof_d"]
    words[a] = (words[a] & ~(0xFF << 16)) | ((51 - ticks_up(2 * LINE + SYNC, clkdiv)) << 16)
    return words

fails = 0
checks = 0


def check(what, got, want):
    global fails, checks
    checks += 1
    good = got == want
    if not good:
        fails += 1
    print(f"  {'ok  ' if good else 'FAIL'} {what}" + ("" if good else f": got {got!r}, want {want!r}"))
    return good


def check_true(what, cond, detail=""):
    return check(what + (f" ({detail})" if detail else ""), bool(cond), True)


# ---- the host's side of the chip ----
def tx_words(ident, data, dlc=None):
    """can_tx's words for one frame: N, then the bits from ID10 to the CRC, inverted, MSB first, padded."""
    bits = frame_bits(ident, data, dlc)[1:]                      # can_tx sends the start of frame itself
    inv = [1 - b for b in bits]
    inv += [0] * (-len(inv) % 16)
    words = [int("".join(map(str, inv[k:k + 16])), 2) for k in range(0, len(inv), 16)]
    return [len(words)] + words


def parse_rx(words):
    """can_rx's word stream back into frames: (id, data bytes, dlc, status word, CRC good by the host's own check)."""
    frames, i = [], 0
    while i + 2 <= len(words):
        w0, w1 = words[i], words[i + 1]
        bits = [(w0 >> k) & 1 for k in (5, 4, 3, 2, 1, 0)] + [(w1 >> (15 - k)) & 1 for k in range(16)]
        dlc = int("".join(map(str, bits[15:19])), 2)
        n = min(dlc, 8)
        rest = 8 * n + 12
        nfull, part = divmod(rest, 16)
        need = 2 + nfull + 2
        if i + need > len(words):
            break
        for w in words[i + 2:i + 2 + nfull]:
            bits += [(w >> (15 - k)) & 1 for k in range(16)]
        pw = words[i + 2 + nfull]
        bits += [(pw >> (part - 1 - k)) & 1 for k in range(part)]
        status = words[i + 3 + nfull]
        ident = int("".join(map(str, bits[1:12])), 2)
        data = bytes(int("".join(map(str, bits[19 + 8 * k:27 + 8 * k])), 2) for k in range(n))
        frames.append((ident, data, dlc, status, crc15(bits) == 0 and bits[0] == 0))
        i += need
    return frames, words[i:]


class Rig:
    """The chip (two engines in a cluster), the reference node and the bus, one system clock at a time."""

    def __init__(self, clkdiv, ref_ppm=0, ref_ack=True, crc_unit=True):
        self.div = clkdiv
        self.bit_clocks = TICKS_A_BIT * (clkdiv + 1)
        tx = Engine(TX_PROG, Config.for_program(TX_PROG, clkdiv=clkdiv, set_base=TXD, set_count=1, jmp_pin=RXD,
                                                 out_right=False, ser=True, ser_depth=1024))
        rx = Engine(timed_rx_prog(clkdiv), Config.for_program(RX_PROG, clkdiv=clkdiv, set_base=TXD, set_count=1, in_base=RXD,
                                                 jmp_pin=RXD, in_right=False, fault_addr=RX_PROG.labels["late"],
                                                 crcpoly=rev15(0x4599), crcinit=0, crc_unit=crc_unit))
        self.clu = Cluster([tx, rx])
        self.tx, self.rx = tx, rx
        self.ref = CanNode(bit_clocks=self.bit_clocks, sp_clocks=self.bit_clocks * 3 // 4, sjw=self.bit_clocks // 8,
                           ppm=ref_ppm, ack=ref_ack)
        self.t = 0
        self.txd = 1                                # the chip's TXD pad (pull-up: 1 when nobody drives)
        self.chip_out = deque([1] * LINE)           # TXD to the bus
        self.ref_out = deque([1] * LINE)
        self.chip_in = deque([1] * LINE)            # the bus to RXD
        self.ref_in = deque([1] * LINE)
        self.bus = 1
        self.pending = []                           # host words for can_tx
        self.replies = []                           # can_tx's words
        self.rxw = []                               # can_rx's words
        self.txd_edges = []                         # (clock, new level) on the chip's TXD pad
        self.samples = []                           # clocks at which can_rx shifted in a bit
        self.ref_starts = []                        # clocks at which the reference started a bit while sending
        self.on_chip_sof = None                     # called once when the chip's TXD first goes low after it is set

    def queue(self, ident, data=b"", dlc=None):
        self.pending += tx_words(ident, data, dlc)

    def step(self):
        rxd = self.chip_in[0]
        pins = (rxd << RXD) | (self.txd << TXD)
        if self.pending and self.tx.tx_put(self.pending[0]):
            self.pending.pop(0)
        w = self.tx.rx_get()
        if w is not None:
            self.replies.append(w)
        w = self.rx.rx_get()
        if w is not None:
            self.rxw.append(w)
        if self.rx.div == 0 and self.rx.delay == 0 and self.rx.pc == SAMP:
            self.samples.append(self.t)
        self.clu.clock([dict(pins_in=pins), dict(pins_in=pins)])
        txd = 1
        for e in self.clu.eng:                      # the lowest engine driving the pin wins
            if (e.out_dir >> TXD) & 1:
                txd = (e.out_val >> TXD) & 1
                break
        if txd != self.txd:
            self.txd_edges.append((self.t, txd))
            if txd == 0 and self.on_chip_sof is not None:
                f, self.on_chip_sof = self.on_chip_sof, None
                f()
        self.txd = txd
        n0 = self.ref.tx_bits_started
        self.ref.clock(self.ref_in[0])
        if self.ref.tx_bits_started != n0:
            self.ref_starts.append(self.t)
        self.chip_out.append(self.txd)
        self.ref_out.append(self.ref.drive)
        self.bus = self.chip_out.popleft() & self.ref_out.popleft()
        self.chip_in.append(self.bus)
        self.chip_in.popleft()
        self.ref_in.append(self.bus)
        self.ref_in.popleft()
        self.t += 1

    def run_bits(self, n):
        for _ in range(n * self.bit_clocks):
            self.step()

    def run_until(self, cond, max_bits=2000):
        for _ in range(max_bits * self.bit_clocks):
            if cond():
                return True
            self.step()
        return cond()

    def quiet(self):
        """Nothing left to do: the host's words all taken by can_tx, both nodes idle, nobody transmitting."""
        return (not self.pending and not self.tx.txf and not self.ref.queue and self.ref.state == "idle"
                and self.clu.flags & 1 and not self.clu.flags & 2)

    def settle(self, max_bits=3000):
        ok = self.run_until(lambda: self.quiet(), max_bits)
        self.run_bits(12)
        return ok


def grid_check(rig, start, end, what):
    """The chip's TXD falling edges between two clocks: each on the 80-tick grid from the start of frame, to the clock."""
    edges = [(t, v) for t, v in rig.txd_edges if start <= t < end]
    if not edges:
        return check(what + ": TXD edges seen", False, True)
    bad, late, sof, last = [], [], None, None
    tick = rig.div + 1
    for t, v in edges:
        if v == 0 and (last is None or t - last > 10 * rig.bit_clocks):
            sof = t                                     # a start of frame: the grid starts again
        last = t
        off = (t - sof + rig.bit_clocks // 2) % rig.bit_clocks - rig.bit_clocks // 2
        if v == 0 and off != 0:
            bad.append(off)
        if v == 1 and not -2 * tick <= off <= tick:     # the delimiter's release is 2 ticks early
            late.append(off)
    return check_true(what + ": falling edges on the bit grid to the clock, rising within a tick or two", not bad and not late,
                      f"falling off by {bad[:4]}, rising off by {late[:4]}" if bad or late else "")


FRAMES = [
    (0x123, b"\x01\x02\x03", None),
    (0x000, b"", None),                          # start of frame + 11 dominant ID bits + 3 dominant: stuff bits
    (0x7FF, b"\xff" * 8, None),                  # long recessive runs
    (0x555, b"\x00" * 8, None),
    (0x0F0, b"\x55", None),
    (0x3E0, b"\x00\x00\xff\xff\x00\xff", None),
    (0x2A5, b"\x80\x01\x7f\xfe\x10\x20\x40\x08", 12),   # DLC 12: 8 bytes
    (0x57E, b"\xd7\x60\x84\x37\x81\x6b", None),       # the CRC ends in five equal bits: a stuff bit before the delimiter
    (0x6DE, b"\x6d\x88\x31\xc2\xb0", None),           # ... with an odd byte count
    (0x02B, b"", None),                                # a stuff bit right after can_rx's header point (bit 22)
    (0x028, b"\xf7\x54\xfb", None),                    # both
]
QUICK = FRAMES[:4]


def scenario_chip_sends(div, frames, ppm=0, label=""):
    print(f"\nChip sends, reference receives ({'500' if div == 0 else '125'} kbit/s, reference clock {ppm / 1e4:+.1f} %"
          f"{label})")
    rig = Rig(div, ref_ppm=ppm)
    rig.run_bits(14)                             # both integrate 11 recessive bits
    t0 = rig.t
    for ident, data, dlc in frames:
        rig.queue(ident, data, dlc)
    rig.settle()
    want = [(i, d) for i, d, _ in frames]
    check("the reference received every frame, in order", rig.ref.received, want)
    check("can_tx replied 'acknowledged' for each", rig.replies, [1] * len(frames))
    got, left = parse_rx(rig.rxw)
    check("can_rx gave the host each frame (its own), status 1, CRC good",
          [(i, d, s, c) for i, d, _, s, c in got], [(i, d, 1, True) for i, d in want])
    check("... with the DLC as sent", [g[2] for g in got], [len(d) if dl is None else dl for _, d, dl in frames])
    check("no words left over", left, [])
    check("the reference saw no errors", rig.ref.errors, [])
    grid_check(rig, t0, rig.t, "TXD")
    return rig


def scenario_ref_sends(div, frames, ppm=0, label=""):
    print(f"\nReference sends, chip receives ({'500' if div == 0 else '125'} kbit/s, reference clock {ppm / 1e4:+.1f} %"
          f"{label})")
    rig = Rig(div, ref_ppm=ppm)
    rig.run_bits(14)
    for ident, data, dlc in frames:
        rig.ref.send(ident, data, dlc)
    rig.settle()
    want = [(i, d) for i, d, _ in frames]
    check("the reference's frames were all acknowledged", rig.ref.tx_log, [("ack", i) for i, _ in want])
    got, left = parse_rx(rig.rxw)
    check("can_rx gave the host each frame, status 1, CRC good",
          [(i, d, s, c) for i, d, _, s, c in got], [(i, d, 1, True) for i, d in want])
    check("can_tx sent nothing", rig.replies, [])
    # can_rx's sample points against the reference's bit starts, both as times on the bus: the reference's drive
    # reaches the bus LINE clocks after it starts a bit; can_rx's IN reads the bus as it was LINE + SYNC clocks before
    starts = rig.ref_starts
    offs = []
    k = 0
    for t in rig.samples:
        while k + 1 < len(starts) and starts[k + 1] <= t:
            k += 1
        d = (t - SYNC - LINE) - (starts[k] + LINE) if starts else -1
        if 0 <= d < rig.bit_clocks:
            offs.append(d / rig.bit_clocks)
    lo, hi = (min(offs), max(offs)) if offs else (0, 0)
    check_true("can_rx's sample points 55-85 % into the reference's bits", offs and 0.55 <= lo and hi <= 0.85,
               f"{lo:.1%} to {hi:.1%} over {len(offs)} bits")
    check("the reference saw no errors", rig.ref.errors, [])
    return rig


def scenario_arbitration(div, chip_id, ref_id, chip_data=b"\x11\x22", ref_data=b"\x33", ppm=0):
    win = "chip" if chip_id < ref_id else "reference"
    print(f"\nArbitration, both start together: chip {chip_id:#05x}, reference {ref_id:#05x} ({win} wins,"
          f" {'500' if div == 0 else '125'} kbit/s, reference clock {ppm / 1e4:+.1f} %)")
    rig = Rig(div, ref_ppm=ppm)
    rig.run_bits(14)
    rig.on_chip_sof = lambda: rig.ref.send(ref_id, ref_data)
    rig.queue(chip_id, chip_data)
    rig.run_until(lambda: rig.ref.queue or rig.ref.tx_log, 50)
    sof_gap = rig.ref.sof_clock - rig.txd_edges[-1][0] if rig.txd_edges else None
    check_true("the reference started its own frame within a clock of the chip", sof_gap is not None and abs(sof_gap) <= 1,
               f"{sof_gap} clocks")
    rig.settle()
    if chip_id < ref_id:
        check("can_tx: acknowledged", rig.replies, [1])
        check("reference: lost, then sent and acknowledged", rig.ref.tx_log, [("lost", ref_id), ("ack", ref_id)])
        check("the reference received the chip's frame", rig.ref.received, [(chip_id, chip_data)])
        order = [(chip_id, chip_data), (ref_id, ref_data)]
    else:
        check("can_tx: lost arbitration", rig.replies, [2])
        check("reference: acknowledged (by the chip)", rig.ref.tx_log, [("ack", ref_id)])
        check("the chip's FIFO is empty again (the lost frame's words dropped)", len(rig.tx.txf), 0)
        rig.queue(chip_id, chip_data)               # the host sends it again
        rig.settle()
        check("sent again: acknowledged", rig.replies, [2, 1])
        check("the reference received it", rig.ref.received, [(chip_id, chip_data)])
        order = [(ref_id, ref_data), (chip_id, chip_data)]
    got, left = parse_rx(rig.rxw)
    check("can_rx gave the host both frames in bus order, status 1",
          [(i, d, s) for i, d, _, s, _ in got], [(i, d, 1) for i, d in order])
    check("the reference saw no errors", rig.ref.errors, [])
    return rig


def scenario_intermission(div):
    print(f"\nBoth waiting when a frame ends: the chip starts in intermission bit 3, the reference joins"
          f" ({'500' if div == 0 else '125'} kbit/s)")
    rig = Rig(div)
    rig.run_bits(14)
    rig.queue(0x050, b"\x01")
    rig.run_until(lambda: rig.replies, 400)          # the first frame done
    rig.ref.send(0x040, b"\x02")                     # both now have a frame waiting
    rig.queue(0x041, b"\x03")
    rig.settle()
    check("can_tx: first acknowledged, then lost to 0x040, sent again by the host below", rig.replies[:2], [1, 2])
    check("reference: joined, won, acknowledged", rig.ref.tx_log, [("ack", 0x040)])
    check("the reference saw no overload or other errors", rig.ref.errors, [])
    rig.queue(0x041, b"\x03")
    rig.settle()
    check("the chip's frame goes out after", rig.replies, [1, 2, 1])
    got, _ = parse_rx(rig.rxw)
    check("can_rx: 0x050, 0x040, 0x041", [(i, s) for i, _, _, s, _ in got], [(0x050, 1), (0x040, 1), (0x041, 1)])


def scenario_no_ack_bad_crc(div):
    print(f"\nNo acknowledgement; a bad CRC ({'500' if div == 0 else '125'} kbit/s)")
    rig = Rig(div, ref_ack=False)
    rig.run_bits(14)
    rig.queue(0x321, b"\xaa\x55")
    rig.settle()
    check("nobody ACKs: can_tx replies 0", rig.replies, [0])
    check("the reference still received the frame", rig.ref.seen, [(0x321, b"\xaa\x55", True)])
    rig = Rig(div)
    rig.run_bits(14)
    rig.ref.corrupt_crc = True
    rig.ref.send(0x456, b"\x01\x02\x03\x04")
    rig.ref.send(0x457, b"\x05")
    rig.settle()
    got, _ = parse_rx(rig.rxw)
    check("bad CRC: the chip did not ACK it", rig.ref.tx_log, [("noack", 0x456), ("ack", 0x457)])
    check("... its status word is not 1, the host's CRC check fails too; the next frame is good",
          [(i, s != 1, c) for i, _, _, s, c in got], [(0x456, True, False), (0x457, False, True)])


def scenario_no_crc_unit(div):
    print(f"\nThe Tiny Tapeout chip: no CRC unit (CRC = 0) ({'500' if div == 0 else '125'} kbit/s)")
    rig = Rig(div, crc_unit=False)
    rig.run_bits(14)
    rig.ref.send(0x111, b"\x01\x02")
    rig.settle()
    rig.ref.corrupt_crc = True
    rig.ref.send(0x112, b"\x03")
    rig.settle()
    rig.queue(0x113, b"\x04")
    rig.settle()
    got, _ = parse_rx(rig.rxw)
    check("good frames still received and sent; status 1 for every frame (the CRC register reads 0)",
          [(i, s) for i, _, _, s, _ in got], [(0x111, 1), (0x112, 1), (0x113, 1)])
    check("so the bad-CRC frame was acknowledged (CAN would answer it with an error frame)", rig.ref.tx_log,
          [("ack", 0x111), ("ack", 0x112)])
    check("the host's own CRC-15 check finds it", [c for _, _, _, _, c in got], [True, False, True])
    check("can_tx: acknowledged", rig.replies, [1])


def random_frames(n, seed):
    import random
    r = random.Random(seed)
    out = []
    for _ in range(n):
        k = r.randint(0, 8)
        out.append((r.randrange(2048), bytes(r.randrange(256) for _ in range(k)), None))
    return out


def main(args):
    quick = "quick" in args
    rates = [a for a in args if a in ("500", "125")] or ["500", "125"]
    print(f"can_tx {len(TX_PROG.words)} words, can_rx {len(RX_PROG.words)} words (of 64)")
    for r in rates:
        div = 0 if r == "500" else 3
        scenario_chip_sends(div, QUICK if quick else FRAMES)
        scenario_ref_sends(div, QUICK if quick else FRAMES)
        if not quick:
            for ppm in (5000, -5000):
                scenario_chip_sends(div, FRAMES[:4], ppm=ppm)
                scenario_ref_sends(div, FRAMES[:4], ppm=ppm)
            scenario_chip_sends(div, random_frames(10, 1 + div), label=", 10 random frames")
            scenario_ref_sends(div, random_frames(10, 2 + div), label=", 10 random frames")
        scenario_arbitration(div, 0x100, 0x101)
        scenario_arbitration(div, 0x101, 0x100)
        if not quick:
            scenario_arbitration(div, 0x000, 0x001, b"", b"")
            scenario_arbitration(div, 0x001, 0x000, b"\xff", b"\x00")
            scenario_arbitration(div, 0x3A5, 0x3A4, b"\x01", b"\x02", ppm=5000)
            scenario_arbitration(div, 0x3A4, 0x3A5, b"\x01", b"\x02", ppm=-5000)
        scenario_intermission(div)
        scenario_no_ack_bad_crc(div)
        if not quick:
            scenario_no_crc_unit(div)
    print(f"\n{checks} checks: " + ("PASS" if fails == 0 else f"FAIL ({fails} wrong)"))
    return fails == 0


if __name__ == "__main__":
    sys.exit(0 if main(sys.argv[1:]) else 1)
