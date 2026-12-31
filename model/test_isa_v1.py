"""The v1.0 instruction set's new pieces on the model (docs/isa.md): long delays, the side-set enable and 3 side
pins, 16-bit SET and ADD, the MOV ALU, the new jump conditions, 64-word programs, the flags, the FIFO patch, capture
mode, the ERR bits and the IRQ mask. Each check states the clock-exact result the spec gives.

    python model/test_isa_v1.py
"""
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from asm import assemble, AsmError  # noqa: E402
from engine import Engine, Config, MODE_CAP  # noqa: E402
from cluster import Cluster  # noqa: E402

fails = 0
checks = 0


def check(what, got, want):
    global fails, checks
    checks += 1
    good = got == want
    if not good:
        fails += 1
    print(f"  {'ok   ' if good else 'WRONG'} {what}: {got!r}" + ("" if good else f" (want {want!r})"))


def eng_for(text, **kw):
    prog = assemble(text)
    return Engine(prog, Config.for_program(prog, **kw))


def prog64(lines):
    """A 64-word program: nop everywhere except the given {address: line}."""
    return "\n".join(lines.get(i, "nop") for i in range(64))


print("Long delays (0-255)")
e = eng_for("set pindirs, 1\nset pins, 1 [255]\nset pins, 0\n.wrap_target\nnop\n.wrap")
high = 0
for _ in range(300):
    e.clock()
    high += e.out_val & 1
check("pin high for 1 + 255 ticks", high, 256)
try:
    assemble("nop [256]")
    check("delay 256 refused", "accepted", "refused")
except AsmError:
    check("delay 256 refused", "refused", "refused")

print("Side-set: its own field, an enable bit, up to 3 pins")
e = eng_for(".side_set 3 opt\nnop side 5\nnop\nnop side 2 [7]", side_base=4)
e.clock(); check("side 5 on pins 4-6", (e.out_val >> 4) & 7, 5)
e.clock(); check("no side: pins kept", (e.out_val >> 4) & 7, 5)
e.clock(); check("side 2 with a delay of 7 (no longer shared)", ((e.out_val >> 4) & 7, e.delay), (2, 7))
try:
    assemble(".side_set 2\nnop")
    check("non-opt side-set needs side on every line", "accepted", "refused")
except AsmError:
    check("non-opt side-set needs side on every line", "refused", "refused")

print("16-bit SET, ADD and the MOV ALU")
e = eng_for("set x, 1000\nadd x, -1001\nset y, 40000\nadd y, 30000\nset x, 0x0F0F\nset y, 0x00FF\n"
            "xor x, y\nand x, y\nor x, y\nadd x, y\nsub x, y\nsub y, x\nset y, 0x1234\nadd pins, y\nset x, 3\nsub x, 5",
            out_count=16)
want = [("x", 1000), ("x", 0xFFFF), ("y", 40000), ("y", 4464), ("x", 0x0F0F), ("y", 0x00FF), ("x", 0x0FF0),
        ("x", 0x00F0), ("x", 0x00FF), ("x", 0x01FE), ("x", 0x00FF), ("y", 0), ("y", 0x1234), ("out_val", 0x1234),
        ("x", 3), ("x", 0xFFFE)]
for i, (reg, v) in enumerate(want):
    e.clock()
    check(f"step {i + 1}: {reg}", getattr(e, reg), v)

print("Jump conditions")


def jumps(cond_line, setup="", pins=0, flags=0, tx=False):
    lead = ("nop\n" if tx else "") + (setup + "\n" if setup else "")
    prog = assemble(lead + f"{cond_line}, there\nnop\nthere: nop")
    e = Engine(prog, Config.for_program(prog, jmp_pin=2))
    if tx:
        e.tx_put(0x55)                       # pushed in clock 1, seen from clock 2
    for _ in range(len(lead.splitlines()) + 1):
        e.clock(pins, flags=flags)
    return e.pc == prog.labels["there"], e


for line, setup, kw, want in [
        ("jmp x<y", "set x, 3\nset y, 5", {}, True), ("jmp x<y", "set x, 5\nset y, 5", {}, False),
        ("jmp x<y", "set x, 65535\nset y, 1", {}, False),
        ("jmp x==y", "set x, 700\nset y, 700", {}, True), ("jmp x==y", "set x, 700\nset y, 701", {}, False),
        ("jmp !pin", "nop\nnop", {"pins": 0}, True), ("jmp !pin", "nop\nnop", {"pins": 4}, False),  # 2 clocks: synchroniser
        ("jmp flag 3", "", {"flags": 8}, True), ("jmp flag 3", "", {"flags": 0xF7}, False),
        ("jmp !flag 3", "", {"flags": 0}, True), ("jmp !flag 3", "", {"flags": 8}, False),
        ("jmp tx", "", {"tx": True}, True), ("jmp tx", "", {}, False)]:
    got, _ = jumps(line, setup, **kw)
    check(f"{line:11s} {setup.replace(chr(10), '; ') or kw}", got, want)
