# A protocol multimeter on a chip

## 0. In one screen

This is a chip that speaks serial protocols it was not built for. It has four small engines, each running a
64-word program loaded by a host microcontroller over SPI. A program is the protocol: UART, I2C, SPI, 1-Wire, CAN,
infra-red, DALI, LED data. None of them is built into the chip. The engines also carry a stopwatch, so the chip can
time what it sees on a wire, work out what it is, and then talk to it. We call that a protocol multimeter:
identify, measure, talk.

*Mark's words, typed 23 Nov; spelling corrected, nothing else changed:*

Having done, and enjoyed, the Jane Street puzzles, rebuild a neural net and reverse engineer a neural net, I was
intrigued to find there was a 'build a chip' competition. (I missed the reverse engineer a chip.)

I studied Computer Science, in the late 80's, but had to give it up as I discovered I'm dyslexic. This was before
colour coded editors and auto complete.

My introduction to Claude was an epiphany. Now I didn't have to worry about my spelling and my typos, I could
explain what I wanted, ask about what I didn't fully understand and it was like having a colleague to work
alongside.

My background. I left school not having achieved much and was kinda dumped out in the world having to fend for
myself. I didn't even have the qualifications to become an electrician so I had to come in through the side door as
it were. Anyway, I became an electrician because I thought electricity is always going to be part of life so I'll
always be able to earn money, whilst I'm figuring out what it is I really want to do.

As for me, I'm a 63 year old electrician. I play bridge as a hobby. I joined MENSA 35 years ago. My first test was in
the top 1%; I had a supervised test, on a Sunday morning after a night out, and scored in the top 2%, so that's my
official score.

| | |
|---|---|
| Process and size | IHP SG13CMOS5L 130 nm, Tiny Tapeout 8x4 tiles, die 1724 x 711 um |
| The chip | 4 engines, 64 x 32-bit program each, SPI host port, ID 0x0034 |
| Clock | laid out for 60 MHz |
| Layout | 35,562 cells and 9 SRAM macros, 54.6 % full |
| Timing | setup +0.821 ns at the slow corner; hold +0.239 ns at the fast corner |
| Checks | routing, DRC, LVS and antenna all 0; Tiny Tapeout precheck 10 of 10 |
| Bench | the same source on a Colorlight i9 FPGA at 35 MHz with a Raspberry Pi Pico 2 as host: 12 scripts pass |
| Formal | 82 proof tasks pass; 92 planted bugs, all caught |

The chip is laid out for 60 MHz but our FPGA reaches only 35 MHz, so nothing here was measured at 60. Several
protocols are proven on the model only. Section 9 lists every limit.

## 1. What the chip is

**Four engines.** Each engine has 64 instructions of 32 bits, a 4-word FIFO each way and four 16-bit registers,
and its own clock divider. Eight instructions follow the Raspberry Pi RP2040's PIO (JMP, WAIT, IN, OUT, PUSH, PULL,
MOV, SET); we added TIME (a stopwatch), SETX/SETY and ADDX/ADDY (16-bit numbers in one instruction), and FLAG.
Engines share eight flags with the host, one engine's FIFO can feed another's, and one write starts any set of
engines on the same clock.

**Host port and pins.** SPI with a 16-bit command word, a masked interrupt, a debug window onto each engine, and
error bits that stay set until cleared. Eight two-way pins, six outputs, five inputs, each input filtered against
glitches. A LISTEN bit keeps an engine off every pin, so it can watch a bus without touching it.

**Engine A's extras.** Software cannot make a 10 Mbit/s line code, so engine A has a hardware serialiser and a
Manchester receiver. Behind them is a 1024-word SRAM buffer: transmit, receive, full duplex (a full 1518-byte
Ethernet frame each way), or capture, recording 1024 samples of 16 pins like a small logic analyser.

![Block diagram: host port, four engines, shared flags, pins](writeup_pictures/block_diagram.png)

## 2. Reprogrammable: protocols it was not built for

The only protocol-shaped hardware is engine A's line coder. Everything else is a program.

