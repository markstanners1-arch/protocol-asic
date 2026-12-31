# Core design

What goes in, what comes out, and the blocks in between. The exact engine rules are in `docs/isa.md`, the host's
registers in `docs/host_port.md`, the input filter in `docs/input_filter.md`.

## Pins (Tiny Tapeout)

| Pins | Use |
|---|---|
| `ui_in[0]`, `ui_in[1]`, `ui_in[2]` | **host port**, an SPI slave: CS (active low), SCK, MOSI. The host loads programs, sends and receives data and reads status through it |
| `uo_out[0]` | host port MISO |
| `uo_out[1]` | IRQ: high while an enabled flag is set, or an enabled engine's RX FIFO holds data (engine 0: or a received frame is ready, or the capture buffer is full) |
| `ui_in[7:3]` | engine pins 15-19, input only |
| `uo_out[7:2]` | engine pins 8-13, output only |
| `uio[7:0]` | engine pins 0-7, two-way, each with its own output enable (`uio_oe`) |
| `clk`, `rst_n` | chip clock (60 MHz on Tiny Tapeout), reset |

The two-way pins are what make I2C possible. Open drain is "drive low" or "let go" (output enable off, the pull-up takes
the line high), so I2C and anything else that shares a wire lives on `uio`. Engine pin 14 is not connected.

Engine 0's receive pin is any input pin, chosen by RXCFG `[4:0]`. The Tiny Tapeout wrapper holds that pin at the falling
edge of the clock in a latch (`sg13cmos5l_dlhq_1`, open while the clock is high), so the receiver gets two samples per
clock (`docs/isa.md`, "Receiver, full duplex and capture"). The FPGA wrappers use a falling-edge flip-flop instead.

On the Tiny Tapeout demo board the host is the board's RP2350. On the bench it is an ESP32 or a Raspberry Pi Pico 2
(`docs/bench_wiring.md`).

## Builds

The same `src/` builds every version; the wrappers set the parameters of `protocol_chip` (`src/chip.v`). Register 0x2A
(ID) reads `[7:4]` the instruction set version (3 = v1.0) and `[3:0]` the number of engines.

| Build | Engines | Engine 0 serialiser, receiver, buffer | CRC units | Memories | Clock | ID |
|---|---|---|---|---|---|---|
| Tiny Tapeout, IHP CMOS5L, 8x4 tiles (`tt_um_gosforth_protocol_emu`) | 4 (A-D) | serialiser, receiver, 1024-word buffer | no | IHP SRAM macros | 60 MHz | 0x0034 |
| Colorlight i9 (ECP5), `CLK=35 bash fpga/i9/build.sh chip` | 4 (A-D) | serialiser, receiver, 1024-word buffer | no | block RAM | 35 MHz (PLL) | 0x0034 |
| `src/chip.v` defaults (the whole-chip test's default) | 3 | serialiser, receiver, 1024-word buffer | yes | flip-flops | | 0x0033 |

A build without the serialiser (`SER0 = 0`) has `MOV ser` and `TIME 5` doing nothing, `IN` source 7 reading zeros and
the serialiser, CRC and receive registers reading 0. A build without CRC units is described in `docs/isa.md`, "CRC
unit". The whole-chip test also runs the builds `NENG=2`, `TXDEPTH0=64` (the 64-word buffer of the FPGA serialiser
builds) and `SER0=0 CRC=0 TXDEPTH0=4 NENG=2`.

## Block diagram

