# Engine instruction set, v1.0

The exact rules of the chip as built: 32-bit instructions, 64-word programs, 16-bit numbers in one instruction, eight
flags shared by the engines and the host, the FIFO patch between engines, and on engine 0 the serialiser, the
receiver, full duplex and capture. Engine 0's buffer is 1024 words in `src/` (`TXDEPTH0`, the Tiny Tapeout build) and
64 words on the FPGA serialiser builds; the rules are the same for both.

The Python model (`model/engine.py` for one engine, `model/cluster.py` for the flags, the FIFO patch, IRQEN and RUN)
and the Verilog are both built from this page, so if they disagree, this page says which one is wrong.

## State of one engine

| Name | Bits | Notes |
|---|---|---|
| `pc` | 6 | program counter into this engine's own 64-word program memory |
| `x`, `y` | 16 each | scratch / loop counters |
| `osr`, `osr_count` | 16, 0-16 | output shift register; `osr_count` = bits already shifted out (16 = empty) |
| `isr`, `isr_count` | 16, 0-16 | input shift register; `isr_count` = bits shifted in |
| `delay` | 8 | extra ticks still to wait after the current instruction |
| `fwait` | 1 | a `FLAG` set-and-wait has set its flag and is waiting for it to clear |
| `sw`, `sw_run` | 16, 1 | stopwatch count and its run flag |
| `div` | 16 | clock divider count |
| `out_val`, `out_dir` | 32 each | the engine's pin output levels and directions (1 = drive) |
| TX FIFO, RX FIFO | 4 x 16 each | to and from the host; **engine 0's TX FIFO is 1024 x 16 (64 x 16 on the FPGA builds)** |
| `crc` | 32 | the CRC unit's register (builds with `CRC = 1`) |
| serialiser, receiver | | engine 0 only: `ser_busy`, `ser_under`, phase, word count, shift register, bit and half-bit counters, divider, skip counter (section "Serialiser"); the mode and the receiver (section "Receiver, full duplex and capture") |
| ERR | 3 | sticky error bits, read and cleared by the host (`docs/host_port.md`, register 0x0A) |

