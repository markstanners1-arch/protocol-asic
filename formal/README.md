# Formal proofs

Machine-checked proofs, with SymbiYosys, that the chip's Verilog keeps its safety rules. The sources in `../src/` are
not edited: the properties are attached from outside.

## Run them

Needs the [OSS CAD Suite](https://github.com/YosysHQ/oss-cad-suite-build) (used here: 2026-11-02) and Python 3 on PATH.
From the repository's root:

    bash formal/run.sh engine                           # one block, every task
    bash formal/run.sh engine r3_ff4                    # one task
    BUG=r3_fault bash formal/run.sh engine r3_ff4_bmc   # the same check on a copy with a planted bug: must FAIL
    JOBS=6 bash formal/all.sh                           # everything, compared with expected.txt

Run one job at a time, the whole set takes about 1 hour 50 minutes on a desktop PC. It has been run on Windows (Git Bash)
only.

## What the results mean

- **Bounded:** no input sequence from reset breaks the rule within that many clocks.
- **Induction:** the rule holds for ever.
- **Planted bug:** one changed line in a copy of the source. The check must FAIL on it, or it proves nothing.
- **Probe:** a check expected to FAIL on the real design, because it asks for more than the design promises.

`expected.txt` lists every result: 82 proof and cover tasks that pass, 5 probes that fail, and 95 planted-bug checks (91
different bugs) that fail. One more bug, `ch_sig_on_pop`, shows only after 132 clocks and takes about an hour, so it is run on its
own with `chip_deep`.

## What is proved

| Block | Rules |
|---|---|
| `engine` | With LISTEN on, no pin is driven, whatever the program. Stopping an engine releases its pins on the next clock. A program changes only the pins inside its configured windows. The program counter steps, wraps, jumps and times out where it should. A WAIT with a timeout ends on time |
| `cluster` | A program store cannot change while its engine runs. The flags follow their rule, and a set beats a clear. A stopped engine changes no flag and loses no word from the FIFO patch. Error bits stay until the host clears them |
| `clear` | After reset every program word is 0 until the host writes it, and no engine can start before that is done |
| `iso` | Engine isolation: nothing the other engines do changes an engine's state, timing, pins or registers, except through the assumptions below |
| `rdfree` | A host read changes nothing, except the three registers documented to hand over a word |
| `chip` | FILTER and SIG change only when addressed. A cluster number that does not exist does nothing. Only a host write starts or stops an engine. With every engine stopped, no engine pin is driven |
| `host_spi`, `host_spi_limit` | Writes and reads go exactly where the command says, once. MISO moves only after a falling clock edge. Read data is right with SCK held for 3 clocks a half period (bounded); the probe at 2 clocks fails. The documented limit is 4 |
| `pinbank`, `pinbank_nc` | The lowest-numbered engine driving a pin wins. A write changes only its own register, and a read returns it. IRQ is high exactly when it should be |
| `glitch_filter` | No pulse shorter than the setting gets through, and every long enough level does |
| `fifo` | Levels are exact, nothing overflows or underflows, and words leave in order: the 4-word FIFOs, the 64- and 1024-word buffer and both full-duplex rings |
| `serialiser` | A frame starts only when complete, an underrun is flagged, the bits are the words in order, and every half-bit has the exact length |
| `receiver` | Words are written only when armed and with room, the count is exact, and a mode change is refused while busy |
| `loop` | What the serialiser sends, the receiver returns (bounded: 190, 222 and 360 clocks) |

## Assumptions of the isolation proof

Two copies of the cluster run side by side. One engine is the same in both and everything else is free to differ. The
engine then behaves the same in both for ever, provided that:

1. the host treats that engine the same in both;
2. the flags its program reads are treated the same in both;
3. the pins its program reads carry the same levels in both;
4. the FIFO patch does not join it to another engine.

Dropping assumption 2, 3 or 4 makes the proof fail, as it should: these are the probes `iso_noa2`, `iso_noa3` and `iso_noa4`.
Where two engines drive the same pin, the lower-numbered one wins, and that is outside the isolation result.

## Faults the proofs found

Three, in the first v1.0 source. All were fixed before the final layout, and each fix is now guarded by a proof and a
planted bug.

1. No setting could make an engine listen only: a program could still drive a pin. LISTEN was added.
2. A stopped engine could still set or clear the shared flags.
3. The FIFO patch could lose a word into a stopped engine.

## Not covered

- IHP's SRAM macros: the proofs use the flip-flop memories.
- The 1024-word buffer in the isolation proof: its read data is assumed equal, and its port activity is proved equal.
- `rdfree` and `chip` use the 64-word buffer.
- The CRC unit's arithmetic, the receive pin's latch in the Tiny Tapeout wrapper, and the results of individual
  instructions beyond the rules above. The model and the side-by-side random test cover the instructions.
