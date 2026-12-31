# Host port, v1.0

How a microcontroller (the RP2350 on the Tiny Tapeout demo board, an ESP32, a Raspberry Pi Pico) talks to the chip.
The Tiny Tapeout chip has **four engines** (A-D, numbered 0-3) and instruction set v1.0; register 0x2A (ID) reads
0x0034. The exact engine rules referred to here are in `docs/isa.md`.

## Wires

| Chip pin | Signal | Direction |
|---|---|---|
| `ui_in[0]` | CS (active low) | in |
| `ui_in[1]` | SCK | in |
| `ui_in[2]` | MOSI | in |
| `uo_out[0]` | MISO | out |
| `uo_out[1]` | IRQ: high while an enabled engine's RX FIFO holds a word (engine 0: or a frame is ready, or the capture buffer is full), or an enabled flag is set (IRQEN, 0x3E) | out |

SPI **mode 0** (clock idles low, data sampled on the rising edge, changed on the falling edge), MSB first.
MISO only ever changes just after a **falling** edge, so a host may sample it anywhere between the rising
edge and the next falling edge. (A host that samples late in the bit, as the ESP32's SPI hardware does, still reads
the right bit; the whole-chip test checks both with `LATE=1`.)
The chip samples SCK with its own clock, so **SCK must be at most 1/8 of the chip clock**
(7.5 MHz SPI for a 60 MHz chip). The whole chip is in one clock domain.

## A transaction

```
CS low | 16-bit command | 16-bit word | 16-bit word | ... | CS high
```

Command: `[15] 1 = read, 0 = write`  `[14:12] engine (0 = A, 1 = B, 2 = C, 3 = D)`  `[11:6] cluster (0)`  `[5:0] register`.
So the first byte is `read << 7 | engine << 4` and the second is the register. An engine number past the last one is
harmless: its writes are ignored and its reads return 0, except for the chip-wide registers, which any engine number
reaches.

Bits `[11:6]` are the **cluster number** (`docs/core_design.md`, Hierarchy). This chip has one cluster,
number 0, which holds all its engines and the chip-wide registers. A cluster number that does not exist (1 to 63 here)
reads 0 for every register, chip-wide ones included, and its writes are ignored. Hosts send 0 in these bits.

Each 16-bit word is written to, or read from, the register; then the register number **moves on by one**,
except for the three ports, PDATA (0x01), TXFIFO (0x26) and RXFIFO (0x27), which stay put (so a burst of words goes
through the same port). When reading, the chip sends each word while the host clocks out anything (zeros).

**Loading a program** is one transaction: a write to PADDR (0x00) with the start address (usually 0), then two words
per instruction into PDATA, the high half then the low half (128 words for 64 instructions). PADDR moves on by one
after each low half (modulo 64). Then START, FAULT, and the settings from 0x20 on. `pico/chip_host.py` does it all from
the assembler's record (the words and the settings: wrap, side-set, shift directions, fault label).

## Registers (per engine)

