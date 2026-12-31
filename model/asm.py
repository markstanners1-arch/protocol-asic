"""Assembler for the engine instruction set (v1.0: 32-bit instructions, docs/isa.md).

    prog = assemble(text)       ->  Program(words, wrap_bottom, wrap_top, side_count, side_opt, side_dir, labels)

Directives: .side_set N [opt] [pindirs]   .wrap_target   .wrap
Syntax per line:  [label:]  op args  [side N]  [[D]]   ; comment
The v0.4 mnemonics assemble unchanged; v1.0 adds:
    set x, 1000 / set y, -3          16-bit numbers (SETX / SETY when the number is over 31 or negative)
    add x, 5 / sub y, 2              ADDX / ADDY with a number
    add x, y / sub x, y / xor / and / or   MOV ops 3-7 (destination op= source)
    flag set n / flag clear n / flag set n, wait
    wait L, flag n [, clear] [, timeout]   wait L, ser   wait L, rx
    jmp flag n, label [, clear] / jmp !flag n, label / jmp !pin / jmp x<y / jmp x==y / jmp tx
    nop                              mov y, y
"""
import re
from dataclasses import dataclass, field

PWORDS = 64            # instructions an engine holds (8-bit addresses in the encoding)

OP = {"jmp": 0, "wait": 1, "in": 2, "out": 3, "push": 4, "pull": 4, "mov": 5, "set": 6, "time": 7,
      "setx": 8, "sety": 9, "addx": 10, "addy": 11, "flag": 12}
JMP_COND = {"": 0, "!x": 1, "x--": 2, "!y": 3, "y--": 4, "x!=y": 5, "pin": 6, "!osre": 7,
            "flag": 8, "!flag": 9, "!pin": 10, "x<y": 11, "x==y": 12, "tx": 13}
WAIT_SRC = {"pin": 0, "rel": 1, "flag": 2, "ser": 3, "rx": 4}
IN_SRC = {"pins": 0, "x": 1, "y": 2, "null": 3, "isr": 4, "osr": 5, "sw": 6, "crc": 7}
OUT_DST = {"pins": 0, "x": 1, "y": 2, "null": 3, "pindirs": 4, "pc": 5, "isr": 6}
MOV_DST = {"pins": 0, "x": 1, "y": 2, "ser": 3, "pc": 5, "isr": 6, "osr": 7}
MOV_SRC = {"pins": 0, "x": 1, "y": 2, "null": 3, "sw": 4, "status": 5, "isr": 6, "osr": 7, "flags": 8}
MOV_ALU = {"add": 3, "sub": 4, "xor": 5, "and": 6, "or": 7}
SET_DST = {"pins": 0, "x": 1, "y": 2, "pindirs": 4}
TIME_ACT = {"start": 0, "stop": 1, "capture x": 2, "capture y": 3, "capture isr": 4, "crc reset": 5}


class AsmError(Exception):
    pass


@dataclass
class Program:
    words: list
    wrap_bottom: int
    wrap_top: int
    side_count: int
    side_opt: bool = False      # assembler rule only (side may be left out); the engine reads the enable bit
    side_dir: bool = False
    labels: dict = field(default_factory=dict)


def _num(s, labels=None):
    s = s.strip()
    if labels is not None and s in labels:
        return labels[s]
    try:
        return int(s, 0)
    except ValueError:
        raise AsmError(f"not a number or label: {s!r}")


def _u16(v):
    if not -32768 <= v <= 65535:
        raise AsmError(f"{v} does not fit 16 bits")
    return v & 0xFFFF


def assemble(text):
    side_count = 0
    side_opt = False
    side_dir = False
    lines = []          # (lineno, label-free source)
    labels = {}
    wrap_bottom = wrap_top = None
    # pass 1: labels and directives
    for lineno, raw in enumerate(text.splitlines(), 1):
        line = raw.split(";")[0].strip()
        if not line:
            continue
        m = re.match(r"^([A-Za-z_]\w*):\s*(.*)$", line)
        if m:
            labels[m.group(1)] = len(lines)
            line = m.group(2).strip()
            if not line:
                continue
        if line.startswith(".side_set"):
            parts = line.split()
            side_count = _num(parts[1])
            side_opt = "opt" in parts[2:]
            side_dir = "pindirs" in parts[2:]
            if not 0 <= side_count <= 3:
                raise AsmError(f"line {lineno}: side_set must be 0-3")
            continue
        if line == ".wrap_target":
            wrap_bottom = len(lines)
            continue
        if line == ".wrap":
            wrap_top = len(lines) - 1
            continue
        lines.append((lineno, line))
    if len(lines) > PWORDS:
        raise AsmError(f"{len(lines)} instructions: the engine holds {PWORDS}")
    words = [_encode(lineno, line, labels, side_count, side_opt) for lineno, line in lines]
    return Program(words,
                   0 if wrap_bottom is None else wrap_bottom,
                   len(words) - 1 if wrap_top is None else wrap_top,
                   side_count, side_opt, side_dir, labels)


