"""Side-by-side test: the Verilog engine (src/engine.v) against the Python model (model/engine.py), v1.0 (32-bit words).

Generates random programs, random configurations, random pin activity and random host traffic,
runs them through both, and compares the complete engine state after every system clock.
The first disagreement is reported with the program listing and the clocks around it.

    python model/cosim.py [tests] [cycles] [seed]      (defaults 500 300 1)

Environment: USE_SRAM=1 uses IHP's SRAM block model for the memories; CRC=0 builds both engines without the CRC
unit (the ASIC build, 7 Nov 2026) and the model to match; TXDEPTH0=64 gives engine 0 the FPGA builds' 64-word buffer
(default 1024, the Tiny Tapeout chip). Runs of 20,000 clocks or more also send frames longer than 1024 words.
"""
import os
import random
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, HERE)
from engine import Engine, Config, PWORDS  # noqa: E402

SUITE = r"D:\Tools\oss-cad-suite"
BUILD = os.path.join(ROOT, "test", "build")
CRC_UNIT = os.environ.get("CRC", "1") != "0"
TXDEPTH0 = int(os.environ.get("TXDEPTH0", "1024"))
ENV = dict(os.environ, PATH=os.pathsep.join([os.path.join(SUITE, "bin"), os.path.join(SUITE, "lib"), os.environ["PATH"]]))
CFG_FIELDS = ["clkdiv", "start", "wrap_bottom", "wrap_top", "out_base", "out_count", "set_base", "set_count",
              "side_base", "side_count", "listen", "side_dir", "in_base", "jmp_pin", "out_right", "in_right", "fault_addr",
              "kind", "sercfg", "serdiv", "crcpoly", "crcinit",     # kind 0 = the serialiser engine (0), 1 = a plain one
              "rx_pin", "rx_raw", "rx_both", "rxgap"]
BOOLS = ("listen", "side_dir", "out_right", "in_right", "rx_raw", "rx_both")
EVENTS = ["start", "abort", "done", "underrun", "crc_sent", "end_sent", "in_crc", "time_crc", "wait_ser", "pull_busy",
          "refill_blocked", "pull_not_ready", "under_not_ready",
          "rx_change", "rx_refused", "rx_lock", "rx_frame", "rx_over", "rx_bpop", "fdx", "fdx_held", "fdx_both", "tx_full",
          "hi_pc", "long_delay", "side3", "setx", "addx", "alu", "jmp_new", "flag_req", "flag_wait", "wait_flag",
          "cap_push", "cap_full", "cap_drop", "err0", "err1", "err2"]
OPNAMES = ["jmp", "wait", "in", "out", "push/pull", "mov", "set", "time", "setx", "sety", "addx", "addy", "flag",
           "res13", "res14", "res15"]


def disasm(w):
    op, en, side, dly, a = (w >> 28) & 15, (w >> 27) & 1, (w >> 24) & 7, (w >> 16) & 0xFF, w & 0xFFFF
    return f"{w:08x}  {OPNAMES[op]:9s} en={en} side={side} delay={dly:3d} a15:12={a >> 12:2d} a11:8={(a >> 8) & 15:2d} a7:0={a & 0xFF:3d}"


