// Test of the i9 wrapper (chip_i9.v) through its host port, the PLL replaced by a pass-through (instruction set v1.0):
// the ID register reads 0x0034; each of the four engines' CLKDIV takes a different value and reads it back; IRQ is low
// with nothing pending; a program loaded through PADDR / PDATA in one transaction (64 x 32-bit words, high half first)
// and started by RUN computes 1000 + 234 and pushes it; the debug window shows its PC and X; a second engine waits for
// a flag set by the host, clears it and sets another (FLAGS), which raises IRQ through IRQEN.
// Run: bash fpga/i9/sim.sh (V04=1 with TT_REF=<commit>: the v0.4 checks only, ID 0x0024).
`timescale 1ns/1ps
`default_nettype none

module EHXPLLL #(
    parameter PLLRST_ENA = "", INTFB_WAKE = "", STDBY_ENABLE = "", DPHASE_SOURCE = "",
    parameter OUTDIVIDER_MUXA = "", OUTDIVIDER_MUXB = "", OUTDIVIDER_MUXC = "", OUTDIVIDER_MUXD = "",
    parameter CLKI_DIV = 1, CLKOP_ENABLE = "", CLKOP_DIV = 1, CLKOP_CPHASE = 0, CLKOP_FPHASE = 0,
    parameter FEEDBK_PATH = "", CLKFB_DIV = 1
) (
    input wire RST, STDBY, CLKI, CLKFB, PHASESEL0, PHASESEL1, PHASEDIR, PHASESTEP, PHASELOADREG, PLLWAKESYNC, ENCLKOP,
    output wire CLKOP, LOCK
);
    assign CLKOP = CLKI;
    assign LOCK  = 1'b1;
endmodule