Reset (the chip's reset, or the engine stopped: a stopped engine is held in reset): everything 0, except
`osr_count = 16` (empty), `pc = start` and `crc = crcinit`. ERR is cleared only by the chip's reset and by the host: it
is kept while the engine is stopped and through a start.

## Configuration (written by the host, fixed while running)

| Name | Bits | Meaning |
|---|---|---|
| `clkdiv` | 16 | the engine ticks once every `clkdiv + 1` system clocks |
| `start` | 8 | first instruction after reset (modulo 64) |
| `wrap_bottom`, `wrap_top` | 8, 8 | after executing the instruction at `wrap_top` (and not jumping), go to `wrap_bottom` (both modulo 64) |
| `out_base`, `out_count` | 5, 0-16 | pins written by `OUT pins` / `MOV pins`: `out_base` upwards |
| `set_base`, `set_count` | 5, 0-5 | pins written by `SET pins` / `SET pindirs` |
| `side_base`, `side_count` | 5, 0-3 | side-set pins |
| `side_dir` | 1 | if 1, side-set writes the side pins' **directions** instead of their levels (open-drain buses: a side value of 1 pulls the pin low, 0 lets it go). Used for I2C's SCL |
| `listen` | 1 | if 1, the engine drives no pin: its `out_dir` reads 0 to the pin bank, whatever its program does. The directions the program sets are kept and drive the pins again when `listen` returns to 0 |
| `in_base` | 5 | `IN pins` and `MOV x, pins` read from here upwards; `WAIT rel` pins count from here |
| `jmp_pin` | 5 | pin tested by `JMP pin` and `JMP !pin` |
| `out_right`, `in_right` | 1, 1 | shift direction: 1 = right (LSB first, UART), 0 = left (MSB first, SPI/I2C) |
| `fault_addr` | 8 | where a timed-out `WAIT` jumps to (modulo 64) |
| `txsrc` | 4 | the FIFO patch: `[3]` on, `[2:0]` the source engine (section "FIFO patch") |
| `crcpoly`, `crcinit` | 32, 32 | the CRC unit's polynomial (reflected form) and start value (host registers CRCPOLY, CRCINIT) |
| SERCFG | 13 | engine 0 only: `[0]` enable, `[1]` Manchester, `[2]` differential, `[3]` end marker, `[4]` CRC append, `[5]` complement on append, `[6]` CRC watches SER, `[8:7]` mode (read back: 00 transmit, 01 receive, 10 full duplex, 11 capture; written only with the key, section "Receiver, full duplex and capture"), `[9]` hardware preamble, `[12:10]` CRC skip words. Engines 1-3 have it fixed at 0 |
| `serdiv` | 16 | engine 0 only: the serialiser's half-bit period in system clocks, minus 1 |

Pin numbers wrap modulo 32 (a 32-pin space; the chip uses 19 of them: 0-13 and 15-19).
Every program address (jump target, `OUT pc`, `MOV pc`, `start`, `wrap_bottom`, `wrap_top`, `fault_addr`) is 8 bits
in the encoding and taken modulo 64.

## Instruction word

```
 31 30 29 28 | 27 | 26 25 24 | 23 ... 16 | 15 ............ 0
   opcode    | en |   side   |   delay   |     operand
```

- **opcode** 4 bits: 0-12 defined, 13-15 reserved (section "Reserved encodings").
- **en, side**: if `en = 1` and `side_count` is not 0, the low `side_count` bits of `side` are written to the side
  pins, from `side_base` upwards (levels, or directions when `side_dir`). If `en = 0` the side pins are left alone. Side
  bits above `side_count` are ignored.
- **delay** 0-255 extra ticks after the instruction completes.
- **operand** 16 bits, laid out per instruction below.

## Timing rules

- The engine does one step per **tick** (one tick every `clkdiv + 1` system clocks).
- If `delay > 0`, the step just counts it down.
- Otherwise it executes the instruction at `pc`. Side-set pins take their value on this step,
  **even if the instruction then stalls**.
  If the instruction and the side-set write the same pin (level, or direction when `side_dir`), the side-set wins.
- A stalled instruction (WAIT not met, PULL on an empty FIFO, PUSH on a full one, FLAG set-and-wait) is tried again
  next tick. Its delay starts only once it completes.
- On completion: `delay` = the delay field; `pc` moves on (jump target, or `wrap_bottom` if `pc == wrap_top`, else
  `pc + 1`, all modulo 64).
- The stopwatch, if running, counts every tick, stalls and delays included.
- Inputs pass through a **2-flip-flop synchroniser**: the engine sees each pin as it was 2 system clocks ago.
  The synchroniser resets to 0, so for the first 2 clocks after reset every pin reads low.
  Programs that look for a falling edge first `wait 1` for the idle level (found by `model/test_measure.py`).

## Program memory

The program memory behaves like IHP's SRAM block whichever cells build it: one port, reads on the clock.
- Every clock, the engine presents the address of the instruction it will need next (the next `pc`);
  the word arrives just after the clock edge, in time for the next step. While held in reset it reads `start`.
  So instruction timing is exactly as described in this page: the clocked read is invisible to programs.
- **Program words are taken only while the engine is stopped (held in reset)**: a PDATA write to a running engine is
  ignored (`docs/host_port.md`). The engine reads its first instruction in the clock after the write.
- Built either from flip-flops (`prog_mem.v`, default; block RAM on the FPGA builds) or from two IHP
  `RM_IHPSG13_1P_64x16_c2` side by side (`+define+USE_SRAM`): the high half of each instruction in one, the low half in
  the other. Both are checked against the model.
- **Power-on clear.** From the chip's reset, every engine's program memory is cleared: 0 is written into all 64 words,
  one a clock, through reset and for 64 clocks after it, all engines at once. The word 0 is `jmp 0`: an engine started
  before it is loaded jumps to word 0 and loops there, driving nothing and changing no flag. For those 64 clocks RUN,
  PDATA and PADDR writes are ignored; after them PADDR reads 0. (A host cannot send a command and a data word sooner:
  at SCK = clk / 8 that takes at least 256 clocks.)

## Host and FIFO timing

Within one system clock, everything is decided from the state at the **start** of that clock:
- The host's push into the TX FIFO is accepted only if the FIFO was not full at the start of the clock and the engine
  is running (a push to a stopped engine is dropped and sets ERR bit 1). On engines 1-3 the word becomes visible to
  the engine from the next clock; on engine 0, see below.
- The host's pop from the RX FIFO is accepted only if it was not empty at the start of the clock;
  the host gets the word that was at the head. A pop that finds it empty sets ERR bit 2.
- The engine's PULL / PUSH and `MOV status` see the FIFO levels at the start of the clock, and so does the serialiser.
- So an engine PULL and a host push in the same clock both happen (count -1 +1), and so do an engine PUSH and a host pop.
- While the serialiser is busy (from `MOV ser` until the frame ends) the TX FIFO is the serialiser's: a program PULL
  finds it empty (a blocking PULL stalls, a non-blocking one loads X), whatever the level. The serialiser's own pull and
  a host push in the same clock both happen.

### Engine 0's TX FIFO (1024 or 64 words)

A one-port memory (1024 x 16 or 64 x 16, reads on the clock: `src/fifo_mem.v`, flip-flops, or with `+define+USE_SRAM`
IHP's `RM_IHPSG13_1P_1024x16_c2_bm_bist` or `RM_IHPSG13_1P_64x16_c2`) behind a **head register**, which holds the
oldest word. PULL and the serialiser take the head only.
Each clock, decided from the state at the start of the clock:
- An accepted host push writes the memory. The memory does one access per clock; a write has priority over a read.
- If there is no accepted host push, the head is empty or is taken this clock, and the memory holds a word not yet in
  the head, that word is read into the head. It is the head from the next clock.
- So a word pushed in clock k into an empty FIFO is ready from clock k + 2 when clock k + 1 has no host push (one clock
  later than on engines 1-3); each further clock with a host push delays it one clock more. After the head is taken
  in a clock with a host push, the next word is ready one clock later than after one taken in a clock without.
- While the head is empty, PULL and the serialiser see the FIFO as empty, whatever the level: a blocking PULL stalls,
  a non-blocking one loads `x`; the serialiser waits in FILL and underruns in DATA (see Serialiser).
- The level (STATUS saturating at 7, SERSTAT at 127, SERLEVEL exact, `MOV status` `[3:0]` at 15, the full check on
  host pushes) counts every word in the FIFO, the head included.
- The host port completes at most one word per 16 SPI clocks, so it never pushes in two consecutive clocks: on the chip
  a read waits at most one clock behind a push.

## The instructions

| Op | Name | Operand |
|---|---|---|
| 0 | JMP | `[15:12] cond, [11] clear, [10:8] flag, [7:0] addr` |
| 1 | WAIT | `[15] level, [14] timeout, [13:11] source, [10] clear, [4:0] index` |
| 2 | IN | `[15:13] src, [3:0] n` (0 means 16) |
| 3 | OUT | `[15:13] dst, [3:0] n` (0 means 16) |
| 4 | PUSH / PULL | `[15] 1 = pull, [14] if-full / if-empty, [13] block` |
| 5 | MOV | `[15:12] dst, [10:8] op, [3:0] src` |
| 6 | SET | `[15:13] dst, [4:0] value` |
| 7 | TIME | `[15:13] action` |
| 8 | SETX | `[15:0] value` |
| 9 | SETY | `[15:0] value` |
| 10 | ADDX | `[15:0] value` |
| 11 | ADDY | `[15:0] value` |
| 12 | FLAG | `[15:14] action, [2:0] flag` |
| 13-15 | reserved | one step, nothing else; side-set and delay apply |

**0 JMP.** Jump to `addr` (modulo 64) if the condition holds:

| cond | Mnemonic | Jumps when |
|---|---|---|
| 0 | (none) | always |
| 1 | `!x` | x == 0 |
| 2 | `x--` | x != 0; then x -= 1 either way |
| 3 | `!y` | y == 0 |
| 4 | `y--` | y != 0; then y -= 1 either way |
| 5 | `x!=y` | x != y |
| 6 | `pin` | `jmp_pin` high |
| 7 | `!osre` | OSR not empty (`osr_count < 16`) |
| 8 | `flag n` | flag `[10:8]` set; with `clear` (`[11]`) the flag is cleared when the jump is taken |
| 9 | `!flag n` | flag `[10:8]` clear |
| 10 | `!pin` | `jmp_pin` low |
| 11 | `x<y` | x < y, unsigned |
| 12 | `x==y` | x == y |
| 13 | `tx` | a PULL would take a word now: the TX FIFO's head is ready, the serialiser is not busy, and engine 0 is not in receive or capture mode |
| 14, 15 | reserved | never |

**1 WAIT.** Stall until the source is at `level`. Sources:

| source | Mnemonic | Reads |
|---|---|---|
| 0 | `pin n` | pin `index` |
| 1 | `rel n` | pin `in_base + index` (modulo 32) |
| 2 | `flag n` | flag `index[2:0]` |
| 3 | `ser` | engine 0: the serialiser's busy flag; engines 1-3: 0 |
| 4 | `rx` | engine 0: the receiver's frame ready (receive and full duplex) or the buffer full (capture); engines 1-3: 0 |
| 5-7 | reserved | 0 |

With `clear` (`[10]`), source 2 and level 1: the flag is cleared in the step the WAIT completes.
If `timeout = 1`: on each tick spent waiting, if `y == 0` jump to `fault_addr` (the WAIT is abandoned, treated as a
completed jump, so its delay applies, and a flag it waits on is not cleared); otherwise `y -= 1`. Load Y with the
timeout in ticks beforehand. `wait 0, ser` on engines 1-3 passes at once and `wait 1, ser` never does.

**2 IN** `[15:13] src, [3:0] n`.
Sources: 0 pins (from `in_base`); 1 x; 2 y; 3 zeros; 4 isr; 5 osr; 6 stopwatch; 7 the CRC register's low 16 bits.
Takes the low `n` bits of the source. Shift right: `isr = (isr >> n) | (data << (16 - n))`.
Shift left: `isr = (isr << n) | data`. Then `isr_count = min(16, isr_count + n)`.
Every IN, whatever its source, also offers one bit to the CRC unit: the first bit it shifted in, which is `data` bit 0
with `in_right` and `data` bit `n - 1` without (section "CRC unit"). `in crc, 16` therefore steps the register once
more, with its own bit 0, after the value has been taken.

**3 OUT** `[15:13] dst, [3:0] n`.
Shift right: `data = osr & mask(n)`, `osr >>= n`. Shift left: `data = osr >> (16 - n)`, `osr <<= n`.
Then `osr_count = min(16, osr_count + n)`.
Destinations: 0 pins (`n` pins from `out_base`); 1 x; 2 y; 3 nothing; 4 pin directions; 5 pc (a jump to the low 8
bits of the data, modulo 64); 6 isr (also `isr_count = n`); 7 nothing.

**4 PUSH / PULL** `[15] 1 = pull, [14] if-full / if-empty, [13] block`.
PUSH: if `[14]` and `isr_count < 16`, do nothing. Else if the RX FIFO is full (engine 0 in capture mode: the buffer is
full): stall if block, else the word is dropped and ERR bit 0 is set (in capture mode RXSTAT overrun as well).
Otherwise push `isr` (in capture mode: write it into the buffer), then `isr = 0`, `isr_count = 0`.
PULL: if `[14]` and `osr_count < 16`, do nothing. Else if the TX FIFO is empty (engine 0: no head word ready, see "Host
and FIFO timing"), the serialiser is busy, or engine 0 is in receive or capture mode: stall if block, else `osr = x`.
Otherwise `osr` = popped word, `osr_count = 0`.

**5 MOV** `[15:12] dst, [10:8] op, [3:0] src`.
Destinations: 0 pins (`out_count` from `out_base`); 1 x; 2 y; 3 ser (the serialiser: start a frame of that many
words, 0 stops it; engines 1-3, and engine 0 with SERCFG enable 0, do nothing); 5 pc (a jump to the low 8 bits,
modulo 64); 6 isr (`isr_count = 0`); 7 osr (`osr_count = 0`); 4 and 8-15 nothing.
Sources: 0 pins (16 from `in_base`); 1 x; 2 y; 3 zero; 4 stopwatch; 5 status; 6 isr; 7 osr; 8 the flags (in `[7:0]`);
9-15 zero.
Ops: 0 copy; 1 invert (bitwise NOT); 2 bit-reverse (16 bits); 3 add (`dst = dst + src`, modulo 65536); 4 subtract
(`dst = dst - src`, modulo 65536); 5 xor; 6 and; 7 or. Ops 3-7 take the destination's value at the start of the step as
the first operand and apply to x, y, isr and osr; with any other destination they copy. The counts (`isr_count`,
`osr_count`) follow the destination's rule above whatever the op.
`status` = `[3:0]` TX FIFO level, saturating at 15; `[6:4]` RX FIFO level; `[8]` serialiser busy; `[9]` serialiser
underrun; other bits 0. Bits 8 and 9 are 0 on engines 1-3.

**6 SET** `[15:13] dst, [4:0] value`.
Destinations: 0 pins (`set_count` from `set_base`); 1 x; 2 y; 4 pin directions (same pins); 3, 5, 6, 7 nothing.
X and Y get the value zero-extended.

**7 TIME** `[15:13] action`.
0 start (`sw = 0`, run); 1 stop; 2 capture into x; 3 capture into y; 4 capture into isr (`isr_count = 16`, ready to
push); 5 reset the CRC register to `crcinit` (`time crc reset`); 6, 7 nothing.
Capture does not stop the stopwatch. The count is in ticks, and saturates at 65535.
On every tick, a running stopwatch adds 1 **before** the instruction executes, so a capture
gives exactly the number of ticks from the `time start` to the capture.

**8-11 SETX, SETY, ADDX, ADDY** `[15:0] value`.
SETX: `x = value`; SETY: `y = value`; ADDX: `x = (x + value) mod 65536`; ADDY: `y = (y + value) mod 65536`. A negative
number is its 16-bit two's complement, so `add x, -1` counts down. No carry or flags: compare with JMP `!x`, `x==y`,
`x<y`.

**12 FLAG** `[15:14] action, [2:0] flag`.
0 set; 1 clear; 2 set, then wait until clear: the step that first executes it sets the flag and stalls (`fwait = 1`),
and it completes on the first later step on which the flag reads 0; 3 nothing.

## Reserved encodings (defined, so random programs are a fair test)

Opcodes 13-15 take one step and do nothing else; side-set and delay apply. JMP conditions 14 and 15 never jump. WAIT
sources 5-7 read 0. `OUT` destinations 3 and 7 discard the data (the OSR still shifts). `MOV` destinations 4 and 8-15
do nothing; `MOV` sources 3 and 9-15 read 0. `SET` destinations 3, 5, 6, 7 do nothing. `TIME` actions 6 and 7 do
nothing. FLAG action 3 does nothing. In `IN/OUT`, operand bits 12:4 are ignored (only bits 3:0 count; 0 means 16).
In `PUSH/PULL`, operand bits 12:0 are ignored. Operand bits not listed for an instruction are ignored.

## Flags

- Eight flags, one flip-flop each, shared by every engine and the host, all 0 after the chip's reset.
- Every clock, decided from the state at the start of the clock: the new flags are `(old & ~clears) | sets`, where
  the sets and clears come from every running engine's FLAG, JMP and WAIT clears, and the host's FLAGS writes. **A set
  beats a clear in the same clock.** The change is seen from the next clock.
- So two engines waiting on the same flag with `clear` both complete in the clock it is first seen set.
- A stopped engine never changes a flag, whatever its START word is; stopping or starting an engine leaves the flags
  as they are.
- The host reads them in FLAGS (0x3D), sets and clears them there, and chooses which of them raise IRQ (IRQEN, 0x3E).
- Group start: RUN (0x3F) starts or stops any set of engines in one clock; or engines start with `wait 1, flag n` and
  the host or another engine sets flag n.

## FIFO patch (engine to engine)

- An engine's TXSRC (0x0B) set to on, source s: its TX FIFO is fed from engine s's RX FIFO instead of from the host.
- Each clock, decided from the state at the start of the clock: if engine s's RX FIFO holds a word and this engine's
  TX FIFO would accept a host push, one word moves (popped from s, pushed here exactly as a host push would be: on
  engine 0 through its buffer's write port).
- While patched: host writes to this engine's TXFIFO are dropped (ERR bit 1 on this engine); host reads of engine s's
  RXFIFO read 0, pop nothing and set ERR bit 2 on engine s; engine s's RX FIFO does not raise IRQ.
- A stopped engine takes no word: while it is stopped and engine s's RX FIFO holds a word, the word waits there and
  this engine's ERR bit 1 is set; the words move once it runs.
- An engine may feed itself (a loop) or a chain (A into B, B into C). If two engines name the same source, the
  lower-numbered one takes the word in that clock.
- The handshake follows from the FIFOs: the sender's blocking PUSH stalls while its RX FIFO is full, the receiver's
  blocking PULL while its TX FIFO is empty.

## CRC unit (every engine, builds with `CRC = 1`)

**Built only where the build asks for it (`CRC = 1`).** The Tiny Tapeout build has no CRC unit: `crc` reads 0,
CRCPOLY, CRCINIT and CRC read 0, `IN` source 7 shifts in zeros and `TIME 5` does nothing. SERCFG `[4]` (CRC append)
then appends 32 zeros (ones if `[5]`), so an Ethernet frame is sent with the FCS computed by the host as the last two
FIFO words and `[4]` off. The encodings are unchanged.

A 32-bit register `crc`, right-shifting (reflected) form. One step with bit `b`:
`crc = (crc >> 1) ^ (crcpoly if (crc & 1) ^ b else 0)`. A polynomial and start value with zero upper halves stay a
16-bit CRC in the low half (Modbus RTU: `crcpoly = 0xA001`, `crcinit = 0xFFFF`; Ethernet: `0xEDB88320`, `0xFFFFFFFF`,
complemented on append). Reset: `crc = crcinit` when the engine starts, on `TIME 5`, and when the serialiser starts
a frame. A reset and a step in the same clock: the reset wins and the bit is lost.

Which bits it takes is SERCFG bit 6 (fixed at 0 on engines 1-3):
- **0, IN mode**: one step per executed IN instruction, with the first bit that IN shifted in (`data` bit 0 with
  `in_right`, bit `n - 1` without). A receiver that wants every bit through the CRC shifts one bit per IN.
- **1, SER mode**: one step per data bit the serialiser sends, in the clock that bit's first half starts, except the bits
  of the first SERCFG `[12:10]` words of each frame (the Ethernet preamble and SFD). The appended CRC bits and the end
  marker are not fed back.

Read by the program as `IN` source 7 (low 16 bits; this IN steps the register once more in IN mode) and by the host as
registers 0x31 (low) and 0x32 (high); the host reads the running value, never complemented.

## Serialiser (engine 0 only)

Runs on the system clock, not the engine tick. A **half-bit** is `serdiv + 1` clocks; a bit is two half-bits.
Phases: FILL, DATA, CRC, END. State visible to programs: `ser_busy` (`WAIT ser`, `status` bit 8) and `ser_under`
(`status` bit 9); to the host: STATUS bits 14 and 15 (`docs/host_port.md`).

- **Start.** `MOV ser, src` with SERCFG enable 1 and `src != 0` (the value after the MOV op): `ser_busy = 1`,
  `ser_under = 0`, word count = `src`, skip count = SERCFG `[12:10]`, `crc = crcinit`, phase FILL. It restarts a frame
  already in progress. `src = 0`: `ser_busy = 0` (abort: the pins are released at once, words left in the FIFO stay).
  With enable 0, or on engines 1-3, `MOV ser` does nothing. In receive or capture mode it is refused (RXSTAT refused).
- **FILL.** The serialiser waits, busy but not driving the pins, until the TX FIFO holds at least the word count or is
  full, and its head word is ready (see "Engine 0's TX FIFO"). Then, in that clock, it pulls the first word and starts
  its first bit. So the host may push the count and the words in one burst at any speed: nothing goes out until the
  whole frame is in. Underrun cannot happen in FILL.
- **DATA.** Bits go out from the shift register, bit 0 first with `out_right`, bit 15 first without; a new bit every
  two half-bits. When the last bit of a word has had its two half-bits: if words remain and the FIFO's head word is
  ready, the next word is pulled in that clock (no gap on the line); if words remain and no head word is ready (the
  FIFO is empty, or its next word was pushed into an empty FIFO in the clock before), **underrun**: `ser_busy = 0`,
  `ser_under = 1`, pins released, the count abandoned; if none remain, on to CRC (SERCFG `[4]`), else END (`[3]`),
  else idle (`ser_busy = 0`).
- **CRC.** 32 bits of the CRC register, read live as each is sent: bit 0 first with `out_right`, bit 31 first without,
  each inverted if SERCFG `[5]`. Then END if `[3]`, else idle.
- **END.** The line held high for 6 half-bits (Ethernet's TP_IDL), then idle.
- **Line coding.** NRZ: both half-bits carry the bit. Manchester (SERCFG `[1]`): the first half-bit carries the inverse
  of the bit, the second the bit (a 1 is a rising edge mid-bit: IEEE 802.3, DALI). END is high in either.
- **Pins.** While shifting (DATA, CRC, END; not FILL) the serialiser's level replaces the program's on `out_base`, and
  its inverse replaces the program's on `out_base + 1` (modulo 32) if SERCFG `[2]`. `out_val` itself is untouched, so
  the program's levels return when the serialiser lets go. Directions are the program's (`set pindirs`).
- **Timing.** Each half-bit is exactly `serdiv + 1` clocks; the first bit's first half is on the pin at the end of the
  clock that pulls the word. A frame of W words with CRC and end marker drives the pins for
  `(32 W + 64 + 6) x (serdiv + 1)` clocks; without CRC, `(32 W + 6) x (serdiv + 1)`. `ser_busy` becomes 1 at the end of
  the clock in which `MOV ser` executes and 0 at the end of the clock in which the last half-bit ends. `WAIT ser`,
  `MOV status` and PULL see `ser_busy` as it was at the start of the clock, like the FIFO levels. 10 Mbit/s
  Manchester is `serdiv` = 2 at 60 MHz, 1 at 40 MHz.
- **Flags.** `ser_under` stays set until the next `MOV ser` with a non-zero count.
- **Hardware preamble** (SERCFG `[9]`). After FILL the serialiser sends 64 bits before the first word's bits:
  1 0 1 0 ... 1 0 1 1 in time order (seven 0x55 and the SFD 0xD5, LSB first), Manchester-coded like data. They are not
  fed to the CRC. The host then sends the frame from the destination address on (4 words fewer).

## Receiver, full duplex and capture (engine 0 only)

Engine 0's buffer has four modes: **transmit** (the reset state: the serialiser and the whole buffer), **receive**
(the receiver and the whole buffer), **full duplex** (both at once: the buffer split into a 512-word transmit ring and
a 512-word receive ring; 16 + 48 on the 64-word builds) and **capture** (engine 0's PUSH fills the whole buffer). The
receiver decodes Manchester from one input pin. Checked against the model (`model/engine.py`, `model/test_receive.py`)
every clock by `model/cosim.py`.

- **Mode.** Engine state, transmit after reset (and whenever the engine is stopped, since a stopped engine is held in
  reset). A SERCFG write changes it only if bits `[15:13]` are `101` (the key); then `[8:7]` is the mode asked for
  (00 transmit, 01 receive, 10 full duplex, 11 capture). The change is taken only when idle: the serialiser not busy
  and no frame coming in. Otherwise it is refused, nothing changes, and RXSTAT's refused flag is set. A change that is
  taken empties the buffer (both rings), resets the receiver and stops the serialiser, even if `MOV ser` executes in
  the same clock. SERCFG `[8:7]` read back the mode in force. Since the mode returns to transmit while the engine is
  stopped, the host starts the engine and then writes the mode.
- **Full duplex.** The transmit ring is memory words 0 to T - 1 (the serialiser, PULL and host writes to 0x26 use it
  as the whole buffer is used in transmit mode, a T-word FIFO), the receive ring the words from T up: T = 512 of 1024
  words (512 + 512), T = 16 of 64 (16 + 48). Each ring has its own pointers, count and head register. A received word
  goes first into a one-word hold register. The one memory port takes turns each clock: a host write, else the held
  word, else the transmit head's refill, else the receive head's refill. A received word that finds the hold occupied
  and the port taken, or the ring full, is dropped and sets overrun. A frame longer than the transmit ring is sent
  while the host keeps the ring topped up (the serialiser starts when the ring is full); at 10 Mbit/s and 40 MHz the
  model keeps a 30-word frame going through the 16-word ring with a word pushed every 140 clocks, and a full-size
  1518-byte frame (759 words) through the 512-word ring with a word pushed and one read every 128 clocks
  (`model/test_buffer1024.py`).
- **Receive and capture interlocks.** In receive and capture mode `MOV ser` does nothing and sets the refused flag;
  host writes to the buffer (0x26) are dropped; `PULL` finds the buffer empty (the words are the host's).
- **Capture.** The receiver is off; engine 0's PUSH writes the buffer instead of its RX FIFO (section "The
  instructions", PUSH), a write that clock, so it delays the head's refill one clock as a host push does. The host
  reads the words in order from RXDATA (0x37) or 0x26, RXWORDS counts them, and frame ready (RXSTAT bit 0, `WAIT rx`,
  IRQ) is set by the word that fills the buffer. Arm (RXCFG `[7]`) empties it. `in pins, 16` then `push` in a loop
  takes a sample of 16 pins every 2 ticks.
- **Arm.** An RXCFG write with bit 7 set, in any mode but transmit, empties the received words (the buffer in receive
  and capture mode, the receive ring in full duplex, where sending carries on), clears the status and listens for one
  frame.
- **Sampling.** Two samples of the receive pin per clock: the level at the falling edge of the clock (a latch outside the
  engine), then the level at the rising edge, in that order, both through flip-flops matched so they stay in time
  order. Both bypass the chip's glitch filter: receive does not depend on FILTER, which stays as set for the other pins.
  With RXCFG `[6]` clear only the rising-edge sample is used. Time is counted in half-clocks.
- **Decoding.** An edge at least RXGAP half-clocks after the last taken edge is taken as a mid-bit edge: rising = 1,
  falling = 0. Edges sooner than that are bit boundaries and are ignored. No taken edge for 2 x RXGAP half-clocks ends
  the frame. The first edge after idle is taken. RXGAP is 3/4 of a bit: 3 x (SERDIV + 1) for the serialiser's own
  rate; for 10 Mbit/s, 6 at 40 MHz (the reset value) and 9 at 60 MHz.
- **Framing.** Hunting: 16 or more alternating bits ended by two 1s (the Ethernet preamble and SFD) lock; the next bit is
  the first of the frame. A lone pulse, or a run that stops, returns to idle. Raw mode (RXCFG `[5]`): no hunt, bits are
  kept from the first taken edge.
- **Words.** Bits shift into a 16-bit register, bit 0 first with `in_right`, bit 15 first without; every 16 bits the word
  is written to the buffer. At the end of the frame a partial word is written with its bits brought down to bit 0, and
  their number is kept in RXSTAT. The words written are counted (RXWORDS, 0x39; RXSTAT `[14:8]` saturates at 127).
  A word that finds the buffer full is dropped and sets overrun. The frame is then
  ready (`WAIT rx`, RXSTAT bit 0, the chip's IRQ) until the next arm or mode change.
- **Measured on the model** (10 Mbit/s, 40 MHz, random clock phase): with both clock edges every frame is right with each
  edge moved by up to +-7 ns; with the rising edge only, any jitter fails.

## Assembly language

```
label:
    opname args        [side N] [D]     ; comment
.side_set N [opt] [pindirs]             ; side-set width, optional, writes directions (side_dir)
.wrap_target / .wrap                    ; mark wrap_bottom / wrap_top
```

The assembler sets each instruction's `en` bit from its `side N`: without `opt` every instruction carries `side`,
with `opt` it may. `set x, n` and `set y, n` with n over 31 assemble as SETX / SETY; `add x, n` / `add y, n` with a
number assemble as ADDX / ADDY, and with a register (`add x, y`) as MOV op 3; `sub`, `xor`, `and`, `or` are MOV ops
4-7 (destination op= source). `nop` is `mov y, y`; `D` is 0-255. MOV source names: `pins`, `x`, `y`, `null`, `sw`,
`status`, `isr`, `osr`, `flags`.

Examples: `jmp x--, loop` / `jmp flag 2, go` / `jmp flag 1, go, clear` / `jmp x<y, less` / `wait 1, pin 3` /
`wait 0, rel 0, timeout` / `wait 0, ser` / `wait 1, rx` / `wait 1, flag 0, clear` / `in pins, 1` / `in crc, 16` /
`out pins, 1` / `pull block` / `push noblock` / `mov isr, ~x` / `mov x, ::osr` (bit-reverse) / `mov ser, osr` /
`set pins, 1` / `set x, 1000` / `add x, -1` / `add x, y` / `xor isr, osr` / `flag set 0` / `flag set 2, wait` /
`time start` / `time capture x` / `time crc reset`.