def random_word(rnd):
    """Half fully random (every encoding, reserved ones too), half biased towards useful code."""
    if rnd.random() < 0.5:
        w = rnd.getrandbits(32)
        if rnd.random() < 0.8:                   # long delays mostly short, or a test only counts them down
            w &= ~(0xF8 << 16)
        return w
    op = rnd.choice([0, 0, 1, 1, 2, 2, 3, 3, 4, 4, 5, 5, 5, 6, 6, 7, 7, 8, 9, 10, 11, 12, 12])
    en, side = rnd.getrandbits(1), rnd.getrandbits(3)
    dly = rnd.choice([0, 0, 0, 0, 1, 2, rnd.randrange(8), rnd.randrange(40)])
    a = rnd.getrandbits(16)
    if op == 0:                                  # JMP: an address in the program, every condition, flags
        a = (a & 0xFF00) | rnd.randrange(64)
    if op == 1 and rnd.random() < 0.7:           # WAIT: a near pin, a flag, the serialiser or the receiver
        src = rnd.choice([0, 0, 1, 2, 2, 3, 4])
        a = (a & 0xC400) | (src << 11) | rnd.randrange(8)
    if op == 5 and rnd.random() < 0.3:           # MOV ser, from x / y / null / osr: frames and aborts
        a = (3 << 12) | (rnd.choice([0, 0, 1, 2]) << 8) | rnd.choice([1, 1, 2, 2, 3, 7])
    elif op == 5 and rnd.random() < 0.4:         # the ALU on x, y, isr, osr
        a = (rnd.choice([1, 2, 6, 7]) << 12) | (rnd.randrange(3, 8) << 8) | rnd.randrange(9)
    if op == 6 and rnd.random() < 0.5:           # SET x/y to a small count, so MOV ser frames finish in time
        a = (rnd.choice([1, 2]) << 13) | rnd.choice([0, 1, 1, 2, 2, 3, 4, 5])
    if op in (8, 9) and rnd.random() < 0.5:      # SETX / SETY: often small, sometimes near the ends
        a = rnd.choice([0, 1, 2, 3, 5, 0xFFFF, 0x8000, 0x7FFF])
    if op == 7 and rnd.random() < 0.6:           # TIME: mostly start and capture
        a = (rnd.choice([0, 0, 2, 3, 4, 5]) << 13) | (a & 0x1FFF)
    if op == 12:                                 # FLAG: set, clear, set-and-wait
        a = (rnd.choice([0, 0, 1, 1, 2, 3]) << 14) | (a & 0x3FF8) | rnd.randrange(8)
    return (op << 28) | (en << 27) | (side << 24) | (dly << 16) | a


