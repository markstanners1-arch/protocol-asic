"""programs/pulse_min.asm on the engine model (26 Nov 2026): Modbus replies sent as 8N1 at several bit times, with
gaps between the frames; the engine must report the bit time as the shortest pulse of each frame, to the tick.
Also: a frame of 0xFF bytes only (start bits alone are low) and a line that never moves (nothing pushed).
Planted check: a copy of the program with the min test turned round must fail."""
import os, sys
HERE = os.path.dirname(os.path.abspath(__file__)); ROOT = os.path.dirname(HERE)
sys.path.insert(0, HERE)
from asm import assemble
from engine import Engine, Config

SRC = open(os.path.join(ROOT, "programs", "pulse_min.asm")).read()


def wave(frames, bitlen, gap):
    out = [1] * 500
    for f in frames:
        for byte in f:
            out += [b for b in [0] + [(byte >> k) & 1 for k in range(8)] + [1] for _ in range(bitlen)]
        out += [1] * gap
    return out


def run(src, levels):
    prog = assemble(src)
    cfg = Config.for_program(prog)
    cfg.fault_addr = prog.labels["fault"]
    eng = Engine(prog, cfg)
    got = []
    for lv in levels:
        eng.clock(lv)
        while True:
            w = eng.rx_get()
            if w is None:
                break
            got.append(w)
    return got


REPLY = bytes.fromhex("FF01010060 60".replace(" ", ""))
ECHO = bytes.fromhex("FF050000FF0099E4")


def check(src, quiet=False):
    ok = True
    for bitlen in (304, 911, 1823, 3646, 7292, 29167):     # 115200 ... 1200 baud at 35 MHz
        got = run(src, wave([REPLY, ECHO], bitlen, 61000))
        good = len(got) >= 2 and all(abs(g - bitlen) <= 2 for g in got[:2])
        ok &= good
        if not quiet:
            print(f"bit time {bitlen:5d} ticks -> shortest pulses {got}  {'ok' if good else 'WRONG'}")
    got = run(src, wave([b"\xff\xff\xff"], 3646, 61000))
    good = len(got) == 1 and abs(got[0] - 3646) <= 2
    ok &= good
    if not quiet:
        print(f"0xFF bytes only, 3646 ticks -> {got}  {'ok' if good else 'WRONG'}")
    got = run(src, [1] * 200000)
    good = got == []
    ok &= good
    if not quiet:
        print(f"a quiet line -> {got}  {'ok' if good else 'WRONG'}")
    return ok


ok = check(SRC)
planted = SRC.replace("jmp    x<y, high", "jmp    x!=y, high", 1)
caught = not check(planted, quiet=True)
print(f"planted fault (the min test turned round) caught: {'yes' if caught else 'NO'}")
ok &= caught
print("PASS" if ok else "FAIL")
sys.exit(0 if ok else 1)
