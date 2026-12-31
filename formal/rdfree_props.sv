// A host read changes nothing but what the register map says it does (two-copy proof on the cluster, src/cluster.v
// unedited, the power-on clear in force, 4 engines, engine 0 with the serialiser, receiver and 64-word buffer).
//
// Two whole clusters, a and b, start in the same state (any state at all, every flip-flop and memory word equal) and
// get the same pins, reset and receive samples. They differ in what the host port presents:
//   - on a clock with a write strobe, or with a pop strobe at one of the three registers whose read is documented to
//     take a word (0x27 RXFIFO; 0x37 RXDATA; 0x26, which reads the buffer in receive or capture mode), both copies
//     get the same strobe, engine number, register and data;
//   - on every other clock everything on the host bus is free and different: a has any pop strobe at any other
//     register of any engine, b has another or none; the engine number, register and data lines are anything.
//
//   RD1 rd_state  every flip-flop and memory word of every engine, the flags, IRQEN and the clear's count stay equal
//                 for ever: a completed host read of any register but those three leaves the cluster exactly as it
//                 would have been without the read, and an idle bus's contents do not matter
//   RD2 rd_pins   the pin bank's levels and directions are equal (no read moves a pin)
// (The host port's `rd` strobe, which fetches a word to send, is not wired to the cluster at all: chip.v.)
`default_nettype none

`define EQ(p) (a.eng_slot[g].p == b.eng_slot[g].p)