prog = assemble("jmp flag 6, t, clear\nnop\nt: nop")
e = Engine(prog, Config.for_program(prog))
e.clock(flags=0x40)
check("jmp flag 6 ... clear: taken, asks to clear flag 6", (e.pc, e.flag_clr), (2, 0x40))
e = Engine(prog, Config.for_program(prog))
e.clock(flags=0)
check("... not taken: no clear", (e.pc, e.flag_clr), (1, 0))

print("64-word programs")
e = eng_for(prog64({32: "jmp 63"}), start=31)
e.clock(); check("word 31 runs on into 32", e.pc, 32)
e.clock(); check("jmp 63", e.pc, 63)
e.clock(); check("word 63 runs on into 0", e.pc, 0)
e = Engine(assemble(prog64({})), Config(start=45, wrap_bottom=20, wrap_top=50))
for _ in range(6):
    e.clock()
check("wrap from 50 back to 20", e.pc, 20)
e = Engine(assemble(prog64({0: "pull block", 1: "out pc, 8"})), Config())
e.tx_put(69)
for _ in range(3):
    e.clock()
check("out pc, 8 with 69: 69 mod 64", e.pc, 5)
e = Engine(assemble(prog64({0: "wait 1, pin 0, timeout"})), Config(fault_addr=60))
e.clock(); check("WAIT timeout jumps to fault_addr 60 (high half)", e.pc, 60)
e = Engine(assemble(prog64({0: "set x, 50", 1: "mov pc, x"})), Config())
e.clock(); e.clock(); check("mov pc, x", e.pc, 50)
try:
    assemble("\n".join(["nop"] * 65))
    check("65 instructions refused", "accepted", "refused")
except AsmError:
    check("65 instructions refused", "refused", "refused")

print("Flags")


def cluster(*texts):
    engs = []
    for t in texts:
        p = assemble(t)
        engs.append(Engine(p, Config.for_program(p)))
    return Cluster(engs)


c = cluster("flag set 3\nnop", "wait 1, flag 3\nnop")
c.clock(); check("set in clock 1: the waiter still stalled", (c.flags, c.eng[1].pc), (8, 0))
c.clock(); check("seen in clock 2", c.eng[1].pc, 1)
c = cluster("flag set 2\nnop", "flag clear 2\nnop")
c.clock(); check("set and clear in one clock: the set wins", c.flags, 4)
c = cluster("wait 1, flag 1, clear\nnop", "wait 1, flag 1, clear\nnop")
c.clock(flag_set=2); check("host sets flag 1; both waiters still stalled", (c.flags, c.eng[0].pc, c.eng[1].pc), (2, 0, 0))
c.clock(); check("both complete in the same clock and both clear it", (c.flags, c.eng[0].pc, c.eng[1].pc), (0, 1, 1))
c = cluster("flag set 5, wait\nnop", "wait 1, flag 5, clear\nnop")
c.clock(); check("FLAG set-and-wait: set, stalled", (c.flags, c.eng[0].pc), (32, 0))
c.clock(); check("the partner sees it and clears it; the setter still waits", (c.flags, c.eng[0].pc, c.eng[1].pc), (0, 0, 1))
c.clock(); check("the setter sees it clear and goes on", c.eng[0].pc, 1)
c = cluster("wait 1, flag 0\nset pins, 1", "wait 1, flag 0\nset pins, 1", "wait 1, flag 0\nset pins, 1")
for e in c.eng:
    e.out_dir = 1
for _ in range(5):
    c.clock()
c.clock(flag_set=1)
c.clock()
c.clock()
check("group start: three engines set their pin in the same clock", [e.out_val & 1 for e in c.eng], [1, 1, 1])
c = cluster("flag set 7\nmov x, flags\nnop")
c.clock(); c.clock(); check("mov x, flags", c.eng[0].x, 0x80)

