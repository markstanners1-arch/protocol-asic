`include "defs.svh"
// Safety rules of the v1.0 cluster (src/cluster.v), attached with bind:
// the source is not edited. Every engine's program store starts with free contents (any program), and every host
// bus input is free on every clock (any register written at any moment, faster than the SPI port could).
//
//   R4  program writes (PDATA) have no effect while the engine runs:
//       R4a the program store's write strobe is only ever on while the engine is stopped
//       R4b after a program write the engine stays stopped at least one more clock (so it starts from a fresh read)
//       R4c while the engine runs, no word of its program store changes (any address of the solver's choosing)
//       R4d a PDATA write while the engine runs changes nothing on the PDATA path (PADDR, the half-word order, the high half)
//   R6  the 8 flags:
//       R6a the flags follow the rule: new = (old & ~clears) | sets, from this clock's requests (every engine's and the
//           host's FLAGS write); the checker keeps its own copy and compares every clock
//       R6b a set beats a clear in the same clock
//       R6c a change is seen from the next clock: every engine reads the flags as they were at the start of the clock
//       R6d (FLAGSTOP) a stopped engine asks for no flag change ("stopping or starting an engine leaves them alone")
//       R6e (FLAGHOLD) the visible side: with every engine stopped and no host FLAGS write, the flags hold
//   R7  the power-on clear: from reset every program word (any engine, any address of the solver's
//       choosing) is 0 once the clear has passed it, until a PDATA write to it; RUN and PDATA are refused while it runs
//   X1  the FIFO patch never moves a word into a stopped engine (it waits in the source)
//   X2  ... and while it waits, the stopped destination's ERR bit 1 is set
//   X3  ERR bits are only ever cleared by the host's write of 1s to ERR (or the chip's reset): kept while stopped
// Assumptions: none on the inputs. In the R6 model tasks (r6_bmc, r6_prove) the engines' flag requests are cut free
// (any request pattern on any clock), so R6a-c cover every combination running engines could produce; there a
// stopped engine is assumed to ask for nothing (CUTQUIET), which R6d/R6e then test on the real engines.

`default_nettype none

module cluster_v1_props #(parameter NENG = 3) (
    input wire        clk,
    input wire        rst_n,
    input wire        wr,
    input wire [2:0]  eng,
    input wire [5:0]  addr,
    input wire [15:0] wdata
);
    reg f_init = 1'b1;
    always @(posedge clk) f_init <= 1'b0;
    always @(*) if (f_init) start_in_reset: assume (!rst_n);      // clock 0 is a reset clock

`ifdef R4
    wire [5:0] fa;                                  // any one program address, the same all run
    always @(posedge clk) if (!f_init) assume (fa == $past(fa));
    genvar g;
    generate for (g = 0; g < NENG; g = g + 1) begin : r4
        wire running = rst_n && eng_slot[g].run;    // the engine's rst_n
        wire we      = eng_slot[g].e.imem_we;
        always @(*) r4a_write_only_stopped: assert (!(we && running));
        always @(posedge clk) if (!f_init) begin
            if ($past(we) && rst_n) r4b_write_then_stopped: assert (!eng_slot[g].run);
            if ($past(running)) r4c_store_unchanged: assert (eng_slot[g].e.imem.mem[fa] == $past(eng_slot[g].e.imem.mem[fa]));
            if ($past(running && wr && eng == g && addr == 6'h01))
                r4d_pdata_ignored: assert ({eng_slot[g].r_paddr, eng_slot[g].p_half, eng_slot[g].p_hi} ==
                                           $past({eng_slot[g].r_paddr, eng_slot[g].p_half, eng_slot[g].p_hi}));
            cov4_pdata_while_running: cover ($past(running && wr && eng == g && addr == 6'h01 && eng_slot[g].p_half));
        end
    end endgenerate
`endif