```
                 host SPI: CS, SCK, MOSI in; MISO, IRQ out
                        |
              +---------v-----------+
              |  host port           |  16-bit commands: program words, settings, FIFO words,
              |  (SPI slave)         |  status; chip-wide FILTER (0x29), ID (0x2A) and SIG (0x3C)
              +---------+-----------+
                        |
     +------------------v-------------------------------------------+
     |  cluster: engine slots 0-3 (A-D), NENG of them populated       |
     |  8 shared flags, FIFO patch, IRQEN, RUN, power-on clear        |
     |                                                                |
     |  +-----------+  +-----------+  +-----------+  +-----------+    |
     |  | ENGINE A  |  | ENGINE B  |  | ENGINE C  |  | ENGINE D  |    |   each engine: its own 64 x 32
     |  | serialiser|  |           |  |           |  |           |    |   program memory, 4-word TX and
     |  | receiver  |  |           |  |           |  |           |    |   RX FIFOs; engine 0 (A): a
     |  +-----+-----+  +-----+-----+  +-----+-----+  +-----+-----+    |   1024-word buffer
     |        +--------------+------+-------+--------------+          |
     |                      pin bank: 32 pin numbers,                 |
     |                      the lowest engine driving a pin wins      |
     +------------------+-------------------------------------------+
                        |
              +---------v-----------+
              |  input conditioning  |  per input: 2 flip-flop synchroniser, then a glitch
              |  (every input pin)   |  filter (one chip-wide setting)
              +---------+-----------+
                        |
            19 engine pins: 0-7 two-way, 8-13 out, 15-19 in
```

## One engine, in 74-series terms

Each engine is a small CPU that runs **one instruction per tick** of its own clock, so every instruction has an exact,
known time: protocol timing is counted.