print("FIFO patch")
SRC = "loop: mov isr, x\npush block\nadd x, 1\njmp loop"
DST = "pull block\nmov isr, osr\npush block\njmp 0"
c = cluster("jmp 0", SRC, DST)
c.txsrc[2] = 1
got = []
for t in range(300):
    kw = [{}, {}, {"pop": True}]
    if t == 50:
        kw[2]["push"] = 0xAAAA                 # the host writes to a patched engine: dropped
    if t == 80:
        kw[1]["pop"] = True                    # the host reads a source: takes nothing
    w = c.eng[2].rxf[0] if c.eng[2].rxf else None
    c.clock(kw)
    if w is not None and len(got) < 1000:
        got.append(w)
check("engine 1's words reach engine 2's host in order, none lost", got[:40], list(range(40)))
check("... and on (words seen)", len(got) > 40 and got == list(range(len(got))), True)
check("host write to the patched engine: ERR bit 1", c.eng[2].err & 2, 2)
check("host read of the source: ERR bit 2", c.eng[1].err & 4, 4)
c = cluster("jmp 0", SRC, "jmp 0", "jmp 0")
c.txsrc[2] = c.txsrc[3] = 1
for _ in range(100):
    c.clock()
check("two engines on one source: the lower takes words until full", list(c.eng[2].txf), [0, 1, 2, 3])
check("... the next gets the rest", list(c.eng[3].txf), [4, 5, 6, 7])
check("... then the source's RX FIFO fills and its PUSH stalls", (len(c.eng[1].rxf), c.eng[1].stalled, c.eng[1].x), (4, True, 12))
c = Cluster([Engine(assemble("jmp 0"), Config()), Engine(assemble("jmp 0"), Config())])
c.eng[1].rxf.extend([1, 2])
check("IRQ from an RX FIFO (reset mask)", c.irq, True)
c.txsrc[0] = 1
check("... not from a patch source", c.irq, False)
c.irqen = 0x0001
c.flags = 1
check("IRQ from flag 0 when enabled", c.irq, True)
c.flags = 2
check("... not from flag 1", c.irq, False)

print("Capture mode (engine 0)")
CAP = "nop [3]\nloop: mov isr, x\npush block\nadd x, 1\njmp loop"
e = Engine(assemble(CAP), Config(ser=True, ser_depth=64))
e.clock(mode_wr=MODE_CAP)
check("keyed write: capture mode", e.mode, MODE_CAP)
for _ in range(400):
    e.clock()
check("the buffer fills: 64 words, frame ready, PUSH stalls", (len(e.txf), e.rx_ready, e.stalled, e.rxwords), (64, True, True, 64))
got = []
for t in range(4000):
    e.clock(bpop=(t % 3 == 0))
    if e.bpopped is not None:
        got.append(e.bpopped)
check("the host reads them in order while capture carries on", got[:200], list(range(200)))
e.clock(push=0x1234)
check("host write in capture mode dropped: ERR bit 1", e.err & 2, 2)
e = Engine(assemble("nop [3]\nloop: mov isr, x\npush noblock\nadd x, 1\njmp loop"), Config(ser=True, ser_depth=64))
e.clock(mode_wr=MODE_CAP)
for _ in range(400):
    e.clock()
check("push noblock when full: dropped, overrun, ERR bit 0", (len(e.txf), e.rx_over, e.err & 1), (64, True, 1))
check("the first 64 words kept", list(e.txf), list(range(64)))
while not (e.pc == 2 and e.delay == 0):
    e.clock()
e.clock(err_clr=1)
check("ERR bit 0: a drop beats the host's clear in the same clock", e.err & 1, 1)
e.clock(err_clr=1)
check("... cleared in the next clock", e.err & 1, 0)
e = Engine(assemble("nop [3]\nmov ser, x\nnop"), Config(ser=True, ser_depth=64, ser_en=True))
e.clock(mode_wr=MODE_CAP)
for _ in range(6):
    e.clock()
check("MOV ser refused in capture mode", (e.ser_busy, e.rx_refused), (False, True))

print("ERR bits")
e = eng_for("push noblock\npush noblock\npush noblock\npush noblock\npush noblock\nend: jmp end")
for _ in range(8):
    e.clock()
check("a fifth push noblock with the RX FIFO full: ERR bit 0", e.err, 1)
e.clock(err_clr=1)
check("the host clears it", e.err, 0)
e = eng_for("jmp 0")
e.clock(pop=True)
check("host read of an empty RX FIFO: ERR bit 2", e.err, 4)

print(f"\n{checks} checks: " + ("PASS" if fails == 0 else f"FAIL ({fails} wrong)"))
sys.exit(1 if fails else 0)