module rdfree_top #(
    parameter NENG     = 4,
    parameter TXDEPTH0 = 64,
    parameter SER0     = 1,
    parameter CRC      = 1
) (
    input wire        clk,
    input wire        rst_n,
    input wire        a_wr, a_pop, b_wr, b_pop,
    input wire [2:0]  a_eng, b_eng,
    input wire [5:0]  a_addr, b_addr,
    input wire [15:0] a_wdata, b_wdata,
    input wire [31:0] pins_in,
    input wire        rx_fall, rx_rise
);
    wire [15:0] a_rdata, b_rdata;
    wire [31:0] a_out_val, a_out_dir, b_out_val, b_out_dir;
    wire        a_irq, b_irq;
    wire [4:0]  a_rx_pin, b_rx_pin;
    cluster #(.NENG(NENG), .NSLOT(8), .NPIN(32), .TXDEPTH0(TXDEPTH0), .SER0(SER0), .CRC(CRC)) a (
        .clk(clk), .rst_n(rst_n), .wr(a_wr), .pop(a_pop), .eng(a_eng), .addr(a_addr), .wdata(a_wdata), .rdata(a_rdata),
        .pins_in(pins_in), .out_val(a_out_val), .out_dir(a_out_dir), .irq(a_irq), .rx_pin(a_rx_pin),
        .rx_fall(rx_fall), .rx_rise(rx_rise));
    cluster #(.NENG(NENG), .NSLOT(8), .NPIN(32), .TXDEPTH0(TXDEPTH0), .SER0(SER0), .CRC(CRC)) b (
        .clk(clk), .rst_n(rst_n), .wr(b_wr), .pop(b_pop), .eng(b_eng), .addr(b_addr), .wdata(b_wdata), .rdata(b_rdata),
        .pins_in(pins_in), .out_val(b_out_val), .out_dir(b_out_dir), .irq(b_irq), .rx_pin(b_rx_pin),
        .rx_fall(rx_fall), .rx_rise(rx_rise));

    reg f_init = 1'b1;
    always @(posedge clk) f_init <= 1'b0;

    // a read that is documented to take a word
    wire a_take = a_pop && (a_addr == 6'h27 || a_addr == 6'h37 || a_addr == 6'h26);
    wire b_take = b_pop && (b_addr == 6'h27 || b_addr == 6'h37 || b_addr == 6'h26);
    always @(*) begin
        same_writes: assume (a_wr == b_wr && (!a_wr || (a_eng == b_eng && a_addr == b_addr && a_wdata == b_wdata)));
        same_takes:  assume (a_take == b_take && (!a_take || (a_eng == b_eng && a_addr == b_addr)));
        // a write and a pop never come on one clock (the host port: hp/HS2), so a write's clock has the same pop line
        same_pop_on_write: assume (!a_wr || a_pop == b_pop);
    end

    wire [NENG-1:0] eq_g;
    genvar g, i;
    generate for (g = 0; g < NENG; g = g + 1) begin : q
        localparam HAS_SER = (g == 0 && SER0) ? 1 : 0;
        localparam TXD     = (g == 0) ? TXDEPTH0 : 4;
        localparam BIGTX   = (TXD >= 64) ? 1 : 0;
        wire eq_slot = `EQ(run) && `EQ(r_clkdiv) && `EQ(r_start) && `EQ(r_fault) && `EQ(r_wrap) && `EQ(r_outcfg) &&
                       `EQ(r_misc) && `EQ(r_incfg) && `EQ(r_txsrc) && `EQ(r_paddr) && `EQ(p_half) && `EQ(p_hi) &&
                       `EQ(r_crcpoly) && `EQ(r_crcinit) && `EQ(r_sercfg) && `EQ(r_serdiv) && `EQ(r_rxcfg) && `EQ(r_rxgap);
        wire eq_eng  = `EQ(e.pc) && `EQ(e.x) && `EQ(e.y) && `EQ(e.osr) && `EQ(e.osr_count) && `EQ(e.isr) &&
                       `EQ(e.isr_count) && `EQ(e.delay) && `EQ(e.sw) && `EQ(e.sw_run) && `EQ(e.oval) && `EQ(e.dir_q) &&
                       `EQ(e.div) && `EQ(e.fwait) && `EQ(e.err) && `EQ(e.rx_rd) && `EQ(e.rx_wr) && `EQ(e.rx_cnt) &&
                       `EQ(e.rxm[0]) && `EQ(e.rxm[1]) && `EQ(e.rxm[2]) && `EQ(e.rxm[3]) &&
                       `EQ(e.tx_rd) && `EQ(e.tx_wr) && `EQ(e.tx_cnt) && `EQ(e.imem.q) &&
                       `EQ(e.sync1) &&
                       `EQ(e.sync2);
        wire [63:0] eq_prog_w;
            for (i = 0; i < 64; i = i + 1) begin : pw
                assign eq_prog_w[i] = `EQ(e.imem.mem[i]);
            end
        wire eq_prog = &eq_prog_w;

        wire eq_crc, eq_ser, eq_rx, eq_tx;
            if (CRC) begin : c1 assign eq_crc = `EQ(e.with_crc.u_crc.crc); end
            else     begin : c0 assign eq_crc = 1'b1; end
            if (HAS_SER) begin : s1
                assign eq_ser = `EQ(e.with_ser.u_ser.busy) && `EQ(e.with_ser.u_ser.under) && `EQ(e.with_ser.u_ser.phase) &&
                                `EQ(e.with_ser.u_ser.words) && `EQ(e.with_ser.u_ser.sh) && `EQ(e.with_ser.u_ser.divc) &&
                                `EQ(e.with_ser.u_ser.bitn) && `EQ(e.with_ser.u_ser.half) && `EQ(e.with_ser.u_ser.wskip) &&
                                `EQ(e.with_ser.u_ser.skip) && `EQ(e.with_ser.u_ser.pre);
            end else begin : s0 assign eq_ser = 1'b1; end
            if (HAS_SER && BIGTX) begin : r1
                assign eq_rx = `EQ(e.with_rx.u_rx.mode) && `EQ(e.with_rx.u_rx.refused) && `EQ(e.with_rx.u_rx.f1) &&
                               `EQ(e.with_rx.u_rx.f2) && `EQ(e.with_rx.u_rx.r1) && `EQ(e.with_rx.u_rx.r2) &&
                               `EQ(e.with_rx.u_rx.armed) && `EQ(e.with_rx.u_rx.lv) && `EQ(e.with_rx.u_rx.last) &&
                               `EQ(e.with_rx.u_rx.st) && `EQ(e.with_rx.u_rx.gap) && `EQ(e.with_rx.u_rx.sh) &&
                               `EQ(e.with_rx.u_rx.run) && `EQ(e.with_rx.u_rx.bits) && `EQ(e.with_rx.u_rx.words) &&
                               `EQ(e.with_rx.u_rx.left) && `EQ(e.with_rx.u_rx.ready) && `EQ(e.with_rx.u_rx.over);
            end else begin : r0 assign eq_rx = 1'b1; end
            if (BIGTX) begin : t1
                wire [TXD/32-1:0] wc;                // in 32-word groups (one 1024-wide vector is too deep for the tool)
                genvar j;
    `ifndef MEMCUT
                for (j = 0; j < TXD / 32; j = j + 1) begin : tc
                    wire [31:0] w;
                    for (i = 0; i < 32; i = i + 1) begin : tw
                        assign w[i] = `EQ(e.tx_mem.txmem.mem[32*j + i]);
                    end
                    assign wc[j] = &w;
                end
    `endif
    `ifdef MEMCUT
                // The 1024-word build: the buffer memory's read output is cut free in both copies and assumed equal;
                // in return its port (write, read, address, data in) is proved equal on every clock (iso_mem_port).
                // One memory with the same starting contents given the same port activity returns the same words.
                wire eq_mem = 1'b1;
                always @(*) begin
                    cut_same_read_word: assume (`EQ(e.tx_mem.txmem.rdata));
                    iso_mem_port: assert (`EQ(e.tx_mem.txmem.we) && `EQ(e.tx_mem.txmem.re) &&
                                          (!(a.eng_slot[g].e.tx_mem.txmem.we || a.eng_slot[g].e.tx_mem.txmem.re) || `EQ(e.tx_mem.txmem.addr)) &&
                                          (!a.eng_slot[g].e.tx_mem.txmem.we || `EQ(e.tx_mem.txmem.wdata)));
                end
    `else
                wire eq_mem = (&wc) && `EQ(e.tx_mem.txmem.q);
    `endif
                assign eq_tx = eq_mem && `EQ(e.tx_mem.tx_hv) && `EQ(e.tx_mem.rd_last) &&
                               `EQ(e.tx_mem.hold) && `EQ(e.tx_mem.rb_rd) && `EQ(e.tx_mem.rb_wr) && `EQ(e.tx_mem.rb_cnt) &&
                               `EQ(e.tx_mem.rb_hv) && `EQ(e.tx_mem.rbd_last) && `EQ(e.tx_mem.rbhold) &&
                               `EQ(e.tx_mem.hw_v) && `EQ(e.tx_mem.hw_d);
            end else begin : t0
                wire [TXD-1:0] w;
                for (i = 0; i < TXD; i = i + 1) begin : tw
                    assign w[i] = `EQ(e.tx_ff.txm[i]);
                end
                assign eq_tx = &w;
            end
        assign eq_g[g] = eq_slot && eq_eng && eq_prog && eq_crc && eq_ser && eq_rx && eq_tx;
    end endgenerate
    wire eq_all = (&eq_g) && a.clr_cnt == b.clr_cnt && a.flags == b.flags && a.irqen == b.irqen;

    always @(*) if (f_init) same_cluster_at_start: assume (eq_all);
    always @(*) begin
        rd_state: assert (eq_all);
        rd_pins:  assert (a_out_val == b_out_val && a_out_dir == b_out_dir);
    end
    always @(posedge clk) if (!f_init) begin
        cov_read_elsewhere: cover ($past(a_pop && !b_pop && a_addr == 6'h28 && a.eng_slot[1].e.rx_cnt != 3'd0));
        cov_idle_bus_differs: cover ($past(!a_wr && a_eng != b_eng && a_addr != b_addr && a_wdata != b_wdata));
    end
endmodule