**The drill.** We froze the chip's source and timed ourselves adding a protocol we had not planned for: Dallas
1-Wire, to a DS18B20 temperature sensor. It passed on the model in about 5 minutes, was talking to the real sensor
about 10 minutes in, and the whole job took 28 minutes. Then 60 readings a second apart, every CRC-8 good, rising
from 19.2 to 28.8 C as the sensor was held. That was on the earlier chip; on v1.0 the program is 20 words and
passes on the model.

*Mark, 29 Nov:* Holding the sensor, the grasp of my fingers was being translated into bits and bytes, and from
those into actual data.

*Mark:* Why a protocol we had not prepared for, against the clock? Pushing the boundary to get a result was more
important than just getting a measurement.

**What the programs cover.** There are 33 programs. The ones that matter here:

| Protocol | Program size | Where proven |
|---|---|---|
| UART send, receive, baud measure | 5, 13, 7 words | bench |
| I2C master, passive sniffer | 19, 29 | bench, to an AT24C256 EEPROM at 100 and 400 kHz |
| SPI master | 14 | bench, to a 74HC595 |
| 1-Wire | 20 | bench on the earlier chip; model on v1.0 |
| 4x4 keypad, NEC infra-red in and out | 16, 29, 27 | bench on the earlier chip; model on v1.0 |
| I2C slave (two engines) | 15 + 59 | model, 100 and 400 kHz, 8 of 8 planted bugs caught |
| CAN 2.0A node (two engines) | 41 + 63 | model, 500 and 125 kbit/s, 10 of 10 planted bugs caught |
| DALI, LCD 1602 | 13 + 26, 28 | model |
| Ethernet frames with link pulses | 16 | bench |

**Two chips talking.** Two copies of v1.0 on the one i9 FPGA, at 35 MHz, each with its own host port on one Pico 2,
talked to each other on the bench (20-21 Nov). CAN at 24.3 kbit/s on a single wire with a pull-up: five frames each
way, every CRC good and every frame acknowledged, and no acknowledge when the other chip was stopped. UART both ways
at once: 256 of 256 bytes each way. I2C at 100 kHz, one copy the master and the other a slave at 0x42: 256 bytes
written and read back equal, and the wrong address left unanswered. The limits: both copies sat on one FPGA and
shared its clock, and CAN ran on one wire without transceivers, so this is not yet two chips on a real bus.

**USB**, one of the two stretch goals. On the model at 60 MHz the chip enumerates as a USB keyboard using programs
alone, 7 of 7 planted faults caught, though the pads are not a USB transceiver. A listen-only tap, engine A alone in
37 words, decodes traffic between a real host and device; it passes on the model and is not yet benched.

*Mark:* At the time of testing I didn't have the keyboard to test it with. Device mode also needs about 31 clocks a
bit, more than the FPGA gives at 35 MHz, so the bench effort went to the tap.

**Ethernet**, the other stretch goal: section 7.

## 3. The protocol multimeter

An electrician's multimeter tells you what is on a wire, measures it, and on some ranges puts something out. The
chip does the same for serial buses.

*Mark, on 40 years of fault-finding as an electrician:* First, what is the fault? Second, what could cause that
fault? Third, where is that most likely to happen? Then isolate the fault by increments until it's identified.

**Measure.** TIME is a 16-bit stopwatch that counts ticks until a pin changes. A 7-word program times a start bit
and gives the baud rate: on the bench, 1200 to 460800 baud, each within 0.16 %. One engine can time another's
output while it runs, to the exact clock.

**Identify.** A host script listens to an unknown 3.3 V board without driving it, classifies each wire (UART and
its baud, I2C, SPI, LED data) and pairs wires into buses. On the bench it named WS2811 LED data at 800 kbit/s that
it had not been told about.

**Record.** In capture mode engine A's buffer takes 1024 samples of 16 pins; on the bench all 1024 read back in order.

**Talk.** Once the bus is known, the host loads the matching program and the chip joins in.

