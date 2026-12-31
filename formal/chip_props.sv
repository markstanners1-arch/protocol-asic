// The chip's top level (src/chip.v, unedited; bound): the chip-wide registers and the path from the host port's
// strobes to the cluster. The whole chip is in the proof, as on
// Tiny Tapeout: 4 engines, CRC = 0; CS, SCK, MOSI and every pin free on every clock.
//
//   CH1 ch_filter_*   FILTER (0x29) changes only on the clock after the host port's write strobe with register 0x29
//                     and a cluster number that exists, and then holds the low 8 bits written
//   CH2 ch_sig_*      SIG (0x3C) likewise, all 16 bits
//   CH3 ch_cluster_wr the cluster sees a write or a pop only on a clock where the host port's strobe is on (and its
//                     engine, register and data are the host port's)
//   CH4 ch_no_cluster a command for a cluster number that does not exist writes nothing and reads 0
//   CH5 ch_reads      FILTER, ID and SIG read back: 0x29 the filter setting, 0x2A the ID (0x0034: v1.0, 4 engines),
//                     0x3C the signature, whatever the engine field says
//   CH6 ch_run_needs_write  an engine's RUN bit changes only on the clock after a host write strobe with register
//                     0x20 or 0x3F (no transaction starts or stops an engine any other way)
//   CH7 ch_stopped_no_pins  with every engine stopped on the last clock, the chip drives none of its engine pins
//                     (uio_oe = 0 and uo_out[7:2] = 0): no host transaction changes a pin by itself
//   CH8 ch_pins_are_bank    the pads carry the cluster's pin bank: uio_oe and uio_out its pins 0-7, uo_out[7:2] its
//                     pins 8-13, each level only where driven
`default_nettype none

module chip_props #(parameter NENG = 4, parameter NCLUSTER = 1) (
    input wire        clk,
    input wire        rst_n,
    input wire [7:0]  uo_out,
    input wire [7:0]  uio_out,
    input wire [7:0]  uio_oe
);
    reg f_init = 1'b1;
    always @(posedge clk) f_init <= 1'b0;
    always @(*) if (f_init) start_in_reset: assume (!rst_n);

    wire        h_wr    = protocol_chip.h_wr;
    wire        h_pop   = protocol_chip.h_pop;
    wire [5:0]  h_clu   = protocol_chip.h_clu;
    wire [2:0]  h_eng   = protocol_chip.h_eng;
    wire [5:0]  h_addr  = protocol_chip.h_addr;
    wire [15:0] h_wdata = protocol_chip.h_wdata;
    wire [15:0] h_rdata = protocol_chip.h_rdata;
    wire [7:0]  filt    = protocol_chip.r_filter;
    wire [15:0] sig     = protocol_chip.r_sig;
    localparam [3:0] N4 = NENG;

    reg [NENG-1:0] runs;
    integer k;
    always @(*) for (k = 0; k < NENG; k = k + 1) runs[k] = protocol_chip.clu[0].u.slot_run[k];

    // the cluster number named by the command exists. The command is latched at least 128 clocks before a strobe, so
    // the chip's registered copy of this compare is the same; here the direct compare is used and the proof shows
    // the registered copy never lets a write through that the direct one would refuse.
    wire clu_ok = (h_clu < NCLUSTER);

    always @(posedge clk) if (!f_init && $past(rst_n) && rst_n) begin
        if (filt != $past(filt)) ch_filter_only_when_addressed: assert ($past(h_wr && h_addr == 6'h29 && clu_ok));
        if ($past(h_wr && h_addr == 6'h29 && protocol_chip.clu_ok_r)) ch_filter_takes_value: assert (filt == $past(h_wdata[7:0]));
        if (sig != $past(sig)) ch_sig_only_when_addressed: assert ($past(h_wr && h_addr == 6'h3C && clu_ok));
        if ($past(h_wr && h_addr == 6'h3C && protocol_chip.clu_ok_r)) ch_sig_takes_value: assert (sig == $past(h_wdata));
        if (runs != $past(runs)) ch_run_needs_write: assert ($past(h_wr && clu_ok && (h_addr == 6'h20 || h_addr == 6'h3F)));
        if ($past(runs) == {NENG{1'b0}}) ch_stopped_no_pins: assert (uio_oe == 8'd0 && uo_out[7:2] == 6'd0 && uio_out == 8'd0);
    end
    always @(*) if (!f_init) begin
        if (protocol_chip.clu[0].u.wr)  ch_cluster_wr:  assert (h_wr && h_clu == 6'd0 && protocol_chip.clu[0].u.eng == h_eng &&
                                                                protocol_chip.clu[0].u.addr == h_addr && protocol_chip.clu[0].u.wdata == h_wdata);
        if (protocol_chip.clu[0].u.pop) ch_cluster_pop: assert (h_pop && h_clu == 6'd0 && protocol_chip.clu[0].u.eng == h_eng &&
                                                                protocol_chip.clu[0].u.addr == h_addr);
        if (!clu_ok) ch_no_cluster_reads_0: assert (h_rdata == 16'd0);
        if (clu_ok && h_addr == 6'h29) ch_reads_filter: assert (h_rdata == {8'd0, filt});
        if (clu_ok && h_addr == 6'h2A) ch_reads_id:     assert (h_rdata == {8'd0, 4'd3, N4});
        if (clu_ok && h_addr == 6'h3C) ch_reads_sig:    assert (h_rdata == sig);
        ch_pins_are_bank: assert (uio_oe == protocol_chip.clu[0].u.out_dir[7:0] &&
                                  uio_out == (protocol_chip.clu[0].u.out_val[7:0] & protocol_chip.clu[0].u.out_dir[7:0]) &&
                                  uo_out[7:2] == (protocol_chip.clu[0].u.out_val[13:8] & protocol_chip.clu[0].u.out_dir[13:8]));
`ifndef NOINV
        // helper: the registered cluster compare agrees with the command once the command is in (the host port holds
        // clu from the command's last bit to the end of the transaction)
        if (h_wr || h_pop) inv_clu_settled: assert (protocol_chip.clu_ok_r == clu_ok && protocol_chip.clu[0].sel_r == (h_clu == 6'd0));
`endif
    end
    always @(posedge clk) if (!f_init) begin
        cov_sig_written: cover (sig == 16'hA55A);
        cov_engine_started: cover (runs != {NENG{1'b0}});
    end
endmodule

bind protocol_chip chip_props #(.NENG(NENG), .NCLUSTER(NCLUSTER)) cprops (.*);

module chip_top #(parameter NENG = 4, parameter SER0 = 1) (
    input wire [7:0] ui_in,
    input wire [7:0] uio_in,
    input wire       clk,
    input wire       rst_n,
    input wire       rx_fall
);
    wire [7:0] uo_out, uio_out, uio_oe;
    wire       rx_pad;
    protocol_chip #(.NENG(NENG), .NCLUSTER(1), .TXDEPTH0(64), .SER0(SER0), .CRC(0)) dut (
        .ui_in(ui_in), .uo_out(uo_out), .uio_in(uio_in), .uio_out(uio_out), .uio_oe(uio_oe), .ena(1'b1),
        .clk(clk), .rst_n(rst_n), .rx_pad(rx_pad), .rx_fall(rx_fall));
endmodule
