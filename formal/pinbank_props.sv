// Properties for the pin bank and the register decode in src/cluster.v, attached with bind (the source is not edited).
//
// The engines themselves are cut out of this proof: each engine's outputs (the levels and directions it wants on the
// 32 pin numbers, its FIFO levels, its status) are left completely free, so the pin mux is proved for EVERY
// combination of engine outputs, not only the ones a real program can produce. The cluster's own flip-flops (the
// setting registers of each slot) are the real ones.
//
//   PB1  the lowest engine driving a pin wins: for every pin, the bank drives it if any engine does, and the level is
//        that of the lowest-numbered engine driving it (0 if none does).
//   PB2  IRQ is high exactly when some slot has something for the host.
//   PB3  a slot past the last populated engine reads 0.
//   WI1  a write changes only the addressed register: a setting register of slot g changes only on the clock after a
//        write strobe with engine number g and that register's own address (and then it holds the written bits).
//   WI2  the strobes into engine g (program-word write, TX push, RX pop, receive-buffer pop, mode change, receiver arm)
//        fire only for engine number g and their own addresses; program words only while that engine is stopped.
//        (The receive-buffer pop strobe also pulses on engines 1 up when the host reads address 0x37 there; those
//        engines have no receive buffer and ignore it.)

`default_nettype none

module pinbank_props #(parameter NENG = 3, parameter NPIN = 32, parameter SER0 = 1, parameter CRC = 1) (
    input wire            clk,
    input wire            rst_n,
    input wire            wr,
    input wire            pop,
    input wire [2:0]      eng,
    input wire [5:0]      addr,
    input wire [15:0]     wdata,
    input wire [15:0]     rdata,
    input wire [NPIN-1:0] out_val,
    input wire [NPIN-1:0] out_dir,
    input wire            irq,
    input wire [NPIN-1:0] e_out_val [0:NENG-1],
    input wire [NPIN-1:0] e_out_dir [0:NENG-1],
    input wire            slot_rx [0:NENG-1]
);
    reg f_init = 1'b1;
    reg f_ok = 1'b0;
    always @(posedge clk) begin
        f_init <= 1'b0;
        if (f_init) assume (!rst_n);
        if (!rst_n) f_ok <= 1'b1;
    end

    // ---- the pin mux, written the plain way: for each pin, walk up from engine 0 and stop at the first driver
    reg [NPIN-1:0] s_dir, s_val;
    reg [NENG-1:0] s_runs;             // every slot's RUN bit, as 0x3F reads
    reg            s_irq, found;
    integer i, m;
    always @(*) begin
        s_dir = {NPIN{1'b0}}; s_val = {NPIN{1'b0}}; s_irq = 1'b0;
        for (i = 0; i < NPIN; i = i + 1) begin
            found = 1'b0;
            for (m = 0; m < NENG; m = m + 1)
                if (!found && e_out_dir[m][i]) begin found = 1'b1; s_val[i] = e_out_val[m][i]; end
            s_dir[i] = found;
        end
        s_irq = |(cluster.flags & cluster.irqen[7:0]);                  // an enabled flag raises IRQ too
        for (m = 0; m < NENG; m = m + 1) s_irq = s_irq | slot_rx[m];
    end
    always @(posedge clk) begin
        pb1_lowest_engine_wins: assert (out_dir == s_dir && out_val == s_val);
        pb2_irq: assert (irq == s_irq);
        // the three cluster-wide registers (FLAGS, IRQEN, RUN) answer to any engine number
        if ({1'b0, eng} >= NENG && addr < 6'h3D) pb3_empty_slot_reads_0: assert (rdata == 16'd0);
        if (addr == 6'h3D) rd_flags: assert (rdata == {8'd0, cluster.flags});
        if (addr == 6'h3E) rd_irqen: assert (rdata == cluster.irqen);
        if (addr == 6'h3F) rd_runs:  assert (rdata[15:NENG] == 0 && rdata[NENG-1:0] == s_runs);
        cov_contend: cover (e_out_dir[0][3] && e_out_dir[2][3] && e_out_val[0][3] != e_out_val[2][3] && out_val[3]);
    end

    // ---- writes
    reg        p_wr;
    reg        p_live = 1'b0;
    reg [2:0]  p_eng;
    reg [5:0]  p_addr;
    reg [15:0] p_wdata;
    reg        p_clr;                  // the power-on clear was running on the last clock
    integer q;
    always @(*) for (q = 0; q < NENG; q = q + 1) s_runs[q] = cluster.slot_run[q];
    // IRQEN (0x3E, any engine number): only its own write, the whole word
    always @(posedge clk) if (p_live) begin
        if (cluster.irqen != $past(cluster.irqen)) wi1_irqen_only_when_addressed: assert (p_wr && p_addr == 6'h3E);
        if (p_wr && p_addr == 6'h3E) wi1_irqen_takes_value: assert (cluster.irqen == p_wdata);
    end
    always @(posedge clk) begin
        p_clr <= cluster.clearing;
        p_wr <= wr; p_eng <= eng; p_addr <= addr; p_wdata <= wdata; p_live <= rst_n && f_ok;
    end

    genvar g;
    generate for (g = 0; g < NENG; g = g + 1) begin : slot
        localparam HAS_SER = (g == 0 && SER0) ? 1 : 0;
        wire hit = p_wr && p_eng == g;      // the last clock was a write to this slot
        // one setting register: it moved only if the last clock wrote its address, and it then holds the written bits
`define WI(NAME, SIG, ADR, VAL, CAN) \
        always @(posedge clk) if (p_live) begin \
            if (SIG != $past(SIG)) NAME``_only_when_addressed: assert (hit && p_addr == ADR && CAN); \
            if (hit && p_addr == ADR && CAN) NAME``_takes_value: assert (SIG == VAL); \
        end
        // v1.0 register map. RUN has two ways in (its own 0x20, and its bit of the group RUN 0x3F from any engine
        // number) and is refused during the power-on clear; PADDR / PDATA have their own rules below.
        always @(posedge clk) if (p_live) begin
            if (eng_slot[g].run != $past(eng_slot[g].run))
                wi1_run_only_when_addressed: assert (!p_clr && ((hit && p_addr == 6'h20) || (p_wr && p_addr == 6'h3F)));
            if (!p_clr && hit && p_addr == 6'h20)   wi1_run_takes_value:       assert (eng_slot[g].run == p_wdata[0]);
            if (!p_clr && p_wr && p_addr == 6'h3F)  wi1_run_takes_group_value: assert (eng_slot[g].run == p_wdata[g]);
            if (p_clr)                              wi1_run_refused_in_clear:  assert (!eng_slot[g].run);
            // PADDR: a PADDR write, a completed PDATA word (stopped, low half), or the clear's stepping
            if (eng_slot[g].r_paddr != $past(eng_slot[g].r_paddr))
                wi1_paddr_only_when_addressed: assert (p_clr || (hit && p_addr == 6'h00) ||
                                                       (hit && p_addr == 6'h01 && !$past(eng_slot[g].run) && $past(eng_slot[g].p_half)));
            if (!p_clr && hit && p_addr == 6'h00) wi1_paddr_takes_value: assert (eng_slot[g].r_paddr == p_wdata[5:0] && !eng_slot[g].p_half);
            if (!p_clr && hit && p_addr == 6'h01 && !$past(eng_slot[g].run) && $past(eng_slot[g].p_half))
                wi1_paddr_steps: assert (eng_slot[g].r_paddr == $past(eng_slot[g].r_paddr) + 6'd1 && !eng_slot[g].p_half);
            // the half-word order and the high half: only a PADDR write or a PDATA write to a stopped engine
            if (eng_slot[g].p_half != $past(eng_slot[g].p_half))
                wi1_half_only_when_addressed: assert ((hit && p_addr == 6'h00) || (!p_clr && hit && p_addr == 6'h01 && !$past(eng_slot[g].run)));
            if (eng_slot[g].p_hi != $past(eng_slot[g].p_hi))
                wi1_phi_only_when_addressed: assert (!p_clr && hit && p_addr == 6'h01 && !$past(eng_slot[g].run) && !$past(eng_slot[g].p_half)
                                                     && eng_slot[g].p_hi == p_wdata);
        end
        `WI(wi1_start,   eng_slot[g].r_start,          6'h02, p_wdata[7:0],   1)
        `WI(wi1_fault,   eng_slot[g].r_fault,          6'h03, p_wdata[7:0],   1)
        `WI(wi1_txsrc,   eng_slot[g].r_txsrc,          6'h0B, p_wdata[3:0],   1)
        `WI(wi1_clkdiv,  eng_slot[g].r_clkdiv,         6'h21, p_wdata,        1)
        `WI(wi1_wrap,    eng_slot[g].r_wrap,           6'h22, p_wdata,        1)
        `WI(wi1_outcfg,  eng_slot[g].r_outcfg,         6'h23, p_wdata[14:0],  1)
        `WI(wi1_misc,    eng_slot[g].r_misc,           6'h24, p_wdata[13:0],  1)
        `WI(wi1_incfg,   eng_slot[g].r_incfg,          6'h25, p_wdata[9:0],   1)
        `WI(wi1_sercfg,  eng_slot[g].r_sercfg,         6'h2B, ({p_wdata[12:9], 2'b00, p_wdata[6:0]}), HAS_SER)
        `WI(wi1_serdiv,  eng_slot[g].r_serdiv,         6'h2C, p_wdata,        HAS_SER)
        `WI(wi1_crcp_lo, eng_slot[g].r_crcpoly[15:0],  6'h2D, p_wdata,        CRC)
        `WI(wi1_crcp_hi, eng_slot[g].r_crcpoly[31:16], 6'h2E, p_wdata,        CRC)
        `WI(wi1_crci_lo, eng_slot[g].r_crcinit[15:0],  6'h2F, p_wdata,        CRC)
        `WI(wi1_crci_hi, eng_slot[g].r_crcinit[31:16], 6'h30, p_wdata,        CRC)
        `WI(wi1_rxcfg,   eng_slot[g].r_rxcfg,          6'h34, p_wdata[6:0],   HAS_SER)
        `WI(wi1_rxgap,   eng_slot[g].r_rxgap,          6'h35, p_wdata,        HAS_SER)
        // the strobes into this slot's engine
        wire here_w = wr  && eng == g;
        wire here_p = pop && eng == g;
        always @(posedge clk) if (f_ok) begin
            // a program word is written by the power-on clear, or by the low half of a PDATA pair to a stopped
            // engine, at PADDR; with the FIFO patch on, the TX push and RX pop come from the patch, not the host
            if (eng_slot[g].e.imem_we)   wi2_program_write: assert (cluster.clearing ||
                                                                    (here_w && addr == 6'h01 && !eng_slot[g].run && eng_slot[g].p_half
                                                                     && eng_slot[g].e.imem_addr == eng_slot[g].r_paddr
                                                                     && eng_slot[g].e.imem_wdata == {eng_slot[g].p_hi, wdata}));
            if (eng_slot[g].e.host_push) wi2_tx_push:       assert (eng_slot[g].r_txsrc[3] ? cluster.mv[g] : (here_w && addr == 6'h26));
            if (eng_slot[g].e.host_pop)  wi2_rx_pop:        assert (cluster.is_src[g] ? cluster.taken[g] : (here_p && addr == 6'h27));
            if (eng_slot[g].e.host_bpop) wi2_buffer_pop:    assert (here_p && (addr == 6'h26 || addr == 6'h37));
            if (eng_slot[g].e.err_clr != 3'd0) wi2_err_clear: assert (here_w && addr == 6'h0A && eng_slot[g].e.err_clr == wdata[2:0]);
            if (eng_slot[g].e.mode_wr)   wi2_mode_change:   assert (here_w && addr == 6'h2B && wdata[15:13] == 3'b101 && HAS_SER);
            if (eng_slot[g].e.rx_arm)    wi2_arm:           assert (here_w && addr == 6'h34 && wdata[7] && HAS_SER);
        end
        // RD (new for v1.0): a read returns the stored value. For every setting register of this slot, the word on
        // rdata while the host addresses it is the register, in the documented bit positions, zeros above.
        wire rsel = (eng == g);
`define RD(NAME, ADR, VAL) if (rsel && addr == ADR) NAME: assert (rdata == (VAL));
        always @(*) if (f_ok) begin
            `RD(rd_paddr,   6'h00, {10'd0, eng_slot[g].r_paddr})
            `RD(rd_start,   6'h02, {8'd0, eng_slot[g].r_start})
            `RD(rd_fault,   6'h03, {8'd0, eng_slot[g].r_fault})
            `RD(rd_txsrc,   6'h0B, {12'd0, eng_slot[g].r_txsrc})
            `RD(rd_run,     6'h20, {15'd0, eng_slot[g].run})
            `RD(rd_clkdiv,  6'h21, eng_slot[g].r_clkdiv)
            `RD(rd_wrap,    6'h22, eng_slot[g].r_wrap)
            `RD(rd_outcfg,  6'h23, {1'b0, eng_slot[g].r_outcfg})
            `RD(rd_misc,    6'h24, {2'b0, eng_slot[g].r_misc})
            `RD(rd_incfg,   6'h25, {6'd0, eng_slot[g].r_incfg})
            `RD(rd_sercfg,  6'h2B, HAS_SER ? {3'd0, eng_slot[g].r_sercfg[12:9], eng_slot[g].e.mode, eng_slot[g].r_sercfg[6:0]} : 16'd0)
            `RD(rd_serdiv,  6'h2C, HAS_SER ? eng_slot[g].r_serdiv : 16'd0)
            `RD(rd_crcp_lo, 6'h2D, eng_slot[g].r_crcpoly[15:0])
            `RD(rd_crcp_hi, 6'h2E, eng_slot[g].r_crcpoly[31:16])
            `RD(rd_crci_lo, 6'h2F, eng_slot[g].r_crcinit[15:0])
            `RD(rd_crci_hi, 6'h30, eng_slot[g].r_crcinit[31:16])
            `RD(rd_rxcfg,   6'h34, HAS_SER ? {9'd0, eng_slot[g].r_rxcfg} : 16'd0)
            `RD(rd_rxgap,   6'h35, HAS_SER ? eng_slot[g].r_rxgap : 16'd0)
        end
        always @(posedge clk) if (p_live && g == NENG - 1)
            cov_write: cover (hit && p_addr == 6'h21 && eng_slot[g].r_clkdiv == 16'h1234);
    end endgenerate
endmodule

bind cluster pinbank_props #(.NENG(NENG), .NPIN(NPIN), .SER0(SER0), .CRC(CRC)) props (.*);

// the top for the proof: one cluster as taped out (4 engines of 8 slots, engine 0 with the 1024-word buffer)
module pinbank_top #(parameter CRC = 0, parameter TXDEPTH0 = 1024) (
    input wire        clk,
    input wire        rst_n,
    input wire        wr,
    input wire        pop,
    input wire [2:0]  eng,
    input wire [5:0]  addr,
    input wire [15:0] wdata,
    input wire [31:0] pins_in,
    input wire        rx_fall,
    input wire        rx_rise
);
    wire [15:0] rdata;
    wire [31:0] out_val, out_dir;
    wire        irq;
    wire [4:0]  rx_pin;
    cluster #(.NENG(4), .NSLOT(8), .NPIN(32), .TXDEPTH0(TXDEPTH0), .SER0(1), .CRC(CRC)) dut (.*);
endmodule