| Block | What it is | Flip-flops |
|---|---|---|
| Clock divider | 16-bit down-counter; the engine ticks when it reaches zero (CLKDIV + 1 chip clocks a tick) | 16 |
| Program counter | 6-bit counter with load (for jumps) and wrap limits | 6 |
| X, Y | two 16-bit scratch registers that can count down, be loaded with a 16-bit number and have one added (loop counters, timeouts, counts) | 32 |
| OSR (output shift register) | 16 bits: the host's data goes in, bits shift out to pins | 16 + count |
| ISR (input shift register) | 16 bits: bits shift in from pins, the full word goes to the host | 16 + count |
| Delay counter | 8 bits: stretches any instruction by up to 255 extra ticks | 8 |
| Stopwatch | 16-bit up-counter, started, stopped and captured by instructions | 16 |
| Adder / logic unit | 16 bits: ADDX/ADDY and MOV's add, subtract, xor, and, or | |
| FLAG wait | 1 bit: a set-and-wait has set its flag and is waiting for it to clear | 1 |
| ERR | 3 sticky bits for the host, reset only by the chip's reset | 3 |
| Program memory | 64 x 32, one port, reads on the clock (section "Memory") | |
| TX and RX FIFOs | 4 x 16 each, to and from the host (engine 0's TX: 1024 x 16; 64 x 16 on the FPGA serialiser builds) | |
| Instruction decoder | gates and muxes | |

## Instruction set

Every instruction is 32 bits: `[31:28]` opcode, `[27]` side-set enable, `[26:24]` side-set value, `[23:16]` delay,
`[15:0]` operand. **Side-set** sets up to three pins on the same tick as the instruction: that is how a clock line and
a data line move together.

| Op | Instruction | Does |
|---|---|---|
| 0 | `JMP cond, addr` | jump if: always, X zero, X-- not zero, Y zero, Y-- not zero, X != Y, X < Y, X == Y, pin high or low, OSR not empty, a flag set (optionally clearing it) or clear, a word ready for PULL |
| 1 | `WAIT level, source [, timeout]` | stall until a pin, a flag, the serialiser's busy flag or the receiver's frame ready reaches a level; with the timeout, Y counts down each tick and at zero the WAIT jumps to a fault address instead of hanging (a stuck I2C bus) |
| 2 | `IN src, n` | shift n bits into the ISR from pins / X / Y / zeros / ISR / OSR / stopwatch / CRC |
| 3 | `OUT dst, n` | shift n bits out of the OSR to pins / X / Y / pin directions / PC / ISR |
| 4 | `PUSH` / `PULL` | ISR to the RX FIFO (or engine 0's capture buffer) / TX FIFO to the OSR (wait or don't) |
| 5 | `MOV dst, src` | copy between X, Y, ISR, OSR, pins, stopwatch, status, flags (optionally inverted, bit-reversed, added, subtracted, xor, and, or); `MOV ser` starts the serialiser |
| 6 | `SET dst, value` | put a 5-bit number into pins / pin directions / X / Y |
| 7 | `TIME` | stopwatch control: start, stop, capture the elapsed ticks into X, Y or the ISR; reset the CRC register. With `WAIT`, it measures how long a pin took to change |
| 8, 9 | `SETX`, `SETY` | load X or Y with a 16-bit number |
| 10, 11 | `ADDX`, `ADDY` | add a 16-bit number to X or Y |
| 12 | `FLAG` | set or clear one of the eight shared flags, or set it and wait until it is cleared |

Ops 0-6 follow the RP2040's PIO state machines. Ops 7-12, the WAIT timeout, the input filter on every pin, the shared
flags, the FIFO patch, the serialiser, the receiver, capture and the CRC unit are not part of PIO.

## Two example programs

**UART transmit** (`programs/uart_tx.asm`; one bit = 8 ticks, so baud = chip clock / (8 x (CLKDIV + 1))):

```
.side_set 1 opt
    set    pindirs, 1   side 1          ; drive the TX pin, idle high
.wrap_target
    pull   block        side 1 [7]      ; wait for a byte; line high; this is also the stop bit
    set    x, 7         side 0 [7]      ; start bit: low for 8 ticks; 8 data bits to go
bitloop:
    out    pins, 1                      ; next data bit                (1 tick)
    jmp    x--, bitloop        [6]      ; loop                         (7 ticks) -> 8 per bit
.wrap
```

Assembled: `69008001 4907A000 68072007 30000001 00062003`.

**Measure the other end's bit time** (`programs/measure_baud.asm`). The other device sends 'U' (0x55), whose start bit
is the first low pulse:

```
    wait   1, pin 0          ; first see the line idle (high)
    wait   0, pin 0          ; falling edge: start bit begins
    time   start
    wait   1, pin 0          ; rising edge: start bit ends (0x55's bit 0 is a 1)
    time   capture isr       ; ISR = one bit time, in ticks
    push   block
done:
    jmp    done
```

## Hierarchy: engine, cluster, chip

The Verilog is three levels, each a module with its own parameters.

```
protocol_chip  (src/chip.v)        NENG (engines per cluster, 1-8; default 3, 4 on Tiny Tapeout), NCLUSTER = 1 (1-64)
  host_spi                         SPI slave; command = [15] read, [14:12] engine, [11:6] cluster, [5:0] register
  synchronisers + glitch_filter    the 13 real inputs, one chip-wide FILTER setting (register 0x29)
  ID (0x2A), SIG (0x3C)            chip-wide: ID [7:4] instruction set version 3, [3:0] engines; SIG the host's signature
  cluster[0..NCLUSTER-1]  (src/cluster.v)    NENG, NSLOT = 8, NPIN = 32
    power-on clear                 a 7-bit counter: 0 into every program word, 64 clocks from reset
    flags, IRQEN, RUN              8 shared flags (registers 0x3D-0x3F)
    FIFO patch                     per engine: TXSRC picks a source engine's RX FIFO
    eng_slot[0..NENG-1]            one per populated engine; a slot past NENG-1 is absent
      setting registers + read mux the engine's own registers (0x00-0x0B, 0x20-0x28, 0x2B-0x39) and its read-back word
      engine  (src/engine.v)       the cell: program store, x/y, ISR/OSR, FIFOs, stopwatch, WAIT, side-set, ALU
    pin bank                       NPIN pin numbers seen by every engine; mux and "lowest engine wins" arbitration
    irq                            OR of the enabled flags and the enabled engines' RX-FIFO-not-empty (engine 0: frame ready)
  pins                             cluster 0's bank to the package: 0-7 uio, 8-13 uo_out[7:2], 15-19 ui_in[7:3]
```

- `NSLOT` is the number of engine slots the cluster's decode is laid out for; `NENG` is how many are populated. The
  host's 3-bit engine field addresses slots; a slot from `NENG` to 7 ignores writes and reads 0 (except the chip-wide
  and cluster-wide registers, which any engine number reaches).
- Each `eng_slot` holds its engine's setting registers and picks its own read-back word by address; the cluster then
  picks one 16-bit word by engine number. Signals shared between slots: the write and pop strobes, engine number,
  address, write data, the pin bank, the flags and the patch wires, and per slot one read word and the RX-not-empty
  flag.