def _encode(lineno, line, labels, side_count, side_opt=False):
    try:
        # pull off [delay] and side N from the end
        delay = 0
        m = re.search(r"\[\s*(\w+)\s*\]\s*$", line)
        if m:
            delay = _num(m.group(1))
            line = line[:m.start()].strip()
        side = None
        m = re.search(r"\bside\s+(\w+)\s*$", line)
        if m:
            side = _num(m.group(1))
            line = line[:m.start()].strip()
        if not 0 <= delay <= 255:
            raise AsmError(f"delay {delay} must be 0-255")
        if side_count == 0 and side is not None:
            raise AsmError("side-set used but .side_set is 0")
        if side is None and side_count and not side_opt:
            raise AsmError("every instruction needs 'side N' (use .side_set N opt to make it optional)")
        en = 1 if side is not None else 0
        side = side or 0
        if not 0 <= side < (1 << side_count):
            raise AsmError(f"side value {side} does not fit {side_count} bits")

        op, _, rest = line.partition(" ")
        op = op.lower()
        args = [a.strip() for a in rest.split(",")] if rest.strip() else []
        opcode, operand = _args(op, args, labels)
        return (opcode << 28) | (en << 27) | (side << 24) | (delay << 16) | operand
    except AsmError as e:
        raise AsmError(f"line {lineno}: {e}") from None


def _count(s):
    n = _num(s)
    if not 1 <= n <= 16:
        raise AsmError(f"bit count {n} must be 1-16")
    return n & 15          # 16 is encoded as 0


def _flag(s):
    n = _num(s)
    if not 0 <= n <= 7:
        raise AsmError(f"flag {n} must be 0-7")
    return n


def _args(op, args, labels):
    """(opcode, 16-bit operand) for one instruction."""
    if op == "nop":
        return OP["mov"], (MOV_DST["y"] << 12) | MOV_SRC["y"]
    if op == "jmp":
        clear = 0
        if args and args[-1].lower() == "clear":
            clear, args = 1, args[:-1]
        cond, target = ("", args[0]) if len(args) == 1 else (args[0].lower(), args[1])
        flag = 0
        m = re.match(r"^(!?flag)\s+(\w+)$", cond)
        if m:
            cond, flag = m.group(1), _flag(m.group(2))
        cond = cond.replace(" ", "")
        if cond not in JMP_COND:
            raise AsmError(f"unknown jump condition {cond!r}")
        if clear and cond != "flag":
            raise AsmError("'clear' goes only with 'jmp flag n'")
        addr = _num(target, labels)
        if not 0 <= addr <= 255:
            raise AsmError(f"jump target {addr} out of range")
        return OP["jmp"], (JMP_COND[cond] << 12) | (clear << 11) | (flag << 8) | addr
    if op == "wait":
        level = _num(args[0])
        opts = [a.lower() for a in args[2:]]
        timeout = 1 if "timeout" in opts else 0
        clear = 1 if "clear" in opts else 0
        if set(opts) - {"timeout", "clear"}:
            raise AsmError(f"unknown wait option in {opts}")
        what = args[1].split()
        kind = what[0].lower()
        if kind not in WAIT_SRC:
            raise AsmError(f"unknown wait source {kind!r}")
        idx = 0
        if kind in ("pin", "rel"):
            idx = _num(what[1]) & 31
        elif kind == "flag":
            idx = _flag(what[1])
        if clear and kind != "flag":
            raise AsmError("'clear' goes only with 'wait L, flag n'")
        return OP["wait"], (level << 15) | (timeout << 14) | (WAIT_SRC[kind] << 11) | (clear << 10) | idx
    if op == "in":
        return OP["in"], (IN_SRC[args[0].lower()] << 13) | _count(args[1])
    if op == "out":
        return OP["out"], (OUT_DST[args[0].lower()] << 13) | _count(args[1])
    if op in ("push", "pull"):
        words = " ".join(args).lower().split()
        is_pull = 1 if op == "pull" else 0
        cond = 1 if ("iffull" in words or "ifempty" in words) else 0
        block = 0 if "noblock" in words else 1
        return OP["push"], (is_pull << 15) | (cond << 14) | (block << 13)
    if op == "mov" or op in MOV_ALU:
        dst = args[0].lower()
        src = args[1].replace(" ", "").lower()
        if op in ("add", "sub") and src not in MOV_SRC:     # a number: ADDX / ADDY
            if dst not in ("x", "y"):
                raise AsmError(f"{op} with a number works on x or y only")
            v = _num(src, labels)
            return OP["add" + dst], _u16(v if op == "add" else -v)
        if dst not in MOV_DST:
            raise AsmError(f"unknown mov destination {dst!r}")
        mop = MOV_ALU.get(op, 0)
        if op == "mov":
            if src.startswith("~") or src.startswith("!"):
                mop, src = 1, src[1:]
            elif src.startswith("::"):
                mop, src = 2, src[2:]
        if src not in MOV_SRC:
            raise AsmError(f"unknown mov source {src!r}")
        return OP["mov"], (MOV_DST[dst] << 12) | (mop << 8) | MOV_SRC[src]
    if op == "set":
        dst = args[0].lower()
        v = _num(args[1], labels)
        if dst in ("x", "y") and not 0 <= v <= 31:
            return OP["set" + dst], _u16(v)
        if not 0 <= v <= 31:
            raise AsmError("set pins / pindirs value must be 0-31")
        return OP["set"], (SET_DST[dst] << 13) | v
    if op == "time":
        act = " ".join(args).lower()
        if act not in TIME_ACT:
            raise AsmError(f"unknown time action {act!r}")
        return OP["time"], TIME_ACT[act] << 13
    if op == "flag":
        what = args[0].split()
        wait = len(args) > 1 and args[1].lower() == "wait"
        if len(what) != 2 or what[0].lower() not in ("set", "clear") or (wait and what[0].lower() != "set"):
            raise AsmError("flag set n / flag clear n / flag set n, wait")
        action = 2 if wait else {"set": 0, "clear": 1}[what[0].lower()]
        return OP["flag"], (action << 14) | _flag(what[1])
    raise AsmError(f"unknown instruction {op!r}")
