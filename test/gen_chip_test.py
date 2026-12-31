"""Writes test/build/chip_init.hex for tb_chip.v: the programs (32-bit v1.0 words, 32 slots each; the v1.0 tests'
programs 64 slots) and both engines' setting registers, packed exactly as the v1.0 register map says (docs/host_port.md;
so this also checks the register packing)."""
import os, sys
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "model"))
from asm import assemble

def regs(clkdiv=0, wb=0, wt=31, out_base=0, out_count=0, set_base=0, set_count=0, side_base=0,
         side_count=0, out_right=0, in_right=0, side_dir=0, in_base=0, jmp_pin=0):
    """0x21-0x25: CLKDIV, WRAP ([7:0] bottom, [15:8] top), OUTCFG, MISC, INCFG (START and FAULT are 0x02, 0x03)."""
    return [clkdiv,
            wb | wt << 8,
            out_base | out_count << 5 | set_base << 10,
            set_count | side_base << 3 | side_count << 8 | out_right << 11 | in_right << 12 | side_dir << 13,
            in_base | jmp_pin << 5]

ua = assemble(open(os.path.join(ROOT, "programs", "uart_tx.asm")).read())
mb = assemble(open(os.path.join(ROOT, "programs", "measure_baud.asm")).read())
words = (ua.words + [0] * 32)[:32] + (mb.words + [0] * 32)[:32]
words += regs(clkdiv=4, wb=ua.wrap_bottom, wt=ua.wrap_top, out_base=0, out_count=1, set_base=0, set_count=1,
              side_base=0, side_count=1, out_right=1)                  # engine A: UART, 40 clocks/bit
words += regs(clkdiv=0, wb=mb.wrap_bottom, wt=mb.wrap_top, in_base=0, in_right=1)    # engine B: measure pin 0
p3 = assemble(open(os.path.join(ROOT, "programs", "push_789.asm")).read())
words += (p3.words + [0] * 32)[:32]                                                   # B's second program
for name in ("drive_low", "drive_high"):                                              # pin-conflict test
    words += (assemble(open(os.path.join(ROOT, "programs", name + ".asm")).read()).words + [0] * 32)[:32]
words += (assemble(open(os.path.join(ROOT, "programs", "measure_pulse.asm")).read()).words + [0] * 32)[:32]   # filter test
for name in ("i2c_master", "i2c_sniff"):                                              # I2C: A master, B watching
    words += (assemble(open(os.path.join(ROOT, "programs", name + ".asm")).read()).words + [0] * 32)[:32]
et = assemble(open(os.path.join(ROOT, "programs", "eth_tx.asm")).read())                                     # serialiser: init[266..297]
words += (et.words + [0] * 32)[:32] + [et.wrap_bottom | et.wrap_top << 8]                                        # its WRAP word: init[298]


def prog64(text):
    return (assemble(text).words + [0] * 64)[:64]


# v1.0 (11 Nov 2026): init[299..362] a program reaching the high half; [363..426] flags; [427..490] the patch source;
# [491..554] the patch destination; [555..618] capture
words += prog64("\n".join(["set x, 1000", "jmp far"] + ["nop"] * 48 + ["far: add x, 234", "mov isr, x", "push block",
                                                                        "end: jmp end"]))
words += prog64("wait 1, flag 0\nflag set 5\nset x, 21\nmov isr, x\npush block\nend: jmp end")
words += prog64("set x, 1\nset y, 6\nloop: mov isr, x\npush block\nadd x, 1\njmp x!=y, loop\nend: jmp end")
words += prog64("pull block\nmov isr, osr\npush block\njmp 0")
words += prog64("wait 1, flag 6, clear\nloop: mov isr, x\npush block\nadd x, 1\njmp loop")
# [619..682] set flag 2 every other clock, [683..746] clear it every other clock (started together), [747..810] idle
words += prog64("loop: flag set 2\njmp loop")
words += prog64("loop: flag clear 2\njmp loop")
words += prog64("end: jmp end")
os.makedirs(os.path.join(ROOT, "test", "build"), exist_ok=True)
open(os.path.join(ROOT, "test", "build", "chip_init.hex"), "w").write("\n".join(f"{w:08x}" for w in words) + "\n")
print(f"programs: A {len(ua.words)} words, B {len(mb.words)} words")