def random_test(rnd, ncycles):
    prog = [random_word(rnd) for _ in range(PWORDS)]
    for i in range(1, PWORDS - 1):               # around a MOV ser: often "set x, n" before (a short frame) and a
        w = prog[i]                              # "wait 0, ser" after, so frames start and finish inside the test
        if w >> 28 == 5 and (w >> 12) & 15 == 3:
            if w & 15 in (1, 2) and rnd.random() < 0.6:
                prog[i] = w & ~0x0700
                prog[i - 1] = (6 << 28) | ((w & 15) << 13) | rnd.choice([1, 1, 2, 2, 3, 5, 8])
            if rnd.random() < 0.6:
                prog[i + 1] = (1 << 28) | (rnd.choice([0, 0, 0, 0x4000]) | (3 << 11))
    big = rnd.random() < 0.2                     # addresses past 63 (taken modulo 64)
    wb, wt = sorted(rnd.randrange(64) for _ in range(2))
    cfg = dict(clkdiv=rnd.choice([0, 0, 0, 1, 2, 3]), start=rnd.randrange(256 if big else 64), wrap_bottom=wb + (64 if big else 0),
               wrap_top=wt + (128 if big else 0),
               out_base=rnd.randrange(32), out_count=rnd.randrange(17), set_base=rnd.randrange(32),
               set_count=rnd.randrange(6), side_base=rnd.randrange(32), side_count=rnd.randrange(4),
               listen=int(rnd.random() < 0.15), side_dir=rnd.randrange(2), in_base=rnd.randrange(32), jmp_pin=rnd.randrange(32),
               out_right=rnd.randrange(2), in_right=rnd.randrange(2), fault_addr=rnd.randrange(256 if big else 64),
               kind=rnd.choice([0, 0, 0, 1, 1]), serdiv=rnd.choice([0, 0, 0, 1, 2, 3, rnd.randrange(24)]),
               crcpoly=rnd.choice([0xEDB88320, 0xA001, 0x8C, rnd.getrandbits(32), rnd.getrandbits(16)]),
               crcinit=rnd.choice([0, 0xFFFFFFFF, 0xFFFF, rnd.getrandbits(32)]))
    sercfg = rnd.getrandbits(7) | (rnd.choice([0, 0, 1, 2, 4, rnd.randrange(8)]) << 10)
    if rnd.random() < 0.3:
        sercfg |= 1 << 9                                         # hardware preamble
    if rnd.random() < 0.75:
        sercfg |= 1                                              # enabled three times in four
    cfg["sercfg"] = sercfg
    # the receiver (engine 0): a Manchester frame on the receive pin half the time, else whatever the random pins do
    half = rnd.choice([1, 2, 2, 3, 4])                           # half-bit length in half-clocks
    cfg.update(rx_pin=rnd.randrange(32), rx_raw=int(rnd.random() < 0.25), rx_both=int(rnd.random() < 0.75),
               rxgap=rnd.choice([3 * half // 2 if half > 1 else 2, 3 * half // 2 if half > 1 else 2, 0, 1, rnd.randrange(12)]))
    wave = None
    focus = os.environ.get("RX_FOCUS")                           # RX_FOCUS=1: always engine 0 receiving a long frame
    if focus:
        cfg["kind"], half = 0, 1
        cfg.update(rxgap=2, rx_raw=0)
    if cfg["kind"] == 0 and (focus or rnd.random() < 0.5):
        long_run = ncycles >= 20000                              # long runs: frames past the 512-word ring and 1024
        if focus:
            nbits = rnd.choice([12144, 17000]) if long_run else 1100   # 12144 bits: a full 1518-byte frame
        else:
            nbits = rnd.choice([8, 30, 80, 300, 1100] + ([17000, 17000] if long_run else []))
        bits = [1, 0] * rnd.choice([10, 12] if focus else [4, 10, 12]) + [1, 1] + [rnd.getrandbits(1) for _ in range(nbits)]
        halves = [0] * rnd.randrange(20, 60)                    # idle low, the frame, TP_IDL, idle
        for b in bits:
            halves += [1 - b] * half + [b] * half
        halves += [1] * (3 * half) + [0] * 200
        wave = halves
    pins = rnd.getrandbits(32)
    stim = []
    flip = rnd.choice([0.02, 0.1, 0.3])
    push_rate = rnd.choice([0.05, 0.3, 0.3, 0.7])
    push_stop = rnd.choice([ncycles, ncycles, ncycles // 2, 300])   # a host that stops feeding: underruns in long runs
    to_rx = bool(focus) or rnd.random() < 0.6                        # the host asks for receive early on
    to_mode = rnd.choice([2, 2, 16, 16, 32]) if not focus else rnd.choice([2, 16])     # receive, full duplex, capture
    if to_rx and to_mode == 32 and cfg["kind"] == 0 and rnd.random() < 0.7:
        s0 = cfg["start"] % PWORDS                   # capture: a sampling loop at the start, so the buffer fills
        prog[s0] = (2 << 28) | rnd.choice([0, 4, 8, 1])                         # in pins, n
        prog[(s0 + 1) % PWORDS] = (4 << 28) | (rnd.getrandbits(1) << 13)        # push block / noblock
        prog[(s0 + 2) % PWORDS] = s0                                             # jmp to the start
    req_rate = rnd.choice([0.0, 0.005, 0.02])                        # later direction writes and arms, at random
    bpop_rate = rnd.choice([0.0, 0.05, 0.3])                         # 0: a host that never reads (overruns)
    if focus:
        req_rate, bpop_rate = 0.0, rnd.choice([0.0, 0.0, 0.01])
    rxbit = 1 << cfg["rx_pin"]
    flags = rnd.getrandbits(8)
    for t in range(ncycles):
        if t >= push_stop:
            push_rate = 0
        for b in range(32):
            if rnd.random() < flip / 8:
                pins ^= 1 << b
        pins_fall = pins if rnd.random() < 0.7 else pins ^ (rnd.getrandbits(32) & rnd.getrandbits(32))
        if wave is not None:
            i = 2 * t
            fv, rv = (wave[i] if i < len(wave) else 0), (wave[i + 1] if i + 1 < len(wave) else 0)
            pins_fall = (pins_fall & ~rxbit) | (rxbit if fv else 0)
            pins = (pins & ~rxbit) | (rxbit if rv else 0)
        push = (1 << 16) | rnd.getrandbits(16) if rnd.random() < push_rate else 0
        pop = 1 if rnd.random() < 0.3 else 0
        req = 0
        if to_rx and t == 3:
            req = 1 | to_mode                                        # keyed write: receive or full duplex
        elif to_rx and t == 5:
            req = 4                                                  # arm
        elif rnd.random() < req_rate:
            req = rnd.choice([1, 3, 17, 33, 4, 4])                   # a mode write (any of the four) or an arm
        if rnd.random() < bpop_rate:
            req |= 8
        flags = flags if rnd.random() < 0.9 else rnd.getrandbits(8)          # the cluster's flags: steady, then change
        fl = flags | ((rnd.getrandbits(3) if rnd.random() < 0.05 else 0) << 8) | ((rnd.getrandbits(3) if rnd.random() < 0.02 else 0) << 11)
        stim.append((pins, push, pop, pins_fall, req, fl))
    return prog, cfg, stim


def run_model(prog, cfg, stim, events=None):
    c = Config(**{k: (bool(v) if k in BOOLS else v) for k, v in cfg.items() if k not in ("kind", "sercfg")})
    c.ser = (cfg["kind"] == 0)
    c.ser_depth = TXDEPTH0
    c.crc_unit = CRC_UNIT
    c.set_sercfg_word(cfg["sercfg"])
    eng = Engine(prog, c)
    lines = []
    for pins, push, pop, pins_fall, req, fl in stim:
        popped = eng.clock(pins, push=(push & 0xFFFF) if push >> 16 else None, pop=bool(pop), pins_fall=pins_fall,
                           mode_wr=(3 if req & 32 else 2 if req & 16 else (req >> 1) & 1) if req & 1 else None,
                           arm=bool(req & 4), bpop=bool(req & 8), flags=fl & 0xFF, err_clr=(fl >> 8) & 7,
                           err_set=(fl >> 11) & 7)
        lines.append(f"{eng.pc} {eng.x:04x} {eng.y:04x} {eng.osr:04x} {eng.osr_count} {eng.isr:04x} "
                     f"{eng.isr_count} {eng.delay} {eng.sw:04x} {int(eng.sw_run)} {eng.pins_out:08x} "
                     f"{eng.dirs_out:08x} {len(eng.txf)} {len(eng.rxf)} "
                     f"{'-' if popped is None else format(popped, '04x')} "
                     f"{int(eng.ser_busy)} {int(eng.ser_under)} {eng.crc:08x} {eng.rxstat:04x} "
                     f"{'-' if eng.bpopped is None else format(eng.bpopped, '04x')} {len(eng.rxb)} {int(eng.rx_hold is not None)} {eng.rxwords} "
                     f"{eng.flag_set:02x} {eng.flag_clr:02x} {eng.err} {int(eng.would_accept())}")
    if events is not None:
        for k in EVENTS:
            events[k] += 1 if eng.events[k] else 0
    return lines


def run_verilog(tests):
    os.makedirs(BUILD, exist_ok=True)
    words = [len(tests)]
    for prog, cfg, stim in tests:
        words += [len(stim)] + prog + [cfg[k] for k in CFG_FIELDS]
        for s in stim:
            words += list(s)
    with open(os.path.join(BUILD, "cosim_in.hex"), "w") as f:
        f.write("\n".join(f"{w:08x}" for w in words) + "\n")
    vvp = os.path.join(BUILD, "tb_cosim.vvp")
    srcs = [os.environ.get("ENGINE_V", os.path.join(ROOT, "src", "engine.v")),
            os.environ.get("SER_V", os.path.join(ROOT, "src", "serialiser.v")),
            os.environ.get("RX_V", os.path.join(ROOT, "src", "receiver.v")),
            os.environ.get("CRC_V", os.path.join(ROOT, "src", "crc32.v")),
            os.path.join(ROOT, "src", "prog_mem.v"), os.environ.get("FIFO_V", os.path.join(ROOT, "src", "fifo_mem.v")),
            os.path.join(ROOT, "test", "tb_cosim.v")]
    flags = ([] if CRC_UNIT else ["-Ptb_cosim.CRC=0"]) + [f"-Ptb_cosim.TXD={TXDEPTH0}"]
    if os.environ.get("USE_SRAM"):          # the real IHP SRAM block, with IHP's own simulation model
        flags += ["-DUSE_SRAM", "-DFUNCTIONAL"]
        srcs += [os.path.join(ROOT, "pdk", "RM_IHPSG13_1P_64x16_c2.v"),
                 os.path.join(ROOT, "pdk", "RM_IHPSG13_1P_core_behavioral.v"),
                 os.path.join(ROOT, "pdk", "RM_IHPSG13_1P_1024x16_c2_bm_bist.v"),
                 os.path.join(ROOT, "pdk", "RM_IHPSG13_1P_core_behavioral_bm_bist.v")]
    subprocess.run([os.path.join(SUITE, "bin", "iverilog.exe"), "-g2012", *flags, "-o", vvp, *srcs],
                   check=True, env=ENV)
    subprocess.run([os.path.join(SUITE, "bin", "vvp.exe"), "-n", vvp], check=True, cwd=BUILD, env=ENV,
                   stdout=subprocess.DEVNULL)
    out, cur = [], None
    for line in open(os.path.join(BUILD, "cosim_out.txt")):
        line = line.strip()
        if line.startswith("T "):
            cur = []
            out.append(cur)
        elif line:
            cur.append(line)
    return out


HEAD = "pc x    y    osr  oc isr  ic dl sw   r pins_out out_dir  tx rx pop  busy under crc      rxst bpop rb held rxw fs fc er acc"


def main():
    ntests = int(sys.argv[1]) if len(sys.argv) > 1 else 500
    ncycles = int(sys.argv[2]) if len(sys.argv) > 2 else 300
    seed = int(sys.argv[3]) if len(sys.argv) > 3 else 1
    rnd = random.Random(seed)
    tests = [random_test(rnd, ncycles) for _ in range(ntests)]
    t0 = time.time()
    vlines = run_verilog(tests)
    t1 = time.time()
    fails = 0
    events = {k: 0 for k in EVENTS}             # tests in which the model saw each serialiser / CRC event
    for i, (prog, cfg, stim) in enumerate(tests):
        mlines = run_model(prog, cfg, stim, events)
        if i >= len(vlines):
            print(f"test {i}: no Verilog output"); fails += 1; break
        if len(vlines[i]) != len(mlines):
            print(f"test {i}: Verilog gave {len(vlines[i])} clocks, model {len(mlines)}"); fails += 1; continue
        for cyc, (m, v) in enumerate(zip(mlines, vlines[i])):
            if m != v:
                fails += 1
                if fails == 1:
                    print(f"FIRST DISAGREEMENT: test {i}, clock {cyc}")
                    print("config:", cfg)
                    print("         " + HEAD)
                    for k in range(max(0, cyc - 4), cyc + 1):
                        print(f"  model  {mlines[k]}")
                        print(f"  verilog{' ' if mlines[k] == vlines[i][k] else '*'}{vlines[i][k]}")
                    pc_before = int(mlines[cyc - 1].split()[0]) if cyc else cfg["start"] % PWORDS
                    print(f"instruction at pc {pc_before}: {disasm(prog[pc_before])}")
                    print("pins / push / pop / pins_fall / req / fl this clock:", [hex(v) for v in stim[cyc]])
                break
    total = ntests * ncycles
    print("tests reaching: " + ", ".join(f"{k} {v}" for k, v in events.items()))
    print(f"{ntests} random programs x {ncycles} clocks = {total:,} clocks compared "
          f"(Verilog {t1 - t0:.0f} s, model {time.time() - t1:.0f} s): "
          + ("PASS, every clock identical" if fails == 0 else f"FAIL in {fails} tests")
          + ("  [IHP SRAM]" if os.environ.get("USE_SRAM") else "  [flip-flop memory]")
          + ("" if CRC_UNIT else "  [no CRC unit]") + f"  [engine 0 buffer {TXDEPTH0} words]")
    return 1 if fails else 0


if __name__ == "__main__":
    sys.exit(main())