| Reg | Name | R/W | Contents |
|---|---|---|---|
| 0x00 | PADDR | R/W | `[5:0]` program address for PDATA; writing it also restarts the half-word order. Ignored during the power-on clear (64 clocks from reset); 0 once the clear is done |
| 0x01 | PDATA | W | a port: the high half, then the low half, of the instruction at PADDR; then PADDR + 1 (modulo 64). Taken only while the engine is stopped and the power-on clear is done (otherwise ignored). Reads 0 |
| 0x02 | START | R/W | `[7:0]` first instruction after the engine starts (modulo 64) |
| 0x03 | FAULT | R/W | `[7:0]` fault_addr: where a timed-out WAIT jumps (modulo 64) |
| 0x04 | PC | R | `[5:0]` the program counter |
| 0x05 | X | R | the engine's x now |
| 0x06 | Y | R | the engine's y now |
| 0x07 | ISR | R | the engine's isr now |
| 0x08 | OSR | R | the engine's osr now |
| 0x09 | COUNTS | R | `[4:0]` isr_count, `[12:8]` osr_count |
| 0x0A | ERR | R/W | sticky error bits; a write of 1s clears those bits (a new error in the same clock wins). Cleared by the chip's reset and by the host only: kept while the engine is stopped and through a start. `[0]` a non-blocking PUSH was dropped (RX FIFO full, or the capture buffer full); `[1]` a host TXFIFO write was dropped (the FIFO full, receive or capture mode, the engine patched, or the engine stopped), or the FIFO patch holds a word for this engine while it is stopped; `[2]` a host RXFIFO read found the FIFO empty (always so while the engine is stopped), or read a FIFO that is another engine's patch source |
| 0x0B | TXSRC | R/W | the FIFO patch: `[3]` on, `[2:0]` source engine (`docs/isa.md`, "FIFO patch") |
| 0x20 | CTRL | R/W | bit 0: RUN (1 = run, 0 = stopped and held in reset). Ignored during the power-on clear |
| 0x21 | CLKDIV | R/W | 16 bits |
| 0x22 | WRAP | R/W | `[7:0]` wrap_bottom, `[15:8]` wrap_top |
| 0x23 | OUTCFG | R/W | `[4:0]` out_base, `[9:5]` out_count (0-16), `[14:10]` set_base |
| 0x24 | MISC | R/W | `[2:0]` set_count, `[7:3]` side_base, `[9:8]` side_count (0-3), `[10]` LISTEN (1 = the engine drives no pin; the directions its program sets are kept and come back when it is cleared), `[11]` out_right, `[12]` in_right, `[13]` side_dir (side-set writes pin directions) |
| 0x25 | INCFG | R/W | `[4:0]` in_base, `[9:5]` jmp_pin |
| 0x26 | TXFIFO | W (R) | push a word to the engine (dropped if the FIFO is full: ERR bit 1). Engine 0's FIFO holds 1024 words (64 on the FPGA serialiser builds), the others 4. **Engine 0 in receive or capture mode:** reads take the buffer's words in order (0 when none); writes are dropped |
| 0x27 | RXFIFO | R | pop a word from the engine (reads 0 if empty: ERR bit 2) |
| 0x28 | STATUS | R | `[2:0]` TX level **saturating at 7** (the exact level is in 0x38), `[6:4]` RX level, `[8]` running, `[13:9]` pc's low 5 bits (the whole pc is in 0x04), `[14]` serialiser busy, `[15]` serialiser underrun (engines 1-3: 0) |
| 0x2B | SERCFG | R/W | **engine 0 only** (reads 0 and ignores writes on the others): `[0]` serialiser enable, `[1]` Manchester (else NRZ), `[2]` differential (out_base + 1 carries the inverse), `[3]` end marker (line high 6 half-bits after the last bit), `[4]` CRC append (32 bits after the data), `[5]` complement the appended CRC, `[6]` CRC watches the serialiser's bits (else IN bits), `[8:7]` mode (read back: the mode in force, 00 transmit, 01 receive, 10 full duplex, 11 capture; a write changes it only with the key 101 in `[15:13]`, and only when idle; `docs/isa.md`, "Receiver, full duplex and capture"), `[9]` hardware preamble (seven 0x55 and the SFD before each frame), `[12:10]` CRC skip: the first N words of a frame are not fed to the CRC (4 for Ethernet's preamble and SFD) |
| 0x2C | SERDIV | R/W | **engine 0 only**: half-bit period in chip clocks, minus 1 (10 Mbit Manchester: 2 at 60 MHz, 1 at 40 MHz) |
| 0x2D, 0x2E | CRCPOLY lo, hi | R/W | the CRC unit's polynomial, reflected form (Ethernet 0xEDB88320, Modbus 0xA001) |
| 0x2F, 0x30 | CRCINIT lo, hi | R/W | the CRC unit's start value (Ethernet 0xFFFFFFFF, Modbus 0xFFFF) |
| 0x31, 0x32 | CRC lo, hi | R | the CRC register now (the running value, not complemented) |
| 0x33 | SERSTAT | R | `[6:0]` TX FIFO level **saturating at 127** (the exact level is in 0x38), `[8]` serialiser busy, `[9]` serialiser underrun |
| 0x34 | RXCFG | R/W | **engine 0 only**: `[4:0]` receive pin, `[5]` raw (no preamble hunt), `[6]` sample on both clock edges; writing `[7]` = 1 arms the receiver for one frame, or empties the capture buffer (empties the buffer; `[7]` is not kept; ignored in transmit mode) |
| 0x35 | RXGAP | R/W | **engine 0 only**: 3/4 of a bit in half-clocks (reset 6: 10 Mbit/s at 40 MHz; 9 for 10 Mbit/s at 60 MHz); no edge for twice this ends a frame |
| 0x36 | RXSTAT | R | **engine 0 only**: `[0]` frame ready (capture: the buffer full), `[1]` overrun, `[2]` in a frame (locked), `[3]` refused (a mode change or MOV ser was refused), `[7:4]` bits in a partial last word, `[14:8]` words received **saturating at 127** (the exact count is in 0x39), `[15]` the receiver on (receive or full duplex) |
| 0x37 | RXDATA | R | **engine 0 only**: in receive, full duplex or capture, reads take the received words in order (0 when none) |
| 0x38 | SERLEVEL | R | `[10:0]` the TX FIFO level, exact (0-1024; in full duplex the transmit ring's, 0-512) |
| 0x39 | RXWORDS | R | **engine 0 only**: `[10:0]` words received (or captured) this frame, exact (reads 0 on the other engines) |

## Registers (chip-wide)

Any engine number reaches these.

| Reg | Name | R/W | Contents |
|---|---|---|---|
| 0x29 | FILTER | R/W | input glitch filter, `[3:0]` N, `[7:4]` P; a new input level must hold for N+1 ticks of 2^P clocks (`docs/input_filter.md`). 0 = shortest (about 1 clock) |
| 0x2A | ID | R | `[3:0]` number of engines (4 on the Tiny Tapeout chip), `[7:4]` the instruction set version (3 = v1.0): 0x0034 |
| 0x3C | SIG | R/W | `[15:0]` the host's signature: 0 after the chip's reset, otherwise whatever the host last wrote. A host that writes it once everything is set up and reads it back later sees 0 or another value if the chip has been reset or its registers disturbed |
| 0x3D | FLAGS | R/W | read: `[7:0]` the eight flags. Write: `[7:0]` set these, `[15:8]` clear these (a set beats a clear, from the host or an engine, in the same clock) |
| 0x3E | IRQEN | R/W | `[7:0]` flags that raise IRQ while set; `[15:8]` engines whose RX FIFO holding a word (engine 0: or a frame ready, or the capture buffer full) raises IRQ. 0xFF00 after reset |
| 0x3F | RUN | R/W | `[7:0]` every engine's RUN bit in one write (bit n = engine n; bits past the last engine are ignored and read 0): a group start or stop in one clock. Ignored during the power-on clear |

Unlisted registers read 0 and ignore writes. Registers 0x2B-0x30 are settings like 0x21-0x25: they are written while
the engine is stopped and apply when RUN goes to 1. The serialiser (`docs/isa.md`, "Serialiser") is started by the
program, not the host: the host pushes a word count and then that many words into engine 0's TX FIFO, in one burst,
and the program does `pull block` then `mov ser, osr`; the serialiser waits until the FIFO holds the whole count
before the first bit goes out. `programs/eth_tx.asm` is the Ethernet case.

Receive (engine 0): with the engine running, set MISC `in_right` for LSB-first data, RXGAP for the rate, then write
SERCFG with the key and mode 01 (`sercfg | 0xA080`) and read SERCFG back to see receive in force. Write RXCFG with the
pin, bit 6 and the arm bit; when RXSTAT bit 0 (or IRQ) rises, read RXWORDS (0x39) words from 0x26 or 0x37. Arm again
for the next frame. `sercfg | 0xA000` returns to transmit once idle. The receiver bypasses the glitch filter, so
FILTER can stay set for the other pins.

Full duplex (engine 0): `sercfg | 0xA100` (with `[9]` set for the hardware preamble), read SERCFG `[8:7]` back as 10,
arm with RXCFG as above. Send as in transmit mode, but the transmit ring holds 512 words (16 on the 64-word builds):
push while SERLEVEL is under that (a longer frame starts when the ring is full and is topped up as it goes). Read
received words from 0x37.

Capture (engine 0): start the engine with a program that waits on a flag (`programs/capture16.asm`), write
`sercfg | 0xA180` and read SERCFG `[8:7]` back as 11, then set the flag. When RXSTAT bit 0 (or IRQ) rises the buffer
is full: read its 1024 words from 0x37.

Builds without the serialiser (`SER0 = 0`, 4-word TX FIFOs; `docs/core_design.md`, "Builds") read 0 at 0x2B, 0x2C,
0x34-0x37 and 0x39 and have STATUS bits 14-15 at 0 (SERSTAT still gives the TX FIFO level). Builds without CRC units
(`CRC = 0`, the Tiny Tapeout chip among them) read 0 at 0x2D-0x32. The ID register's layout is the same in every
build. All settings reset to 0 (engines stopped, IRQEN 0xFF00, RXGAP 6) when the chip resets.

## Engine pins to chip pins

Each engine sees 32 pin numbers. On this chip:

| Engine pin | Chip pin | Can |
|---|---|---|
| 0-7 | `uio[0..7]` | in and out (open-drain style use for I2C: direction 0 = let go) |
| 8-13 | `uo_out[2..7]` | out only (drives only while an engine sets its direction to 1; reads back as 0) |
| 15-19 | `ui_in[3..7]` | in only |
| others | none | read as 0 |

An engine drives a pin only where its direction bit is 1 and LISTEN is 0. If several engines drive the same pin, the
lowest-numbered one wins (A over B over C over D). Every engine can read every input. A stopped engine drives no pin.
Every input (engine pins 0-7 and 15-19) passes through a 2 flip-flop synchroniser and the glitch filter
before the engines see it, which adds a few clocks of delay (the same on rising and falling edges).
