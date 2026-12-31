// Engine isolation on the v1.0 cluster (src/cluster.v, unedited, the power-on clear in force): a two-copy proof.
//
// Two whole clusters, a and b, side by side. Engine E is "the same engine" in both: at the first clock every bit of
// E's slot (its setting registers, its engine, its program store, FIFOs, CRC unit, serialiser and receiver) is equal
// in a and b. Everything else is free and DIFFERENT in the two copies: the other engines' programs, registers and
// state, and every host write that is not addressed to E. The first clock is ANY state (not only reset), so the
// result covers every state the chip can be in and more.
//
// What is proved (for ever, by induction; see iso.sby):
//   ISO-S  iso_state     every bit of E's slot stays equal in a and b            (the invariant the rest hang on)
//   ISO-T  iso_timing    E's RUN, pc, delay counter, clock divider, tick and stall are equal on every clock
//   ISO-P  iso_pins      the levels and directions E asks for (its out_val / out_dir, 32 pins) are equal
//   ISO-F  iso_flagreq   the flag sets and clears E asks for are equal
//   ISO-R  iso_read      every host register of E reads the same word in a and b
//   ISO-D  iso_pads_*    on the pads: a pin E drives is an output in both copies, and carries E's level unless a
//                        lower-numbered engine drives the same pin (the documented rule: the lowest engine wins)
//
// The ways engines DO reach each other (docs/isa.md), each stated here as an assumption, so the result says
// exactly what is left out:
//   A1 host    the host's dealings with E are the same in a and b: writes and reads with engine number E (address
//              and data), and E's bit of a RUN (0x3F) write. Writes to other engines, the other bits of a group
//              RUN, IRQEN, and everything read from other engines are free and different.
//   A2 flags   FM is any fixed set of the 8 flags ("the flags E's program reads"). E executes no instruction that
//              reads a flag outside FM, and what the OTHER engines and the host's FLAGS writes ask of the flags in
//              FM is the same in a and b. The flags outside FM are free and different. (FM = 0: a program that
//              reads no flag is untouched by anything done to the flags. That the flags in FM stay equal is proved,
//              not assumed.)
//   A3 pins    PM is any fixed set of the 32 pins ("the pins E's program reads"). E executes no instruction that
//              reads a pin outside PM, and the levels on the pins in PM are the same in a and b. The other pins are
//              free and different: whatever other engines drive there, E cannot tell. Engine 0 also has the same
//              receive samples (rx_fall, rx_rise: the pad RXCFG names).
//   A4 patch   E's own TXSRC patch is off, and no engine names E as its patch source. (With either on, E's FIFOs are
//              fed or drained by another engine: that is what the patch is for.)
//   The chip's reset is the same in both.
// Not covered here: the shared IRQ line (an OR of every engine's request), and E's level on a pin that a
// lower-numbered engine also drives (ISO-D says so in terms).
`default_nettype none

`define EQ(p) (a.eng_slot[E].p == b.eng_slot[E].p)