`ifdef R6
    // this clock's requests as the spec has them: the host's FLAGS write (any engine number) and every RUNNING
    // engine's (a stopped engine executes nothing: "stopping or starting an engine leaves them alone")
    reg [7:0] s_all, c_all;
    integer k;
    always @(*) begin
        s_all = (wr && addr == 6'h3D) ? wdata[7:0]  : 8'd0;
        c_all = (wr && addr == 6'h3D) ? wdata[15:8] : 8'd0;
        for (k = 0; k < NENG; k = k + 1) begin
            s_all = s_all | (cluster.slot_run[k] ? cluster.e_fset[k] : 8'd0);
            c_all = c_all | (cluster.slot_run[k] ? cluster.e_fclr[k] : 8'd0);
        end
    end
  `ifdef CUTQUIET
    // the cut model only: a stopped engine's (free) requests are 0, as a stopped engine's should be. R6d and R6e
    // check that separately on the real engines.
    reg [7:0] q_all;
    integer kq;
    always @(*) begin
        q_all = 8'd0;
        for (kq = 0; kq < NENG; kq = kq + 1)
            q_all = q_all | (cluster.slot_run[kq] ? 8'd0 : (cluster.e_fset[kq] | cluster.e_fclr[kq]));
        cut_stopped_quiet: assume (q_all == 8'd0);
    end
  `endif
    reg [7:0] sh;                                   // the checker's copy of the flags
    always @(posedge clk) begin
        if (!rst_n) sh <= 8'd0;
        else        sh <= (sh & ~c_all) | s_all;
    end
  `ifndef NOMODEL
    always @(posedge clk) if (!f_init) begin
        r6a_flags_follow_rule: assert (cluster.flags == sh);
        if ($past(rst_n)) r6b_set_beats_clear: assert ((($past(s_all & c_all)) & ~cluster.flags) == 8'd0);
        cov6_set_and_clear: cover ($past(rst_n && s_all[0] && c_all[0] && !cluster.flags[0]) && cluster.flags[0]);
    end
  `endif
    genvar h;
    generate for (h = 0; h < NENG; h = h + 1) begin : r6
        always @(*) r6c_engines_read_old_flags: assert (eng_slot[h].e.flags_in == cluster.flags);
  `ifdef FLAGSTOP
        always @(*) if (!f_init && rst_n && !eng_slot[h].run)        // the chip out of reset, this engine stopped
            r6d_stopped_engine_quiet: assert (cluster.e_fset[h] == 8'd0 && cluster.e_fclr[h] == 8'd0);
  `endif
    end endgenerate
  `ifdef FLAGHOLD
    // the visible effect: with every engine stopped and no host FLAGS write, the flags hold
    reg any_run;
    integer q;
    always @(*) begin
        any_run = 1'b0;
        for (q = 0; q < NENG; q = q + 1) any_run = any_run | cluster.slot_run[q];
    end
    always @(posedge clk) if (!f_init && $past(!f_init) && $past(rst_n))
        if ($past(!any_run && !(wr && addr == 6'h3D)))
            r6e_flags_hold_all_stopped: assert (cluster.flags == $past(cluster.flags));
  `endif
  `ifdef COVER2
    // two engines waiting with `wait 1, flag 0, clear` both complete in the clock the flag is first seen set, and the
    // flag is clear on the next clock
    wire w0 = eng_slot[0].e.instr == 32'h1000_9400 && eng_slot[0].e.tick && eng_slot[0].e.delay == 8'd0;
    wire w1 = eng_slot[1].e.instr == 32'h1000_9400 && eng_slot[1].e.tick && eng_slot[1].e.delay == 8'd0;
    always @(posedge clk) if (!f_init)
        cov6_two_waiters: cover ($past(rst_n && eng_slot[0].run && eng_slot[1].run && w0 && w1 && cluster.flags[0]
                                     && !eng_slot[0].e.stall && !eng_slot[1].e.stall && !(wr && addr == 6'h3D))
                                 && $past(w0 && w1 && !cluster.flags[0], 2) && !cluster.flags[0]);
  `endif
`endif

`ifdef PATCHSTOP
    // extra probe (not one of the six rules): the FIFO patch never takes a word out of a running source's RX FIFO
    // into a stopped engine (where the word would be lost: a stopped engine's TX FIFO is held empty)
    genvar pd;
    generate for (pd = 0; pd < NENG; pd = pd + 1) begin : xp
        always @(*) if (!f_init && rst_n)
            x1_no_patch_into_stopped: assert (!(cluster.mv[pd] && !cluster.slot_run[pd]));
    end endgenerate
`endif
`ifdef R7
    // R7: the power-on clear. fa: any one program address, the same all run.
    wire [5:0] fa7;
    always @(posedge clk) if (!f_init) assume (fa7 == $past(fa7));
    genvar g7;
    generate for (g7 = 0; g7 < NENG; g7 = g7 + 1) begin : r7
        reg written = 1'b0;                     // a PDATA write has reached word fa7 since the last reset
        wire host_we = eng_slot[g7].e.imem_we && !cluster.clearing;
        always @(posedge clk) begin
            if (!rst_n) written <= 1'b0;
            else if (host_we && eng_slot[g7].e.imem_addr == fa7) written <= 1'b1;
        end
        always @(posedge clk) if (!f_init) begin
            if (rst_n && cluster.clr_cnt > {1'b0, fa7} && !written)
                r7_cleared_word_is_0: assert (eng_slot[g7].e.imem.mem[fa7] == 32'd0);
            if (cluster.clearing) r7b_stopped_while_clearing: assert (!eng_slot[g7].run);
            // the slot's own PADDR does the stepping and its p_hi supplies the high half,
            // so while the clear runs PADDR is the clear's count and p_hi is 0 (whatever the host writes)
            if (rst_n && cluster.clearing) r7d_paddr_is_the_count: assert (eng_slot[g7].r_paddr == cluster.clr_cnt[5:0]);
            if (rst_n && cluster.clearing) r7e_high_half_is_0: assert (eng_slot[g7].p_hi == 16'd0);
            if (rst_n && !cluster.clearing && $past(rst_n && cluster.clearing))
                r7f_paddr_0_after: assert (eng_slot[g7].r_paddr == 6'd0);
        end
    end endgenerate
    always @(posedge clk) if (!f_init && $past(rst_n) && rst_n && $past(cluster.clearing))
        r7c_clear_steps: assert (cluster.clr_cnt == $past(cluster.clr_cnt) + 7'd1);
    always @(posedge clk) if (!f_init) cov7_clear_done: cover (rst_n && !cluster.clearing && $past(cluster.clearing));
`endif

`ifdef PATCHERR
    genvar p2;
    generate for (p2 = 0; p2 < NENG; p2 = p2 + 1) begin : x2
        always @(posedge clk) if (!f_init && $past(rst_n) && rst_n) begin
            if ($past(cluster.pwait[p2])) x2_waiting_word_sets_err1: assert (eng_slot[p2].e.err[1]);
            // X3: a bit goes from 1 to 0 only on the host's write of 1 to it
            x3_err_cleared_only_by_host: assert (($past(eng_slot[p2].e.err) & ~eng_slot[p2].e.err &
                                                  ~$past((wr && eng == p2 && addr == 6'h0A) ? wdata[2:0] : 3'd0)) == 3'd0);
        end
        always @(posedge clk) if (!f_init)
            cov2_wait_then_move: cover ($past(cluster.pwait[p2], 2) && cluster.mv[p2]);
    end endgenerate
`endif
endmodule

bind cluster cluster_v1_props #(.NENG(NENG)) cprops (.*);

module cluster_top #(parameter NENG = 3, parameter TXDEPTH0 = 64, parameter SER0 = 1) (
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
    cluster #(.NENG(NENG), .NSLOT(8), .NPIN(32), .TXDEPTH0(TXDEPTH0), .SER0(SER0), .CRC(1)) dut (.*);
endmodule
