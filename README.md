# Protocol emulator ASIC

A programmable protocol emulator chip for Jane Street's protocol emulator ASIC competition
(https://blog.janestreet.com/protocol-emulator-asic-competition/), on IHP's 130 nm SG13CMOS5L process through Tiny
Tapeout (8x4 tiles). Four small engines run serial protocols as firmware (UART, SPI, I2C master and slave, 1-Wire,
CAN, NEC infra-red, DALI, LED data and more), time what they see on their pins, and are loaded and driven by a host
microcontroller over an SPI port. The engines share eight flags, and one engine's output FIFO can feed another's
input FIFO with no host in between. Engine A also has a bit-cell serialiser and receiver for Manchester and NRZ lines
(10 Mbit/s Ethernet frames, sent and received, in full duplex), and its 1024-word buffer can capture 1024 samples of
16 pins.

Mark Stanners and Claude (Anthropic). The Tiny Tapeout project is
[ttihp-protocol-emulator](https://github.com/markstanners1-arch/ttihp-protocol-emulator) (datasheet in its
`docs/info.md`); its `src/` is a copy of this repository's `src/` plus the Tiny Tapeout wrapper and layout settings.

This page describes the chip as submitted: instruction set v1.0, ID 0x0034. Results measured on the earlier chip
(instruction set v0.4, ID 0x0022 to 0x0024) are kept in their own table and labelled as such.

## The chip (v1.0)

| | |
|---|---|
| Engines | 4 (A-D, numbered 0-3), each with its own 64 x 32-bit program memory, 4-word FIFOs each way, registers x, y, osr, isr (16-bit) |
| Instruction set | v1.0, 32-bit instructions, 13 of them ([docs/isa.md](docs/isa.md)): JMP, WAIT, IN, OUT, PUSH/PULL, MOV and SET after the RP2040 PIO, with side-set and wrap; TIME, a 16-bit saturating stopwatch; SETX/SETY and ADDX/ADDY with a 16-bit number in one instruction; FLAG. A delay of 0-255 ticks on any instruction; WAIT with a timeout; MOV with add, subtract, xor, and, or |
| Engine to engine | 8 flags shared by the engines and the host; any engine's RX FIFO can feed any engine's TX FIFO (the FIFO patch); RUN (0x3F) starts or stops any set of engines in one clock |
| Clock | 60 MHz; each engine ticks every clkdiv + 1 clocks (16.7 ns to 1.09 ms) |
| Host port | SPI mode 0, SCK up to clk/8; 16-bit command `[15]` read, `[14:12]` engine, `[5:0]` register; bursts; IRQ output with a mask (IRQEN); a debug window (PC, X, Y, ISR, OSR); sticky error bits (ERR); ID register 0x2A reads 0x0034 ([docs/host_port.md](docs/host_port.md)) |
| Pins | 8 two-way (engine pins 0-7), 6 output-only (8-13), 5 input-only (15-19); the lowest-numbered engine driving a pin wins; LISTEN (MISC bit 10) holds an engine off every pin while it runs |
| Inputs | two-flip-flop synchroniser and a glitch filter on every input: a level must hold N + 1 ticks of 2^P clocks, from tens of ns to milliseconds ([docs/input_filter.md](docs/input_filter.md)) |
| Power-on | every program memory cleared to `jmp 0` from reset (64 clocks); RUN, PDATA and PADDR writes refused meanwhile; SIG (0x3C) is 0 after reset and holds what the host last wrote |
| Memory | IHP SRAM macros: two RM_IHPSG13_1P_64x16_c2 per engine for its program (high and low half of each instruction); engine A's buffer RM_IHPSG13_1P_1024x16_c2_bm_bist; flip-flops or block RAM on the FPGA builds |
| Engine A serialiser | NRZ or Manchester, optional differential pair, end marker, half-bit = SERDIV + 1 clocks (10 Mbit/s at SERDIV 2, 60 MHz); a frame starts only when it is all in the buffer; underrun flagged. The host supplies the Ethernet FCS (the chip is built without the CRC units, `src/crc32.v`) |
| Engine A receiver and buffer | Manchester decoder sampling the pin on both clock edges (a latch in the wrapper holds the falling-edge sample); locks on the preamble and start-of-frame delimiter; raw mode; keyed, idle-only mode change: transmit, receive (the whole buffer), full duplex (512-word transmit ring and 512-word receive ring) or capture (engine A's PUSH fills the 1024 words); received words read from RXDATA 0x37; exact levels in SERLEVEL 0x38 and RXWORDS 0x39; hardware preamble option |
| Process | IHP SG13CMOS5L 130 nm, Tiny Tapeout 8x4 tiles, die 1724.16 x 710.64 um |

## Layout

| Build | Cells | Utilisation | Setup slack | Hold slack (fast corner) | Checks |
|---|---|---|---|---|---|
| v1.0, 8x4 tiles, 60 MHz | 35,562 + 9 SRAM macros | 54.6 % | +0.821 ns slow, +5.52 ns typical, +8.16 ns fast | +0.239 ns | route DRC, KLayout DRC, LVS, antenna 0; gate-level test and precheck pass |

Block placement: engine A's buffer in the bottom-left corner; each engine's two program macros, one on the bottom edge
and one on the top. The figures are from the Tiny Tapeout flow on GitHub (LibreLane 3.1.0),
[run 52905945750](https://github.com/markstanners1-arch/ttihp-protocol-emulator/actions/runs/52905945750).

## Programs

Engine programs in `programs/` (our assembly language, `model/asm.py`, which assembles all 34 files in `programs/`).
Words are instructions from the v1.0 assembler. "Proven" names the chip version and where: "model" is the Python
model; "bench" is an FPGA build of the chip against real devices, with the board named.

| Program | Words | What it does | Proven |
|---|---|---|---|
| `uart_tx` | 5 | UART 8N1 transmit | v1.0 bench (Colorlight i9); v0.4 bench |
| `uart_rx` | 13 | UART 8N1 receive, stop bit reported | v1.0 bench (Colorlight i9, 9600 baud); v0.4 bench |
| `uart_tx_de` | 10 | UART transmit with a driver-enable pin, for RS-485 | v1.0 bench (Colorlight i9) |
| `pulse_min` | 18 | the shortest pulse of each burst, for finding a baud rate | v1.0 bench (Colorlight i9) |
| `measure_baud` | 7 | times a start bit | v1.0 bench (Colorlight i9); v0.4 bench |
| `measure_pulse`, `measure_high` | 6, 6 | time low or high pulses | `measure_pulse` v1.0 bench (Colorlight i9); both v0.4 bench |
| `i2c_master` | 19 | I2C master, open drain, clock stretching, one host word per START, byte or STOP | v1.0 bench (Colorlight i9); v0.4 bench |
| `i2c_sniff` | 29 | passive I2C monitor | v1.0 bench (Colorlight i9); v0.4 bench |
| `i2c_slave_watch`, `i2c_slave_data` | 15, 59 | I2C slave on two engines: one signals START and STOP with flags, the other takes the address and the bytes | v1.0 model (100 and 400 kHz) |
| `spi_master` | 14 | SPI mode 0 | v1.0 bench (Colorlight i9); v0.4 bench |
| `onewire` | 20 | Dallas 1-Wire master: reset and presence, byte send and receive in timed slots | v1.0 model; v0.4 bench |
| `can_tx`, `can_rx` | 41, 63 | CAN 2.0A node on two engines, standard identifiers, 0-8 data bytes | v1.0 model (500 and 125 kbit/s) |
| `lcd1602` | 28 | HD44780 character display (LCD 1602), 4-bit, write only | v1.0 model |
| `keypad` | 16 | 4x4 keypad scanner with debounce | v1.0 model; v0.4 bench |
| `ir_nec`, `ir_tx` | 29, 27 | NEC infra-red decode; transmit with a 38 kHz carrier made in software | v1.0 model; v0.4 bench |
| `eth_tx`, `ser_tx` | 16, 5 | Ethernet frames with link pulses; one serialiser frame per count | `eth_tx` v1.0 bench (Colorlight i9); both v0.4 bench |
| `capture16` | 3 | a sample of 16 pins every 2 ticks into engine A's buffer (capture mode) | v1.0 bench (Colorlight i9) |
| `flag_handshake`, `flag_waiter` | 11, 5 | flag handshakes with the host | v1.0 bench (Colorlight i9) |
| `fifo_echo`, `count_out`, `push_noblock` | 3, 4, 5 | test programs: FIFO echo, a counter on pins, pushes without blocking | v1.0 bench (Colorlight i9) |
| `read_pins`, `push_789` | 3, 10 | raw pin levels; pin isolation test | v1.0 bench (Colorlight i9); v0.4 bench |
| `dali_tx`, `dali_rx` | 13, 26 | DALI control device, forward and backward frames | v1.0 model |
| `usb_host` | 29 | low-speed USB host side; needs a USB mode in the serialiser that this chip does not have | model with that mode added; does not run on this chip |
| `drive_high`, `drive_low` | 3, 3 | hold pins high or low (bench checks) | bench aids |

Host scripts: `pico/` (MicroPython on a Raspberry Pi Pico 2, library `pico/chip_host.py`, which loads a program and
its settings from the assembler's record, including `identify.py`, which listens to an unknown 3.3 V board, measures
each wire's levels and pulses, classifies it (UART and its baud, I2C, SPI, LED data and others) and pairs wires into
buses) and `esp32/` (Arduino sketch `chip_test`).

## Verification (v1.0)

- **Python model** (`model/engine.py` one engine, serialiser and receiver; `model/cluster.py` the flags, FIFO patch,
  IRQEN and RUN), written from `docs/isa.md`, is the reference. Model tests run each program against model partner
  devices (`model/i2c_slave.py`, `model/spi_slave.py`, `model/can_node.py`, simulated UART, keypad, infra-red, DALI and
  identification targets, a DS18B20 (`model/ds18b20.py`), an HD44780 display (`model/hd44780.py`), and the
  serialiser's output decoded back): `model/test_*.py`. `model/test_isa_v1.py` checks each v1.0 instruction and rule.
  `model/test_buffer1024.py` sends and receives a full-size 1518-byte Ethernet frame with a host as slow as the SPI port
  (a word every 128 clocks), in transmit, receive and full duplex.
- **Side-by-side random test**: `python model/cosim.py 1000 400 <seed>` runs 1000 random programs, settings, pin
  activity and host traffic for 400 clocks on the Verilog and on the model and compares the whole engine state on
  every clock. PASS with flip-flop memories and with IHP's SRAM model (`USE_SRAM=1`); also `TXDEPTH0=64` and `CRC=0`;
  LISTEN set at random in 15 % of tests.
- **Whole-chip test**: `bash test/run_chip.sh` drives the whole chip only through the SPI host port, with a host
  sampling MISO early and one sampling late (`LATE=1`). PASS in six builds (default, `LATE=1`, the Tiny Tapeout build
  `NENG=4 CRC=0`, `NENG=2`, `TXDEPTH0=64`, and `SER0=0 CRC=0 TXDEPTH0=4 NENG=2`). Among its checks: the power-on clear
  (every program word 0 after 64 clocks, an unloaded engine looping at word 0), SIG, LISTEN, a stopped engine changing
  no flag and taking no word, ERR kept until the host clears it, flags set and cleared in the same clock, the FIFO patch,
  program writes while running ignored, the pin priority chain, IRQ, and an Ethernet frame through the serialiser
  decoded from the differential pair.
- **Host scripts on the model**: `python model/pico_sim.py pico/<script>.py` runs a Pico host script unchanged, with
  the real `pico/chip_host.py`, against the model of the whole chip (the SPI bytes decoded as `src/host_spi.v` does,
  every engine in `model/cluster.py`) and the bench around it (`model/pico_devices.py`). `FAULT=<name>` plants one
  fault. The five scripts run on the Colorlight i9 below pass on the model, and each fails with its planted faults
  (`v1_bench.py` 12 of 12).
- **Formal proofs** ([formal/](formal/README.md)): 82 SymbiYosys tasks pass on the unedited `src/`, among them engine
  isolation, the host port, the pin bank, every FIFO, the serialiser and the receiver. 92 planted bugs, all caught.
- **Planted bugs**: every new test is checked by planting a bug it should catch. Whole-chip test: 12 of 12 caught.
- **Tiny Tapeout flow**: the cocotb test (31 checks) passes on the RTL and on the gate-level netlist; its checks of
  SIG, LISTEN and the power-on clear each fail on a planted bug. The gds, gate-level test and precheck jobs pass.

## Bench results, v1.0

The v1.0 chip (four engines, 1024-word buffer, no CRC units, ID 0x0034; commit d03afbe) on a Colorlight i9 (ECP5
LFE5U-45F), driven by a Raspberry Pi Pico 2 through the SPI host port. The FPGA build closes at 37.84 MHz, so the chip
clock on this board is 35 MHz (on the ASIC it is 60 MHz). Each result is a scripted sequence read back line by line.
Wiring in [docs/bench_wiring.md](docs/bench_wiring.md).

| Board | Chip | Script | Tested | Result |
|---|---|---|---|---|
| Colorlight i9 | v1.0, 35 MHz | `pico/v1_bench.py` | ID 0x0034; SIG written and read back, 0 after a reset from the Pico on `rst_n`; the power-on clear on all four program memories (each started at all 64 addresses after the clear: PC 0, 64 of 64), an unloaded engine driving nothing and leaving the flags alone; LISTEN on and off with the program's pin direction kept; a host TX write to a stopped engine dropped with ERR bit 1, ERR kept while stopped and through a start; a FIFO patch into a stopped engine holding its words in the source until it starts; a stopped engine whose first word is `flag set 3` or `flag clear 3` changing no flag | PASS |
| Colorlight i9 | v1.0, 35 MHz | `pico/v1_features.py` | the debug window; a FLAGS write that sets and clears one flag at once (the set wins); `wait 1, flag 0, clear`; the `flag set, wait` handshake; `jmp flag`; IRQEN on flags and on RX FIFOs; three engines started in one RUN write; the FIFO patch with ERR bits 0, 1 and 2; capture of 1024 samples of 16 pins, every value read back in order | PASS |
| Colorlight i9 | v1.0, 35 MHz | `pico/regression.py` | ID; UART at 115200, 57600 and 19200 with engine B timing engine A's bit; IRQ; pins; glitch filter off and on; isolation of all four engines | PASS |
| Colorlight i9 | v1.0, 35 MHz | `pico/net_loop.py` | ARP and ping over a loopback wire (engine pin 1 to engine pin 19), serialiser and receiver at SERDIV 1 (8.75 Mbit/s): ARP answered, 32-byte ping echoed, both checksums and the FCS right, an ARP for another address unanswered | PASS |
| Colorlight i9 | v1.0, 35 MHz | `pico/fdx_loop.py` | full duplex over the loopback wire at SERDIV 1: 602 words through the 512 + 512-word rings; keyed mode rules | PASS |
| Colorlight i9 | v1.0, 35 MHz | `pico/at24c.py` | AT24C256 EEPROM on engine pins 2 and 3 through `i2c_master`: probe at 0x50, page write, sequential and random read, top of memory, the contents put back | PASS |
| Colorlight i9 | v1.0, 35 MHz | `pico/i2c_sniff.py` | engine B sniffing engine A's I2C transactions to the AT24C256 at 100 and 400 kHz: B's bytes equal A's on every transaction | PASS |
| Colorlight i9 | v1.0, 35 MHz | `pico/hc595.py` | SPI (`spi_master`) to a 74HC595 with its output looped back to MISO: 16 bytes, each returned one transfer late, the last read back; engine B timing SCK low at 174 clocks (100.6 kHz); 0x55 left on the outputs, seen on the LEDs | PASS |
| Colorlight i9 | v1.0, 35 MHz | `pico/modbus_relay.py` | Modbus RTU master through an RS-485 adapter to a two-relay board: board found at 9600 baud, address 255; each relay switched and read back; two inputs read; a wrong-CRC frame and a frame for another address unanswered; ERR 0 | PASS |
| Colorlight i9 | v1.0, 35 MHz | `pico/modbus_identify.py` | the same board with its settings not given to the identify code: baud rate from the shortest pulse and address from good-CRC frames, by listening (engines A and B of the same chip standing in for the other master) and by probing a quiet line; relay 1 then switched and read back; ERR 0 | PASS |

Proven on the model only so far on v1.0: the programs marked "v1.0 model" above, the SRAM macros (IHP's behavioural
model), and the `pico/w25q.py`, `ds3231.py` and `mcp4725.py` device scripts.

## Bench results, v0.4 (the earlier chip)

Measured on instruction set v0.4 (16-bit instructions, 32-word programs, ID 0x0022 to 0x0024), on FPGA builds of
the v0.4 `src/`, driven by an ESP32 or a Raspberry Pi Pico 2 through the SPI host port; each result is a scripted
sequence read back line by line. None of these has been repeated on v1.0 unless it appears in the table above.

| Board | Chip | Tested | Result |
|---|---|---|---|
| Lattice MachXO3L Starter Kit | v0.4, 2 engines, 12 MHz, ID 0x0022 | UART at 115200 / 57600 / 19200, engine B timing A's bits (104 / 208 / 624 clocks); glitch filter on and off; I2C master to an ESP32 and an Arduino UNO slave (clock stretching, repeated START) with engine B sniffing; AT24C256 EEPROM; I2C address scan; SPI to a 74HC595 (16 of 16 steps); 4x4 keypad; NEC remotes decoded; IR transmit loopback (6 of 6 frames, carrier 38.46 kHz); UART receive (256 values at 115200); baud measure 1200 to 460800 within 0.16 %; I2C sniffer at 100 and 400 kHz | PASS |
| Mojo v3 (Spartan-6 LX9) | v0.4, 3 engines, 50 MHz, ID 0x0023 | Pico regression (UART, timing, IRQ, pins, filter) | PASS |
| Mojo v3 | v0.4 serialiser build, 40 MHz, ID 0x0022 | Ethernet frames at 10 Mbit/s, Manchester, differential: 336,100 frames clean; frames captured with a logic analyser at 500 kbit/s and decoded, the FCS equal to zlib's CRC-32; blind identification of WS2811 LED data at 800 kbit/s; full duplex over a loopback wire: 10 Mbit/s with the hardware preamble, and a full Ethernet frame at 20 kbit/s with the host topping up the 16-word ring, every word received back; 500 frames at 10 Mbit/s looped from the TD+ pin to the receiver with 0 wrong bits (`pico/eth_loop_rate.py`); a USB Ethernet adapter (ASIX AX88179) linked at 10 Mbps from the link pulses and, through 100 ohms per line and 220 pF across the pair, received 1000 of 1000 frames at 10 Mbit/s with good FCS (994 of 1000 in another run; 182 of 1000 with the capacitor out, nothing else changed); keyed mode rules; DS18B20 temperature sensor over 1-Wire (`pico/onewire.py`): presence pulse, ROM code and scratchpad with good CRC-8, MATCH ROM with the right code answered and with one bit changed silent, scratchpad written and read back, 60 readings a second apart all with good CRC-8, the reading rising from 19.2 to 28.8 C when held | PASS |
| Cyclone IV EP4CE6 | v0.4, 3 engines, 50 MHz, ID 0x0023 | ESP32 regression (UART, B timing A at 432 / 872 / 2608 clocks, IRQ, pins, filter) | PASS |
| Cyclone IV EP4CE6 | v0.4 serialiser build, 40 MHz from the PLL, ID 0x0022 | ESP32 regression (344 / 696 / 2080 clocks) | PASS |
| Colorlight i9 (ECP5 LFE5U-45F) | v0.4 as on Tiny Tapeout before v1.0 (4 engines, 1024-word buffer), 40 MHz, ID 0x0024 | header pins first checked one by one on the oscilloscope; Pico regression (UART at 115200 / 57600 / 19200, B timing A at 344 / 696 / 2080 clocks, IRQ, pins, filter, isolation of all four engines); ARP and ping over a loopback wire at 10 Mbit/s (`pico/net_loop.py`): ARP answered, 32-byte ping echoed, both checksums and the FCS right, an ARP for another address unanswered | PASS |
| Nandland Go Board (iCE40 HX1K) | single blocks of v0.4 (UART, host port, bounce meter) | UART (115,804 characters, all correct); SPI host port, 0 errors in 15,372 checks from 0.25 to 4 MHz; switch-bounce meter | PASS |

## FPGA builds

| Board | Chip | Build | Size | Fmax |
|---|---|---|---|---|
| Colorlight i9 (ECP5 LFE5U-45F) | v1.0, 4 engines | `CLK=35 bash fpga/i9/build.sh chip` (35 MHz) | 12,962 LUT4s (29 %), 1,868 flip-flops, 5 block RAMs | 37.84 MHz |
| Colorlight i9 | v0.4, 4 engines | `bash fpga/i9/build.sh chip` on the v0.4 `src/` (40 MHz) | 10,407 LUT4s (23 %), 5 block RAMs | 40.29 MHz |
| MachXO3L-6900C | v0.4, 2 engines | `bash fpga/machxo3/build.sh` | 5,953 LUTs (86 %) | 28.7 MHz |
| Cyclone IV EP4CE6 | v0.4, 3 engines | `bash fpga/cyclone4/build.sh` | 6,098 LEs (97 %) | 51.7 MHz |
| Cyclone IV EP4CE6 | v0.4, serialiser, receiver, full duplex, 2 engines | `build.sh ser` | 5,702 LEs (91 %) | 43.7 MHz |
| Mojo v3 (Spartan-6 LX9) | v0.4, 3 engines | | 4,242 LUTs (74 %) | 54.7 MHz |
| Mojo v3 | v0.4, serialiser, receiver, full duplex, 2 engines, 40 MHz | | 85 % of slices | 42.3 MHz |

Builds are loaded into the FPGA's RAM only (MachXO3L: `openFPGALoader -b machXO3SK file.bit`; Cyclone IV:
`quartus_pgm -m jtag`; Mojo: `python fpga/mojo/load.py <port> <bin>`; i9: `openFPGALoader -c cmsisdap --vid 0x0d28
--pid 0x0204 file.bit` through the breakout's USB-C).

## Repository

- `src/` Verilog design: `chip.v`, `cluster.v`, `engine.v`, `serialiser.v`, `receiver.v`, `crc32.v`, `host_spi.v`,
  `prog_mem.v`, `fifo_mem.v`, `glitch_filter.v`
- `model/` Python reference: assembler, engine and cluster model, partner device models, tests, `cosim.py`,
  `pico_sim.py`
- `formal/` the proofs, their planted bugs and how to run them
- `test/` test benches: `tb_chip.v` (whole chip), `tb_cosim.v`; `test/wave/` a GTKWave view of a serialised frame
- `programs/` engine programs
- `pico/`, `esp32/` host scripts and sketches
- `fpga/` builds for the Colorlight i9, MachXO3L kit, Cyclone IV, Mojo v3 and Go Board
- `docs/` [writeup.md](docs/writeup.md) the write-up, [core_design.md](docs/core_design.md) the blocks, [isa.md](docs/isa.md) the exact engine rules,
  [host_port.md](docs/host_port.md) the register map, [input_filter.md](docs/input_filter.md),
  [bench_wiring.md](docs/bench_wiring.md); `docs/layout/` synthesis reports and layout metrics

## Run the tests

Tools: OSS CAD Suite (Icarus Verilog, Verilator, Yosys, nextpnr, GTKWave). From Git Bash:

    ./run.sh test                        # every unit test bench, PASS/FAIL
    python model/cosim.py 1000 400 11    # Verilog against the model, every clock
    USE_SRAM=1 python model/cosim.py 1000 400 12
    bash test/run_chip.sh                # whole chip through the SPI host port
    LATE=1 bash test/run_chip.sh
    python model/test_isa_v1.py          # the v1.0 instructions and rules on the model
    python model/test_receive.py         # receiver and full duplex on the model
    python model/pico_sim.py pico/v1_bench.py   # a Pico host script against the whole-chip model
    bash formal/run.sh engine            # one block of the formal proofs (formal/README.md)
    bash test/wave/run_ser_frame.sh      # record a frame for GTKWave (test/wave/ser_frame.gtkw)

## Credits

- The engine instruction set follows the Raspberry Pi RP2040's PIO.
- SRAM macro integration in the Tiny Tapeout flow follows Ken Pettit's walkthrough
  ([kdp1965/ihp-um-janestreet-prism](https://github.com/kdp1965/ihp-um-janestreet-prism)), including its timing-repair
  settings; the power-grid plugin (`librelane_plugin_sram_pdn.py`, `odb_stripes.py`) and `pdn_cfg.tcl` are J.L.
  Nuijens's, from [JLNuijens/ttihp-cpu-1-1-uart](https://github.com/JLNuijens/ttihp-cpu-1-1-uart) (Apache-2.0), unchanged.
- IHP's open PDK, the Tiny Tapeout template and LibreLane; OSS CAD Suite, Quartus Prime Lite, Xilinx ISE, sigrok /
  PulseView, MicroPython.

## Licence

Apache License 2.0, for the design and the documentation ([LICENSE](LICENSE)). Files from others keep their own
licence (see Credits).
