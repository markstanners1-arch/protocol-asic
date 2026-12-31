#!/bin/bash
# Colorlight i9 v7.2 (LFE5U-45F-6BG381): build a design and load it to the FPGA's SRAM through the breakout's USB-C DAPLink.
#   bash fpga/i9/build.sh [blink|blink_fast]    blink.v / blink_fast.v, built and loaded
#   bash fpga/i9/build.sh chip [load]           the chip (chip_i9.v + chip_i9.lpf) at 40 MHz: build/chip_i9.bit;
#                                               loaded only with "load"
#     On the isa-v1 branch the default is this repository's src/ (instruction set v1.0, ID 0x0034).
#     TT_REF=<commit>  builds the Tiny Tapeout repository's src/ at that commit instead (856c569: the v0.4 chip as
#                      taped out, ID 0x0024)
#     SEED=<n>         nextpnr placement seed (default 1. v0.4: seed 5 gave 40.29 MHz. v1.0, 16 Nov: seeds 1-9
#                      gave 36.7 to 38.8 MHz, none closes 40: the block RAM read, the decode and the 16-bit ALU in one
#                      clock)
#     CLK=35           the chip clock 35 MHz (PLL 25 / 5 x 7 / 17), which v1.0 closes; build/chip_i9_35.bit
#     CLK=20           20 MHz (PLL 25 / 5 x 4 / 30): SERDIV 0 gives an exact 10 Mbit/s; build/chip_i9_20.bit
# SRAM only (no -f): the design is gone at power-off and the flash keeps the factory image.
# Plug the board straight into a PC socket.
set -e
cd "$(dirname "$0")"
T=/d/Tools/oss-cad-suite
export PATH="$T/bin:$T/lib:$PATH"
mkdir -p build
LOADER="openFPGALoader -c cmsisdap --vid 0x0d28 --pid 0x0204"

pack() {   # pack <name>
    rm -f "build/$1.bit"
    ecppack "build/$1.config" "build/$1.bit" || true   # the Windows ecppack exits 127 after writing a good file
    [ -s "build/$1.bit" ] || ecppack "build/$1.config" "build/$1.bit" || true
    [ -s "build/$1.bit" ] || { echo "ecppack wrote no bitstream"; exit 1; }
}

if [ "$1" != chip ]; then
    TOP=${1:-blink}
    yosys -q -p "synth_ecp5 -top $TOP -json build/$TOP.json" "$TOP.v"
    nextpnr-ecp5 -q --45k --package CABGA381 --speed 6 --json "build/$TOP.json" --lpf "$TOP.lpf" --textcfg "build/$TOP.config" \
        --log "build/$TOP.pnr.log"
    pack "$TOP"
    grep -E "Max frequency|TRELLIS_(COMB|FF|IO):" "build/$TOP.pnr.log" | tail -4 || true
    $LOADER "build/$TOP.bit"
    exit 0
fi

NAME=chip_i9; DEFS=""
[ "$CLK" = 35 ] && { NAME=chip_i9_35; DEFS="-DCLK35"; }
[ "$CLK" = 20 ] && { NAME=chip_i9_20; DEFS="-DCLK20"; }
FILES="chip.v cluster.v host_spi.v engine.v serialiser.v receiver.v crc32.v prog_mem.v fifo_mem.v glitch_filter.v"
if [ -z "$TT_REF" ]; then
    S=../../src; echo "== $NAME: this repository's src/ ($(git rev-parse --abbrev-ref HEAD) $(git rev-parse --short HEAD))"
else
    REF=$TT_REF; S=build/tt_src
    mkdir -p $S
    for f in $FILES; do git -C /d/ProtocolASIC_TT show "$REF:src/$f" > "$S/$f"; done
    echo "== $NAME: Tiny Tapeout src/ at $(git -C /d/ProtocolASIC_TT rev-parse --short "$REF")"
fi
SRCS=""; for f in $FILES; do SRCS="$SRCS $S/$f"; done

# Program stores (64 x 32 on v1.0, 32 x 16 on v0.4) marked block RAM: left alone, yosys puts them in LUT RAM. The
# 1024-word buffer maps to one DP16KD (1024 x 18) by itself.
yosys -l "build/$NAME.yosys.log" -q -p "read_verilog $DEFS $SRCS chip_i9.v; hierarchy -top chip_i9; proc; opt_clean; \
    setattr -set ram_style \"block\" prog_mem/mem; synth_ecp5 -top chip_i9 -json build/$NAME.json; stat"
nextpnr-ecp5 -q --45k --package CABGA381 --speed 6 --json "build/$NAME.json" --lpf chip_i9.lpf \
    --textcfg "build/$NAME.config" --seed "${SEED:-1}" --log "build/$NAME.pnr.log" --timing-allow-fail
pack "$NAME"
echo "built build/$NAME.bit"
grep -E "Total LUT4s|TRELLIS_(COMB|FF|IO):|DP16KD:" "build/$NAME.pnr.log" || true
grep -E "Max frequency for clock" "build/$NAME.pnr.log" | tail -1 || true
[ "$2" = load ] && $LOADER "build/$NAME.bit"
exit 0