- The power-on clear uses each slot's own PADDR as its address counter (0 from reset, through the 64 words and back to
  0), the slot's PDATA high-half latch (0 from reset) for the high half of the word, and the host data forced to 0 for
  the low half. RUN, PDATA and PADDR writes are ignored while it runs.
- The cluster number is the command's bits `[11:6]`. Cluster 0 is the chip; a number from `NCLUSTER` to 63 reads 0 for
  every register, chip-wide ones included, and its writes are ignored. Reads decode the number directly; writes and FIFO
  pops use a copy registered one clock later, which is settled long before any strobe (a strobe follows the command word
  by at least 16 SCK edges).
- The package has one pin bank, so with `NCLUSTER` above 1 only cluster 0 reaches the pins; the others are reachable
  through the host port only.

## Serialiser, receiver and CRC unit

Engine 0 has a **bit-cell serialiser** (`src/serialiser.v`), a **Manchester receiver** (`src/receiver.v`) and a 1024-word
buffer (64 on the FPGA serialiser builds); every engine in a build with `CRC = 1` has a **CRC unit** (`src/crc32.v`).
Exact rules: `docs/isa.md`, sections "Serialiser", "Receiver, full duplex and capture" and "CRC unit"; registers:
`docs/host_port.md`.

| Block | What it is | Flip-flops |
|---|---|---|
| Shift register | 16 bits, loaded from the TX FIFO head, shifts right (LSB first) or left (MSB first) by `out_right` | 16 |
| Half-bit divider | 16-bit down-counter, reloads from SERDIV: a half-bit is SERDIV + 1 clocks of the chip clock, not the engine tick | 16 |
| Half-bit flip-flop, bit counter | 1 + 5 bits: which half of which bit (0-15 data, 0-31 CRC, 0-5 end marker) | 6 |
| Word counter | 16-bit down-counter loaded by `MOV ser`: words still to pull | 16 |
| Phase | 2 bits: FILL (wait until the whole frame is in the FIFO), DATA, CRC, END | 2 |
| Skip counter | 3 bits: the first N words of a frame bypass the CRC (Ethernet's preamble) | 3 + 1 |
| Busy, underrun flip-flops | `WAIT ser`, `MOV status` bits 8-9, STATUS bits 14-15 | 2 |
| Encoder mux | NRZ: the bit; Manchester: the inverse in the first half, the bit in the second; END: 1 | |
| Pin mux | while sending, the line replaces the program's level on `out_base`, its inverse on `out_base + 1` (differential) | |
| CRC unit, per engine | 32-bit shift register with an XOR per bit under a gated polynomial (the reflected form), fed by IN or by the serialiser | 32 |
| CRC settings, per engine | CRCPOLY and CRCINIT, 32 bits each | 64 |

Engine 0's TX FIFO is 1024 x 16 (the other engines have 4 words of flip-flops), so a full-size Ethernet frame (1518
bytes, 759 words with the hardware preamble) is in the chip before its first bit goes out, and one arriving is held
whole. The 64-word FPGA builds hold a minimum frame (34 words with the preamble; 30 with the hardware preamble).

Engine 0's buffer is a one-port memory (`src/fifo_mem.v`) behind an arbiter and a head register: a 10-bit write pointer,
a 10-bit read pointer, an 11-bit count and a head-valid flip-flop (6-bit pointers at 64 words). A host push writes the
memory and has the port; on a clock without a push, an empty or departing head is refilled from the memory. PULL and
the serialiser take the head. The head word is captured into a 16-bit register on the clock after each read, so it
does not depend on the memory output holding between reads. In full duplex the same memory is split into a 512-word
transmit ring and a 512-word receive ring (16 + 48 at 64 words), each with its own pointers, count and head register.
In capture mode engine 0's PUSH writes the memory through the same port as a received word does. Exact timing:
`docs/isa.md`, "Engine 0's TX FIFO" and "Receiver, full duplex and capture".

## Memory

Every memory is one port and reads on the clock, like IHP's SRAM block, whichever cells build it:

- `src/prog_mem.v`: each engine's program store, 64 x 32.
- `src/fifo_mem.v`: engine 0's buffer, 1024 x 16 (64 x 16 on the FPGA serialiser builds).