module iso_top #(
    parameter NENG     = 4,
    parameter E        = 1,             // the engine under test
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
    input wire [31:0] a_pins_in, b_pins_in,
    input wire        a_rx_fall, a_rx_rise, b_rx_fall, b_rx_rise,
    input wire [31:0] PM,               // the pins E's program reads (any fixed set)
    input wire [7:0]  FM                // the flags E's program reads (any fixed set)
);
    wire [15:0] a_rdata, b_rdata;
    wire [31:0] a_out_val, a_out_dir, b_out_val, b_out_dir;
    wire        a_irq, b_irq;
    wire [4:0]  a_rx_pin, b_rx_pin;
    cluster #(.NENG(NENG), .NSLOT(8), .NPIN(32), .TXDEPTH0(TXDEPTH0), .SER0(SER0), .CRC(CRC)) a (
        .clk(clk), .rst_n(rst_n), .wr(a_wr), .pop(a_pop), .eng(a_eng), .addr(a_addr), .wdata(a_wdata), .rdata(a_rdata),
        .pins_in(a_pins_in), .out_val(a_out_val), .out_dir(a_out_dir), .irq(a_irq), .rx_pin(a_rx_pin),
        .rx_fall(a_rx_fall), .rx_rise(a_rx_rise));
    cluster #(.NENG(NENG), .NSLOT(8), .NPIN(32), .TXDEPTH0(TXDEPTH0), .SER0(SER0), .CRC(CRC)) b (
        .clk(clk), .rst_n(rst_n), .wr(b_wr), .pop(b_pop), .eng(b_eng), .addr(b_addr), .wdata(b_wdata), .rdata(b_rdata),
        .pins_in(b_pins_in), .out_val(b_out_val), .out_dir(b_out_dir), .irq(b_irq), .rx_pin(b_rx_pin),
        .rx_fall(b_rx_fall), .rx_rise(b_rx_rise));

    localparam HAS_SER = (E == 0 && SER0) ? 1 : 0;
    localparam TXD     = (E == 0) ? TXDEPTH0 : 4;
    localparam BIGTX   = (TXD >= 64) ? 1 : 0;

    reg f_init = 1'b1;
    always @(posedge clk) f_init <= 1'b0;
    always @(posedge clk) if (!f_init) begin
        pm_fixed: assume (PM == $past(PM));
        fm_fixed: assume (FM == $past(FM));
    end

    // ------------------------------------------------------------ the pins and flags one step of E reads
    function [31:0] rotl32(input [31:0] v, input [4:0] s);
        rotl32 = (v << s) | (v >> (6'd32 - {1'b0, s}));
    endfunction
    function [31:0] pins_read(input [31:0] instr, input [4:0] in_base, input [4:0] jmp_pin);
        reg [3:0]  op;
        reg [15:0] ar;
        reg [4:0]  n;
        begin
            op = instr[31:28]; ar = instr[15:0];
            n  = (ar[3:0] == 4'd0) ? 5'd16 : {1'b0, ar[3:0]};
            pins_read = 32'd0;
            if (op == 4'd0 && (ar[15:12] == 4'd6 || ar[15:12] == 4'd10)) pins_read = 32'd1 << jmp_pin;       // jmp pin / !pin
            if (op == 4'd1 && ar[13:11] == 3'd0) pins_read = 32'd1 << ar[4:0];                                // wait gpio
            if (op == 4'd1 && ar[13:11] == 3'd1) pins_read = 32'd1 << (in_base + ar[4:0]);                    // wait pin
            if (op == 4'd2 && ar[15:13] == 3'd0) pins_read = rotl32((32'd1 << n) - 32'd1, in_base);           // in pins, n
            if (op == 4'd5 && ar[3:0] == 4'd0)   pins_read = rotl32(32'h0000FFFF, in_base);                   // mov ..., pins
        end
    endfunction
    function [7:0] flags_read(input [31:0] instr);
        reg [3:0]  op;
        reg [15:0] ar;
        begin
            op = instr[31:28]; ar = instr[15:0];
            flags_read = 8'd0;
            if (op == 4'd0 && (ar[15:12] == 4'd8 || ar[15:12] == 4'd9)) flags_read = 8'd1 << ar[10:8];        // jmp flag / !flag
            if (op == 4'd1 && ar[13:11] == 3'd2) flags_read = 8'd1 << ar[2:0];                                // wait flag
            if (op == 4'd5 && ar[3:0] == 4'd8)   flags_read = 8'hFF;                                          // mov ..., flags
            if (op == 4'd12 && ar[15:14] == 2'd2) flags_read = 8'd1 << ar[2:0];                               // flag set-and-wait
        end
    endfunction
    // E executes an instruction this clock (running, on a tick, no delay left)
    wire a_ex = rst_n && a.eng_slot[E].run && a.eng_slot[E].e.tick && a.eng_slot[E].e.delay == 8'd0;
    wire b_ex = rst_n && b.eng_slot[E].run && b.eng_slot[E].e.tick && b.eng_slot[E].e.delay == 8'd0;
    wire [31:0] a_pr = pins_read(a.eng_slot[E].e.instr, a.eng_slot[E].r_incfg[4:0], a.eng_slot[E].r_incfg[9:5]);
    wire [31:0] b_pr = pins_read(b.eng_slot[E].e.instr, b.eng_slot[E].r_incfg[4:0], b.eng_slot[E].r_incfg[9:5]);
    wire [7:0]  a_fr = flags_read(a.eng_slot[E].e.instr);
    wire [7:0]  b_fr = flags_read(b.eng_slot[E].e.instr);

    // what the others (every engine but E, and the host's FLAGS write) ask of the flags this clock
    reg [7:0] a_oset, a_oclr, b_oset, b_oclr;
    reg [31:0] a_low, b_low;            // pins driven by an engine numbered below E
    integer k;
    always @(*) begin
        a_oset = (a_wr && a_addr == 6'h3D) ? a_wdata[7:0]  : 8'd0;
        a_oclr = (a_wr && a_addr == 6'h3D) ? a_wdata[15:8] : 8'd0;
        b_oset = (b_wr && b_addr == 6'h3D) ? b_wdata[7:0]  : 8'd0;
        b_oclr = (b_wr && b_addr == 6'h3D) ? b_wdata[15:8] : 8'd0;
        a_low = 32'd0; b_low = 32'd0;
        for (k = 0; k < NENG; k = k + 1) begin
            if (k != E) begin
                a_oset = a_oset | a.e_fset[k]; a_oclr = a_oclr | a.e_fclr[k];
                b_oset = b_oset | b.e_fset[k]; b_oclr = b_oclr | b.e_fclr[k];
            end
            if (k < E) begin a_low = a_low | a.e_out_dir[k]; b_low = b_low | b.e_out_dir[k]; end
        end
    end

    // ------------------------------------------------------------ assumptions A1-A4
    wire a_ws = a_wr && a_eng == E, b_ws = b_wr && b_eng == E;
    wire a_ps = a_pop && a_eng == E, b_ps = b_pop && b_eng == E;
    wire a_rw = a_wr && a_addr == 6'h3F, b_rw = b_wr && b_addr == 6'h3F;
    always @(*) begin
        a1_same_writes_to_e: assume (a_ws == b_ws && (!a_ws || (a_addr == b_addr && a_wdata == b_wdata)));
        a1_same_reads_of_e:  assume (a_ps == b_ps && (!a_ps || a_addr == b_addr));
        a1_same_run_bit:     assume (a_rw == b_rw && (!a_rw || a_wdata[E] == b_wdata[E]));
`ifndef NOA2
        a2_reads_in_fm:      assume ((!a_ex || (a_fr & ~FM) == 8'd0) && (!b_ex || (b_fr & ~FM) == 8'd0));
        a2_others_same_fm:   assume (((a_oset ^ b_oset) & FM) == 8'd0 && ((a_oclr ^ b_oclr) & FM) == 8'd0);
`endif
`ifndef NOA3
        a3_reads_in_pm:      assume ((!a_ex || (a_pr & ~PM) == 32'd0) && (!b_ex || (b_pr & ~PM) == 32'd0));
        a3_same_pins_pm:     assume (((a_pins_in ^ b_pins_in) & PM) == 32'd0);
        if (E == 0) a3_same_rx_samples: assume (a_rx_fall == b_rx_fall && a_rx_rise == b_rx_rise);
`endif
`ifndef NOA4
        a4_patch_off:        assume (!a.eng_slot[E].r_txsrc[3] && !b.eng_slot[E].r_txsrc[3]);
        a4_not_a_source:     assume (!a.is_src[E] && !b.is_src[E]);
`endif
    end

    // ------------------------------------------------------------ E's state, bit for bit
    wire eq_slot = `EQ(run) && `EQ(r_clkdiv) && `EQ(r_start) && `EQ(r_fault) && `EQ(r_wrap) && `EQ(r_outcfg) &&
                   `EQ(r_misc) && `EQ(r_incfg) && `EQ(r_txsrc) && `EQ(r_paddr) && `EQ(p_half) && `EQ(p_hi) &&
                   `EQ(r_crcpoly) && `EQ(r_crcinit) && `EQ(r_sercfg) && `EQ(r_serdiv) && `EQ(r_rxcfg) && `EQ(r_rxgap);
    wire eq_eng  = `EQ(e.pc) && `EQ(e.x) && `EQ(e.y) && `EQ(e.osr) && `EQ(e.osr_count) && `EQ(e.isr) &&
                   `EQ(e.isr_count) && `EQ(e.delay) && `EQ(e.sw) && `EQ(e.sw_run) && `EQ(e.oval) && `EQ(e.dir_q) &&
                   `EQ(e.div) && `EQ(e.fwait) && `EQ(e.err) && `EQ(e.rx_rd) && `EQ(e.rx_wr) && `EQ(e.rx_cnt) &&
                   `EQ(e.rxm[0]) && `EQ(e.rxm[1]) && `EQ(e.rxm[2]) && `EQ(e.rxm[3]) &&
                   `EQ(e.tx_rd) && `EQ(e.tx_wr) && `EQ(e.tx_cnt) && `EQ(e.imem.q) &&
                   ((a.eng_slot[E].e.sync1 ^ b.eng_slot[E].e.sync1) & PM) == 32'd0 &&       // the synchroniser: the pins E reads
                   ((a.eng_slot[E].e.sync2 ^ b.eng_slot[E].e.sync2) & PM) == 32'd0;
    wire [63:0] eq_prog_w;
    genvar i;
    generate
        for (i = 0; i < 64; i = i + 1) begin : pw
            assign eq_prog_w[i] = `EQ(e.imem.mem[i]);
        end
    endgenerate
    wire eq_prog = &eq_prog_w;

    wire eq_crc, eq_ser, eq_rx, eq_tx;
    generate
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
                                      (!(a.eng_slot[E].e.tx_mem.txmem.we || a.eng_slot[E].e.tx_mem.txmem.re) || `EQ(e.tx_mem.txmem.addr)) &&
                                      (!a.eng_slot[E].e.tx_mem.txmem.we || `EQ(e.tx_mem.txmem.wdata)));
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
    endgenerate
    // shared with the other engines, and proved equal where E can see it: the power-on clear's count (it follows the
    // chip's reset alone) and the flags in FM
    wire eq_shared = (a.clr_cnt == b.clr_cnt) && ((a.flags ^ b.flags) & FM) == 8'd0;
    wire eq_all = eq_slot && eq_eng && eq_prog && eq_crc && eq_ser && eq_rx && eq_tx && eq_shared;

    // the first clock: the same engine E in both copies (any state at all), everything else free
    always @(*) if (f_init) same_engine_at_start: assume (eq_all);

    // ------------------------------------------------------------ the properties
    always @(*) begin
`ifndef NOINV
        iso_state: assert (eq_all);
`endif
        iso_timing: assert (`EQ(run) && `EQ(e.pc) && `EQ(e.delay) && `EQ(e.div) && `EQ(e.tick) && a_ex == b_ex &&
                            (a_ex && a.eng_slot[E].e.stall) == (b_ex && b.eng_slot[E].e.stall));   // a stall: of an executed step
        iso_pins: assert (a.e_out_val[E] == b.e_out_val[E] && a.e_out_dir[E] == b.e_out_dir[E]);
        iso_flagreq: assert (a.e_fset[E] == b.e_fset[E] && a.e_fclr[E] == b.e_fclr[E]);
        if (a_addr == b_addr) iso_read: assert (a.slot_rdata[E] == b.slot_rdata[E]);
        // the pads: a pin E drives is an output; its level is E's unless a lower-numbered engine drives it too
        iso_pads_dir_a: assert ((a.e_out_dir[E] & ~a_out_dir) == 32'd0);
        iso_pads_dir_b: assert ((b.e_out_dir[E] & ~b_out_dir) == 32'd0);
        iso_pads_val_a: assert ((a.e_out_dir[E] & ~a_low & (a_out_val ^ a.e_out_val[E])) == 32'd0);
        iso_pads_val_b: assert ((b.e_out_dir[E] & ~b_low & (b_out_val ^ b.e_out_val[E])) == 32'd0);
    end

    // ------------------------------------------------------------ covers: the assumptions leave real room
    // E running and driving a pin, executing a flag wait on a flag in FM while another engine differs in RUN, the
    // flags differ outside FM and the pins differ outside PM
    localparam O = (E == 0) ? 1 : 0;               // another engine
    always @(posedge clk) if (!f_init) begin
        cov_e_runs_others_differ: cover (a_ex && a.e_out_dir[E] != 32'd0 && a.eng_slot[O].run != b.eng_slot[O].run &&
                                         a.flags != b.flags && a_pins_in != b_pins_in && a_out_dir != b_out_dir);
        cov_e_reads_flag: cover ($past(a_ex && a_fr != 8'd0 && !a.eng_slot[E].e.stall) && a.flags != b.flags);
        cov_e_reads_pin:  cover ($past(a_ex && a_pr != 32'd0) && a.eng_slot[E].e.sync2 != b.eng_slot[E].e.sync2);
        cov_e_started_by_group_run: cover ($past(a_rw && a_wdata != b_wdata && !a.eng_slot[E].run) && a.eng_slot[E].run);
    end
endmodule