module tb_chip_i9;
    reg clk = 0; always #12.5 clk = ~clk;      // the chip clock itself (40 MHz) through the pass-through PLL
    reg cs_n = 1, sck = 0, mosi = 0;
    wire miso, irq, led;
    wire [5:0] uo;
    wire [7:0] uio;
    pullup pu[7:0] (uio);
    chip_i9 dut (.clk25(clk), .rst_n_pin(1'b1), .cs_n(cs_n), .sck(sck), .mosi(mosi), .miso(miso), .irq(irq),
                 .ui_hi(5'b11111), .uo(uo), .uio(uio), .led(led));

    localparam HALF = 8;               // SCK = clk/16
    integer errors = 0;
    task spi_bit(input b, output r);
        begin mosi = b; repeat (HALF) @(posedge clk); sck = 1; r = miso; repeat (HALF) @(posedge clk); sck = 0; end
    endtask
    task spi_word(input [15:0] w, output [15:0] got);
        integer i; reg r;
        begin for (i = 15; i >= 0; i = i - 1) begin spi_bit(w[i], r); got[i] = r; end end
    endtask
    task begin_t(input [15:0] cmd);
        reg [15:0] d;
        begin cs_n = 0; repeat (HALF) @(posedge clk); spi_word(cmd, d); end
    endtask
    task end_t;
        begin repeat (HALF) @(posedge clk); cs_n = 1; repeat (2 * HALF) @(posedge clk); end
    endtask
    task xfer(input [15:0] cmd, input [15:0] w, output [15:0] got);
        begin begin_t(cmd); spi_word(w, got); end_t; end
    endtask
    task wr(input [2:0] e, input [5:0] a, input [15:0] w);
        reg [15:0] d;
        begin xfer({1'b0, e, 6'd0, a}, w, d); end
    endtask
    task rd(input [2:0] e, input [5:0] a, output [15:0] w);
        begin xfer({1'b1, e, 6'd0, a}, 16'd0, w); end
    endtask
    task check(input [511:0] what, input [15:0] got, input [15:0] want);
        begin
            if (got !== want) begin $display("FAIL: %0s = 0x%h, expected 0x%h", what, got, want); errors = errors + 1; end
            else $display("ok:   %0s = 0x%h", what, got);
        end
    endtask

    // set x, 1000 / add x, 234 / mov isr, x / push block / done: jmp done   (model/asm.py, v1.0)
    reg [31:0] prog_a [0:4];
    // wait 1, flag 5, clear / flag set 6 / done: jmp done
    reg [31:0] prog_b [0:2];
    reg [15:0] w, d;
    integer e, i;
    initial begin
        prog_a[0] = 32'h800003E8; prog_a[1] = 32'hA00000EA; prog_a[2] = 32'h50006001; prog_a[3] = 32'h40002000;
        prog_a[4] = 32'h00000004;
        prog_b[0] = 32'h10009405; prog_b[1] = 32'hC0000006; prog_b[2] = 32'h00000002;
        repeat (400) @(posedge clk);                                   // past the 255-clock power-on count
`ifdef V04
        rd(0, 6'h2A, w); check("ID", w, 16'h0024);
`else
        rd(0, 6'h2A, w); check("ID (v1.0, 4 engines)", w, 16'h0034);
`endif
        for (e = 0; e < 4; e = e + 1) wr(e[2:0], 6'h21, 16'h0100 + 7 * e);
        for (e = 0; e < 4; e = e + 1) begin
            rd(e[2:0], 6'h21, w); check("engine CLKDIV read back", w, 16'h0100 + 7 * e);
        end
        check("IRQ with nothing pending", {15'd0, irq}, 16'd0);
`ifndef V04
        // engine 1: the whole program store in one transaction (PADDR 0, then PDATA, a port), unused words 0
        begin_t({1'b0, 3'd1, 6'd0, 6'h00});
        spi_word(16'd0, d);
        for (i = 0; i < 64; i = i + 1) begin
            spi_word(i < 5 ? prog_a[i][31:16] : 16'd0, d); spi_word(i < 5 ? prog_a[i][15:0] : 16'd0, d);
        end
        end_t;
        rd(1, 6'h00, w); check("PADDR after 64 instructions (wraps to 0)", w, 16'd0);
        wr(1, 6'h21, 16'd0);                                           // CLKDIV 0
        wr(1, 6'h22, 16'h0400);                                        // WRAP: bottom 0, top 4
        wr(1, 6'h3F, 16'h0002);                                        // RUN: engine 1 alone
        rd(0, 6'h3F, w); check("RUN read back", w, 16'h0002);
        repeat (50) @(posedge clk);
        rd(1, 6'h04, w); check("engine 1 debug PC (parked at done)", w, 16'd4);
        rd(1, 6'h05, w); check("engine 1 debug X = 1000 + 234", w, 16'd1234);
        check("IRQ: engine 1's RX FIFO holds a word", {15'd0, irq}, 16'd1);
        rd(1, 6'h27, w); check("engine 1 RX FIFO", w, 16'd1234);
        check("IRQ after the read", {15'd0, irq}, 16'd0);
        // engine 2: waits for flag 5 (clearing it), sets flag 6; flag 6 raises IRQ through IRQEN
        begin_t({1'b0, 3'd2, 6'd0, 6'h00});
        spi_word(16'd0, d);
        for (i = 0; i < 3; i = i + 1) begin spi_word(prog_b[i][31:16], d); spi_word(prog_b[i][15:0], d); end
        end_t;
        wr(2, 6'h21, 16'd0);                                           // CLKDIV 0 (it held 0x010E from above)
        wr(2, 6'h22, 16'h0200);                                        // WRAP: bottom 0, top 2
        wr(0, 6'h3E, 16'h0040);                                        // IRQEN: flag 6 only
        wr(2, 6'h20, 16'h0001);                                        // CTRL: run
        repeat (20) @(posedge clk);
        rd(0, 6'h3D, w); check("FLAGS before the host's go", w, 16'h0000);
        wr(0, 6'h3D, 16'h0020);                                        // set flag 5
        repeat (20) @(posedge clk);
        rd(0, 6'h3E, w); check("IRQEN read back", w, 16'h0040);
        rd(3, 6'h3D, w); check("FLAGS (read as engine 3)", w, 16'h0040);
        rd(0, 6'h3D, w); check("FLAGS: 5 cleared by the engine, 6 set", w, 16'h0040);
        check("IRQ from flag 6", {15'd0, irq}, 16'd1);
        wr(0, 6'h3D, 16'h4000);                                        // clear flag 6
        repeat (4) @(posedge clk);
        check("IRQ after clearing flag 6", {15'd0, irq}, 16'd0);
`endif
        if (errors) $display("FAIL (%0d)", errors); else $display("PASS");
        $finish;
    end
endmodule