By default both are flip-flops (block RAM on the i9 build). With `+define+USE_SRAM` each program store is two of IHP's
single-port blocks **`RM_IHPSG13_1P_64x16_c2`** side by side (64 words x 16 bits each, 236.80 x 64.36 um = 15,240 um2,
one-cycle read, `A_DLY` tied high): one holds the high half of every instruction, the other the low half. Engine 0's
1024-word buffer is **`RM_IHPSG13_1P_1024x16_c2_bm_bist`** (236.80 x 336.46 um = 79,675 um2, its write mask tied to
all ones and its test port unused). The engine presents the next instruction's address every clock, so the clocked
read is invisible to programs (`docs/isa.md`, "Program memory"). The Tiny Tapeout build defines `USE_SRAM` and carries
nine macros: two per engine for the program and engine 0's buffer. In the layout, engine 0's buffer is in the
bottom-left corner and each engine's two program macros are one on the bottom edge and one on the top.

Both memory choices match the Python model clock for clock (`python model/cosim.py`, with `USE_SRAM=1` for the blocks,
which uses IHP's own behavioural model of them). The macro integration in the Tiny Tapeout repository
(`src/config.json`: the macro blocks, the power stripes run across the macros' supply columns, KLayout DRC with the
CMOS5L deck) follows Ken Pettit's public walkthrough for his entry (github.com/kdp1965/ihp-um-janestreet-prism) and
J.L. Nuijens's configuration (github.com/JLNuijens/ttihp-cpu-1-1-uart).

## Verification

- **Python model** (`model/engine.py` one engine, `model/cluster.py` the flags, FIFO patch, IRQEN and RUN), written
  from `docs/isa.md`, is the reference. `model/asm.py` assembles the programs.
- **Side-by-side random test** (`python model/cosim.py <tests> <clocks per test> <seed>`, test bench `test/tb_cosim.v`):
  the Verilog engine and the model run the same random programs, settings, pin stimulus and host traffic and are
  compared on every clock; `USE_SRAM=1` runs it with the IHP blocks' model. `model/cosim_filter.py`
  (`test/tb_filter.v`) does the same for the glitch filter.
- **Protocol tests against modelled other ends** (`model/test_*.py`): I2C master and slave (with `model/i2c_slave.py`,
  including clock stretching), SPI (`model/spi_slave.py`), CAN (`model/can_node.py`), UART receive, pulse measurement,
  keypad, NEC infrared receive and transmit, DALI, 1-Wire, the serialiser, receive and full duplex, and the blind
  identification of unknown lines from measured pulses; `model/test_isa_v1.py` for each v1.0 instruction and rule.
- **Whole-chip test** (`bash test/run_chip.sh`, test bench `test/tb_chip.v` generated by `test/gen_chip_test.py`): the
  host port driven over SPI, every register, programs running on the pins, a value in every setting register of every
  slot and one past the last read back, the power-on clear, SIG, LISTEN, the stopped-engine rules, ERR, the flags and
  the FIFO patch. Options: `NENG`, `SER0`, `CRC`, `TXDEPTH0` for each build, and `LATE=1` for a host that samples MISO
  late in the bit.
- **Planted bugs**: each new test is checked by planting a bug (`CHIP_SRC_OVERRIDE=file.v=replacement.v` for the
  whole-chip test) and confirming the test fails.
- **Host scripts on the model** (`python model/pico_sim.py pico/<script>.py`): a Pico host script runs unchanged,
  with the real `pico/chip_host.py`, against the model of the whole chip: the SPI bytes decoded as `src/host_spi.v`
  does, the register file of `src/cluster.v` and `src/chip.v`, every engine in `model/cluster.py`, the glitch filter,
  and the bench around it (the Pico's UART and PIO, jumpers, pull-ups and device models in `model/pico_devices.py`).
  `FAULT=<name>` plants one fault; each script must then fail.
- **FPGA boards** against real devices: `docs/bench_wiring.md`.
- **Tiny Tapeout repository**: the cocotb test on RTL and on the gate-level netlist, and the precheck.
