#!/bin/bash
# RTL test of the i9 wrapper: bash fpga/i9/sim.sh. On the isa-v1 branch it tests this repository's src/ (v1.0, ID
# 0x0034); TT_REF=<commit> tests the sources build.sh extracted from the Tiny Tapeout repository (build/tt_src: run
# TT_REF=<commit> bash fpga/i9/build.sh chip first), with V04=1 for a v0.4 commit (the ID and CLKDIV checks only).
set -e
cd "$(dirname "$0")"
export PATH="/d/Tools/oss-cad-suite/bin:/d/Tools/oss-cad-suite/lib:$PATH"
S=../../src; [ -n "$TT_REF" ] && S=build/tt_src
DEF=""; [ -n "$V04" ] && DEF="-DV04"
[ -f $S/chip.v ] || { echo "no $S: run build.sh chip first"; exit 1; }
mkdir -p build
iverilog -g2012 $DEF -o build/tb_chip_i9.vvp $S/chip.v $S/cluster.v $S/host_spi.v $S/engine.v $S/serialiser.v \
    $S/receiver.v $S/crc32.v $S/prog_mem.v $S/fifo_mem.v $S/glitch_filter.v chip_i9.v tb_chip_i9.v
(cd build && vvp -n tb_chip_i9.vvp | grep -vE "finish called")