**The whole chain, on the bench (29 Nov).** v1.0 on the i9, through an RS-485 adapter, to a Modbus relay board
whose settings the identify code was not told. With a master polling the board (engines A and B of the same chip, standing in for a building
controller), engines C and D listened, timed the
shortest pulse in each reply (3,628 clocks: 9600 baud, the board's clock running about 0.5 % fast), found three frames
with a good CRC, and read the address, 255, from them. With the line quiet, it probed instead, and its first probe
was answered. Both times it then switched relay 1 on and off and read each state back; every engine's error flag
stayed clear. The same run passes on the model at other rates and addresses, and fails on all five planted faults.

*Mark, on why a meter:* Testing each leg of the circuit, knowing what reading to expect, until I found the
anomaly.

## 4. The instruction set: what we changed

The first chip used a 16-bit instruction like the PIO's, with 32-word programs. Version 1.0 widened it to 32 bits.

| | v0.4 | v1.0 |
|---|---|---|
| Instruction | 16 bits | 32 bits |
| Program | 32 words | 64 words |
| Delay on an instruction | 0 to 31 ticks | 0 to 255 ticks |
| Constants | 5 bits | 16 bits in one instruction |
| Arithmetic | count down and invert only | add, subtract, XOR, AND, OR |
| Jump conditions | 8 | 14 |
| Between engines | none | 8 flags, FIFO patch, group RUN |

*Mark, on changing the foundations:* We had packed everything into 6x4. We'd optimised that workspace. We now had
more area to work with, and we could use the knowledge we'd gleaned so far.

Beyond the PIO: **TIME** makes it a measuring tool; **WAIT with a timeout** means a dead bus cannot hang an engine;
**side-set that writes pin directions** gives open-drain I2C on real wires. Formal proof found three faults in the
first v1.0 rules, all fixed before layout.

## 5. How we proved it

Every change went through three tests before it counted, and every new test had a bug planted in the design to
prove the test could fail.

*Mark, on where the method came from:* At the end of the day I have to hand over, and walk away from, a system
that's been tested, commissioned and proven as working. That's my experience and history. That's how I work.

| Layer | What it does | Result |
|---|---|---|
| Python model | the reference, with a range check on every register every clock | every program runs against model devices |
| Side-by-side random test | random programs, pins and host traffic; Verilog and model compared every clock | identical, with flip-flop memories and with IHP's SRAM model |
| Whole-chip test | the chip driven only through its SPI port, by early- and late-sampling hosts | passes in six builds; 12 of 12 planted bugs caught |
| Host scripts on the model | the real Pico scripts, unchanged, against a model of the chip and bench | each passes, and fails on its planted faults |
| Formal proof | 82 proof tasks on the port, pins, serialiser, receiver, FIFOs and engine ([formal/](../formal/README.md)) | all pass; 92 planted bugs caught, one of them only in a longer run of its own |
| Engine isolation | nothing one engine does can change another, outside the flags and patches it is given | proved |
| Gate level | the Tiny Tapeout test on the laid-out netlist | passes; fails on a planted fault |

**A bug simulation missed.** On the first day the chip passed in simulation and returned a wrong last bit on the
bench: the ESP32 host read the data line later than the simulated host. We changed the port so MISO only moves
after a falling clock edge and added a late-sampling host to the tests. It then ran 15,372 checks with no errors.

*Mark, on simulation saying yes and the board saying no:* We needed to find out why. We needed to adapt the system
to the real world. We needed to understand.

**Not proved:** the formal work used flip-flop models in place of the IHP macros, and the full 1024-word buffer
compare is bounded only.

## 6. Layout: from 6x4 tiles to 8x4

The first chip went onto 6x4 tiles at 40 MHz, clean, once the program stores moved from flip-flops to SRAM macros.
When Jane Street confirmed 8x4 tiles on 9 Nov, the room went to the 32-bit instruction set, the 1024-word buffer
and 60 MHz.

| | 6x4 tiles | 8x4 tiles |
|---|---|---|
| Programs | 32 x 16 bits | 64 x 32 bits |
| Engine A's buffer | 64 words | 1024 words |
| Clock | 40 MHz | 60 MHz |
| Cells | 25,457 | 35,562 |
| Full | 46.5 % | 54.6 % |

**The routing fight.** The first v1.0 layout failed with 14,146 routing violations, and three attempts failed the
same way. We stopped changing things and ran single-factor trials, one change at a time on the old, working design.

*Mark, on the repeats rule:* If you have a fault, and you try to fix it at the place you are in the system and it
doesn't work three times, then the fault is not there. It's in a lower part, so step back, go down a level and check
there.

*Mark, 16 Nov, before the trials:* "It's not 4 engines." The engines worked. It was the feed to the engines that was
the problem. Looking at the maps you could see the congestion.

Moving the macros brought the overflow from 7,156 to 1,315 to 497, and on 18 Nov the full flow ran clean. The
fixes from the formal work then jammed it again; two placements on 19 Nov brought the overflow to 11.

*Mark, on "put the odd stuff at one end":* The thought was, move the parts that actually work to one side and isolate
the rest to the other. The working parts are fine. Optimise the rest.

The final layout has the buffer in the bottom-left corner and each engine's two program macros on opposite edges.
It is clean on every check, and identical, metric for metric, between our local run and GitHub's.

![The layout: engine A's buffer bottom left, the program memories along the top and bottom edges](writeup_pictures/layout.jpg)

*The layout as rendered on 20 Nov. The final run changed only the hold-repair setting; the memory placement is the same.*

Congestion in the placement trials, on the one horizontal wiring layer. Red is where 20 or more wires want to cross the
same 7.2 um square; grey is memory, which wires cannot cross. First an early placement (overflow 9,186), then the one
that first routed clean on 18 Nov (overflow 5). The final placement came later.

![Congestion map before the move](writeup_pictures/congestion_before.png)
![Congestion map after the move](writeup_pictures/congestion_after.png)

## 7. On the bench

We have no silicon. The bench results come from the chip's own source built into FPGAs, driven through the same
SPI port by a real host. Five FPGA boards were used; the final chip runs on a Colorlight i9 at 35 MHz with a
Raspberry Pi Pico 2. A result counts only when a scripted sequence is read back line by line, a rule that came from
a keypad with crossed columns whose key names looked plausible and passed.

*Mark, on the bench:* I don't trust what I've wired. I do what I think is right and then test. First I assume I've
got it wrong, and check. It's a bit of a bind, but more often than not it's down to a mistake I've made on the pins.

![The bench: Pico 2 host on the left, Colorlight i9 on the right, scope probe on the Ethernet output](writeup_pictures/rig.jpg)

**The final chip (v1.0) on the i9.**

| Test | What was read back |
|---|---|
| Power-on, rules, features | ID 0x0034; stores cleared; LISTEN; flags; interrupts; the FIFO patch; 1024 samples captured |
| UART | 115200, 57600 and 19200 baud, engine B timing engine A's bits |
| I2C | an AT24C256 EEPROM written and read; a second engine sniffing the first at 100 and 400 kHz, byte for byte |
| SPI | a 74HC595, 16 bytes, the clock timed by a second engine |
| Ethernet | ARP answered and a ping echoed over a loopback wire, checksums right, another address unanswered |
| The buffer at full depth | 1024 words held and read back; a 1518-byte frame through the 512 + 512 rings, every byte and the FCS right |

**On the scope**, the chip sending a 64-byte frame every 5 ms and catching each one back on its own receiver: the
preamble's period reads 230 ns (worked out 228.6), the whole frame 66 us (worked out 66), the swing 3.3 V with
edges under 10 ns. Over the runs logged with the probe on, 105,703 frames went out and every one came back right.

![The preamble, 80 ns a division](writeup_pictures/scope_preamble.png)
![Preamble running into data, 800 ns a division](writeup_pictures/scope_data.png)
![One whole frame, 8 us a division](writeup_pictures/scope_frame.png)

**The earlier chip, on four other boards** (not all repeated on v1.0): the first whole chip on hardware on day one;
I2C on real wires with clock stretching; Ethernet at 10 Mbit/s, 336,100 frames clean; NEC infra-red from real
remotes. Into a real PC Ethernet adapter, the adapter linked from the chip's link pulses and took 1000 of 1000 frames
in one run and 994 of 1000 in another, through 100 ohms a line and 220 pF across the pair. With the capacitor out,
182 of 1000.

*Mark, on reaching for a part to shape the line:* A Zener diode is a staple component to a fire alarm engineer of a
certain age. Controlling voltage to trigger fault or fire was important.

## 8. The little things

*Mark:* My grandmother, Eva Stanners (née Riddle), was a wise woman. She had no knowledge of electrical systems, but
she knew about life, and she told me as a teenager: "It's not the big things that matter, it's the small things."
I've learnt that to mean: don't make huge changes, look at the little parts.

None of these was a design fault. Each one stopped the work until it was found.

- The free MachXO tools break LUT RAM, then block RAM, on real hardware.
- Ball letters H and M look alike on the kit's silkscreen.
- Keypad columns crossed, and the key names still looked plausible.
- A phone's camera app pulses infrared at the receiver.
- An unpowered logic analyser clamped the I2C lines.
- A dangling contact that passed steady levels but not pulses.
- A lead one hole along on the header, twice in two nights.
- A USB hub with no upstream lead: lights on, nothing through.
- A 30-pin header counted from the wrong end.
- Fitting a jumper live reset the FPGA. So did putting the scope probe on.
- A ground lead in the clock row: three leads in hand, not two.
- The power stripe under the macro, joining ground to supply.

## 9. What it does not do yet

- **Speed.** Laid out for 60 MHz, benched at 35 MHz. No measurement at 60.
- **Margins.** Hold +0.239 ns, setup +0.821 ns: clean, not generous.
- **Model only on v1.0:** CAN and the I2C slave on one chip, 1-Wire, keypad, infra-red, DALI, the LCD.
  Several were benched on the earlier chip.
- **Not yet benched on v1.0:** Ethernet into a real adapter, the USB tap, a 1518-byte frame at the full line rate.
- **SPI mode 0 only.** The program we have is a mode 0 master; modes 1 to 3 need their own programs and are not written.
- **No CRC hardware.** The host works out the Ethernet FCS and the CAN CRC.
- **3.3 V CMOS pads.** Ethernet needs the resistors and capacitor; a product would use a transformer.
- **Program space.** 64 words is tight for CAN receive (63) and the I2C slave (59).

## 10. How we worked: Mark and Claude

Claude is an AI model made by Anthropic, used through Claude Code on Mark's PC. This is the statement of AI use the
competition asks for.

**Who did what.** Claude wrote the Verilog, the model and assembler, the tests, the formal properties, the host
scripts and the layout tools, ran the layout flow, and drafted the documents, including the plain text of this
write-up. Mark made the design decisions, set the rules of proof, did all the wiring, soldering and measuring, and
was the only one of us who could see the board.

*Mark, on the split:* I asked that a thing be done and I asked to see the result. If there was an issue, we
identified what the issue was, and then we moved on.

*Mark, on keeping an AI honest:* If there were three errors, we took a step back and looked at the system as a
whole. Go back to the last correct test and start again from there.

**Where Claude got it wrong**, from the diary: misread a script's exit code as a layout failure; reported backups
as working for days when an oversized file had stopped every one; blamed the keep-out zones for the routing failure;
planted two test faults where the script did not look; named the wrong lead on the bench; and said "good decision"
to the USB plan at once, until Mark asked for a real check and the check changed the plan.

*Mark, on what taught him most:* The thing that taught me the most about working with AI came earlier, during the
Jane Street neural net puzzles. Claude told me a number of times that we'd gone as far as we could and now was the
time to give up, but I asked to take a step back, look at the problems and evaluate. We worked through two neural
net puzzles together and got the answers: the first took about 3 days, the second about 8.

**Where Mark's ideas turned the work.**

| When | Idea | What came of it |
|---|---|---|
| 2 Nov | Ada-style range checks in the model | every register checked on every clock |
| 2 Nov | let side-set write pin directions | open-drain I2C on real wires |
| 3 Nov | "does one engine failing hurt the others?" | an isolation test, later a formal proof |
| 6 Nov | the repeats rule | the method that cracked the v1.0 routing |
| 10 Nov | 8x4 tiles and a 32-bit instruction | v1.0 |
| 16 Nov | "It's not 4 engines" | the single-factor trials |
| 19 Nov | offset the pairs; odd stuff at one end | the layout that passed |
| 20 Nov | USB as a listen-only tap | a result we can stand behind |

*Mark's words, typed 29 Nov; spelling corrected, nothing else changed:*

During Covid I was home alone. I was unable to work as an electrician so I followed my interests. I bought a cheap
oscilloscope, all the electronic bits and pieces I could use, FPGA boards and Arduino kit. It wasn't enough though.
My mind took me higher and it was only once I learnt about AI I could actually take my thoughts to where I was
actually able to achieve what I wanted to do.

Once I was able to use AI I found my thinking could be translated into actual achievements. My mind works faster
than my fingers can type so, in the past one would trip over the other, I would have to back track and the thoughts
would get messed up.

Once I started using Claude I found I could skip the parts that tripped me up. Claude wasn't always perfect, it
would hit walls, veer off on tangents, so it took some getting used to, but once I learnt how to work with Claude it
worked well.

**Which models.** Most commits name the Claude model that made them: Claude Opus 5.5 on 90, Claude Fable 5.1 on 49,
Claude Sonnet 5.5 on 18 and Claude Fable 5.2 on 9, over the two repositories. The rest name none. Claude Opus 5.6
checked the figures in this write-up. Which model did which job was not logged beyond that.

## 11. Borrowed and built

**Borrowed.** The instruction style: the Raspberry Pi RP2040's PIO. How to put IHP SRAM macros through the Tiny
Tapeout flow, and the timing-repair settings: Ken Pettit's PRISM walkthrough (one setting from it, the keep-out at
the macro pin face, had to change for our layout). The power-grid plugin: J.L. Nuijens, unchanged, Apache-2.0.
IHP's open PDK and macros, the Tiny Tapeout template, LibreLane. Tools: OSS CAD Suite, SymbiYosys, sigrok,
MicroPython, Quartus, Xilinx ISE.

**Built here.** Everything else: the engines, host port, serialiser and receiver; the model, assembler and every
test; the formal properties; 33 programs and the host library; FPGA wrappers for five boards; the bench and layout
tools.

## 12. The alternative we built to test our own design

With the chip laid out, we spent two days building the other obvious design from scratch, to see whether we
had chosen well. In place of a program counter and instructions it has a state register and a table: on every
clock the first true condition in the current row fires. We proved it the same way as the chip and ran it on
the same FPGA.

| | The chip's engine | The table machine |
|---|---|---|
| I2C slave | 2 engines, 74 words | 1 machine, 24 rows |
| CAN node | 2 engines, 104 words | 2 machines, 37 rows |
| Shortest START it survives | 9 clocks | 1 clock |
| Memory for 64 steps | 2,048 bits | 8,192 bits |
| New fixed hardware for CAN | none | destuffer, CRC, a second counter |
| Sums and comparisons of measured values | yes | no |

The table reacts faster and its programs are shorter. It costs four times the memory, needs new hardware for each
family of protocol, and cannot do arithmetic. A protocol the table has no piece for cannot be done at all; the
engine can usually do it, slowly. It has no layout and no timing in the IHP library, so the comparison stops at
the FPGA.

*Mark, on why build a rival at all:* We had time. I just wanted to evaluate what we'd already done: check whether,
if we started again from now, we'd gain anything from the knowledge we'd learnt.

## 13. Where it goes next

This section is a concept, not a result. Nothing in it is built.

*Mark, on what he would build first:* WiFi: remote connectivity.

The chip has no radio of its own. In the concept the host microcontroller, an RP2350 as on the Tiny Tapeout demo
board, would carry the WiFi, so the meter could be read and driven from a distance.
