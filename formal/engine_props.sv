`include "defs.svh"
// Safety rules of the v1.0 engine (src/engine.v), attached with bind:
// the source is not edited. The program store is the flip-flop prog_mem (no USE_SRAM); its starting contents are left
// free, so every rule covers whatever program is loaded.
//
// Rules (numbers as in README.md):
//   R1  a listening engine never drives a pin: out_dir stays 0; R1c stopping an engine releases every pin next clock
//   R1L with MISC[10] LISTEN on, out_dir is 0 on that very clock, whatever the
//       program, the settings or the state (no assumptions)
//   R2  the program's directions (dir_q; out_dir is dir_q, or 0 under LISTEN) and the levels change only on pins
//       inside the engine's configured windows
//   R3  the program counter: start after reset; then +1, wrap at wrap_top, or the target the instruction names; a
//       program without jumps stays between the wrap points (or on the run from start up to them)
//   R5  a WAIT with a timeout ends on or before its (Y + 1)-th tick, Y as it was when the WAIT began
//
// Assumptions, each switched on per task with a define:
//   always   no program write while the engine runs, and a write is followed by at least one more clock in reset
//            (imem_we only while rst_n is low, and the clock after it rst_n is still low). The cluster gives exactly
//            this: proved there as R4a and R4b (cluster_props.sv).
//   STEADY   the settings (cfg_*) do not change while the engine runs, nor on the clock it starts (in the cluster a
//            setting and RUN are two host writes, never on one clock). The host may change them while it is stopped.
//   LISTEN   (R1) the listening settings: out_count = 0, set_count = 0, and side-set does not write directions
//            (side_count = 0 or side_dir = 0)
//   NOPINDIR (R1) no instruction the engine executes is OUT pindirs (op 3, destination 4)
//   NOJUMP   (R3) no instruction the engine executes can jump: no JMP, no WAIT with timeout, no OUT pc, no MOV pc
// Lines named inv_... are helper facts for induction; the rest are the rules.

`default_nettype none

module engine_v1_props #(parameter SER = 0, parameter TXDEPTH = 4) (
    input wire        clk,
    input wire        rst_n,
    input wire [15:0] cfg_clkdiv,
    input wire [7:0]  cfg_start,
    input wire [7:0]  cfg_wrap_bottom,
    input wire [7:0]  cfg_wrap_top,
    input wire [4:0]  cfg_out_base,
    input wire [4:0]  cfg_out_count,
    input wire [4:0]  cfg_set_base,
    input wire [2:0]  cfg_set_count,
    input wire [4:0]  cfg_side_base,
    input wire [1:0]  cfg_side_count,
    input wire        cfg_side_dir,
    input wire        cfg_listen,
    input wire [7:0]  cfg_fault_addr,
    input wire        imem_we,
    input wire [31:0] out_val,
    input wire [31:0] out_dir,
    input wire [31:0] dir_q,
    input wire [5:0]  pc,
    input wire [15:0] y,
    input wire [7:0]  delay
);
    // ---- the checker's own view of a window: pin p is in (base, count) when (p - base) mod 32 < count
    function automatic [31:0] win(input [4:0] base, input [5:0] count);
        integer p;
        reg [4:0] off;
        begin
            for (p = 0; p < 32; p = p + 1) begin
                off = p[4:0] - base;
                win[p] = ({1'b0, off} < count);
            end
        end
    endfunction
    // cyclic interval: p lies on the way from lo up to hi, counting modulo 64 (lo itself included)
    function automatic in_cyc(input [5:0] lo, input [5:0] hi, input [5:0] p);
        in_cyc = ((p - lo) <= (hi - lo));
    endfunction

    // the engine's own wires used by the checker (read only)
    wire [31:0] instr = engine.instr;
    wire [3:0]  op    = instr[31:28];
    wire [15:0] a     = instr[15:0];
    wire        exec  = rst_n && engine.tick && delay == 8'd0;      // a step is executed on this clock
    wire        stall = engine.stall;

    // the windows
    wire [31:0] w_out  = win(cfg_out_base, 6'd16);                  // OUT pins / pindirs reach n <= 16 pins
    wire [31:0] w_mov  = win(cfg_out_base, {1'b0, cfg_out_count});  // MOV pins
    wire [31:0] w_set  = win(cfg_set_base, {3'b0, cfg_set_count});  // SET pins / pindirs
    wire [31:0] w_side = win(cfg_side_base, {4'b0, cfg_side_count});
    wire [31:0] w_dir  = w_out | w_set | (cfg_side_dir ? w_side : 32'd0);
    wire [31:0] w_lvl  = w_out | w_mov | w_set | (cfg_side_dir ? 32'd0 : w_side);
    wire [31:0] w_ser  = SER ? (win(cfg_out_base, 6'd2)) : 32'd0;  // the serialiser: out_base and out_base + 1

    reg f_init = 1'b1;
    reg run_since = 1'b0;               // rst_n has been high since the last clock it was low (the engine runs)
    reg last_we = 1'b1;                 // imem_we on the last clock (1 at the start: nothing known)
    reg [5:0] last_ra = 6'd0;           // the program store's address on the last clock
    always @(posedge clk) begin
        f_init  <= 1'b0;
        last_we <= imem_we;
        last_ra <= engine.imem.addr;
    end

    // ---- assumptions
    always @(*) if (f_init) start_in_reset: assume (!rst_n);      // clock 0 is a reset clock
    always @(*) begin
        prog_writes_only_stopped: assume (!imem_we || !rst_n);
    end
    always @(posedge clk) if (!f_init) begin
        if ($past(imem_we)) prog_write_then_stopped: assume (!rst_n);
`ifdef STEADY
        if (rst_n)              // from the last reset clock on: one host write per clock, so RUN and a setting never change together
            settings_steady: assume ({cfg_clkdiv, cfg_start, cfg_wrap_bottom, cfg_wrap_top, cfg_out_base, cfg_out_count,
                                      cfg_set_base, cfg_set_count, cfg_side_base, cfg_side_count, cfg_side_dir,
                                      cfg_fault_addr} ==
                                     $past({cfg_clkdiv, cfg_start, cfg_wrap_bottom, cfg_wrap_top, cfg_out_base,
                                      cfg_out_count, cfg_set_base, cfg_set_count, cfg_side_base, cfg_side_count,
                                      cfg_side_dir, cfg_fault_addr}));
`endif
    end
`ifdef LISTEN
    always @(*) listen_settings: assume (cfg_out_count == 5'd0 && cfg_set_count == 3'd0
                                         && (cfg_side_count == 2'd0 || !cfg_side_dir));
`endif
`ifdef NOPINDIR
    always @(*) if (rst_n) no_out_pindirs: assume (!(op == 4'd3 && a[15:13] == 3'd4));
`endif
`ifdef NOJUMP
    always @(*) if (rst_n) no_jumps: assume (op != 4'd0 && !(op == 4'd1 && a[14]) && !(op == 4'd3 && a[15:13] == 3'd5)
                                             && !(op == 4'd5 && a[15:12] == 4'd5));
`endif

    // ---- helper facts that hold for every rule
`ifndef NOINV
    always @(posedge clk) if (!f_init) begin
        // the word the engine executes is the stored word at pc (prog_mem_v1_props holds q == mem[last address])
        if (!last_we) inv_reads_pc: assert (last_ra == pc);
    end
`endif

    // ================================================================ R1: a listening engine never drives a pin
`ifdef R1
    always @(posedge clk) if (!f_init) begin
        r1_listening_never_drives: assert (dir_q == 32'd0 && out_dir == 32'd0);   // the program's directions, so the pins
    end
`endif
`ifdef R1L
    always @(*) if (cfg_listen) r1l_listen_drives_nothing: assert (out_dir == 32'd0);
`endif
    // R1c (every task, no assumptions): stopping the engine lets go of every pin on the next clock
    always @(posedge clk) if (!f_init && $past(!rst_n)) r1c_stop_releases_all: assert (out_dir == 32'd0);

    // ================================================================ R2: pins only inside the windows
`ifdef R2
    always @(posedge clk) if (!f_init && $past(rst_n)) begin
        // every clock, from the settings of that clock (no STEADY needed)
        r2a_dir_changes_in_window: assert (((dir_q ^ $past(dir_q)) & ~$past(w_dir)) == 32'd0);
        r2b_lvl_changes_in_window: assert (((engine.oval ^ $past(engine.oval)) & ~$past(w_lvl)) == 32'd0);
    end
    always @(*) if (rst_n) begin
        r2c_ser_only_its_pins: assert (((out_val ^ engine.oval) & ~w_ser) == 32'd0);
    end
  `ifdef STEADY
    // with the settings steady while running, no pin outside the windows ever has its direction set
    always @(posedge clk) if (!f_init && rst_n) r2d_dir_inside_window: assert ((dir_q & ~w_dir) == 32'd0);
  `endif
`endif

    // ================================================================ R3: the program counter
`ifdef R3
    wire is_jumpkind = (op == 4'd0) || (op == 4'd1 && a[14]) || (op == 4'd3 && a[15:13] == 3'd5)
                       || (op == 4'd5 && a[15:12] == 4'd5);
    wire [5:0] seq = (pc == cfg_wrap_top[5:0]) ? cfg_wrap_bottom[5:0] : pc + 6'd1;
    always @(posedge clk) if (!f_init) begin
        if (!$past(rst_n))                                r3a_start_after_reset: assert (pc == $past(cfg_start[5:0]));
        if ($past(rst_n) && !$past(exec))                 r3b_holds_between_steps: assert (pc == $past(pc));
        if ($past(exec) && $past(stall))                  r3c_holds_on_stall: assert (pc == $past(pc));
        if ($past(exec) && !$past(stall) && !$past(is_jumpkind))
                                                          r3d_next_or_wrap: assert (pc == $past(seq));
        if ($past(exec) && $past(op == 4'd0 && a[15:12] == 4'd0))
                                                          r3e_jmp_lands_on_target: assert (pc == $past(a[5:0]));
        if ($past(exec) && $past(op == 4'd1 && a[14]) && !$past(stall) && pc != $past(seq))
                                                          r3f_timeout_lands_on_fault: assert (pc == $past(cfg_fault_addr[5:0]));
    end
  `ifdef NOJUMP
    always @(posedge clk) if (!f_init && rst_n)
        r3g_inside_wrap: assert (in_cyc(cfg_wrap_bottom[5:0], cfg_wrap_top[5:0], pc)
                                 || in_cyc(cfg_start[5:0], cfg_wrap_top[5:0], pc));
  `endif
`endif

    // ================================================================ R5: a WAIT with a timeout ends in time
`ifdef R5
    wire timed  = (op == 4'd1) && a[14];
    reg         in_wait = 1'b0;         // the last executed step was a stalled step of a timed WAIT, and it goes on
    reg  [15:0] y0;                     // y when the WAIT began
    reg  [16:0] ticks;                  // stalled ticks of this WAIT so far
    always @(posedge clk) begin
        if (!rst_n) begin
            in_wait <= 1'b0; ticks <= 17'd0;
        end else if (exec) begin
            if (timed && stall) begin
                if (!in_wait) begin y0 <= y; ticks <= 17'd1; end
                else ticks <= ticks + 17'd1;
                in_wait <= 1'b1;
            end else begin
                in_wait <= 1'b0; ticks <= 17'd0;
            end
        end
    end
    always @(*) if (exec && timed) begin
        r5a_no_stall_at_y0: assert (!(stall && y == 16'd0));
    end
    always @(posedge clk) if (!f_init) begin
        if ($past(exec && timed && stall)) r5b_y_counts_down: assert (y == $past(y) - 16'd1);
        r5c_ends_by_tick_y_plus_1: assert (!in_wait || ticks <= {1'b0, y0});
        if (in_wait && exec) r5d_still_the_wait: assert (timed);
`ifndef NOINV
        if (in_wait) begin
            inv5_y: assert ({1'b0, y} == {1'b0, y0} - ticks);
            inv5_delay: assert (delay == 8'd0);
            inv5_instr: assert (timed);
        end
        if (!in_wait) inv5_ticks0: assert (ticks == 17'd0);
`endif
    end
  `ifdef STEADY
    // the ticks: with clkdiv steady, a tick comes at least every clkdiv + 1 clocks
    always @(posedge clk) if (!f_init && rst_n && $past(rst_n)) begin
        r5e_tick_spacing: assert (engine.div <= cfg_clkdiv);
        if (!$past(engine.tick)) r5f_div_steps: assert (engine.div == $past(engine.div) - 16'd1);
    end
  `endif
    always @(posedge clk) if (!f_init) begin
        cov5_timeout: cover ($past(in_wait && ticks == 17'd3) && $past(exec) && !in_wait && pc == $past(cfg_fault_addr[5:0])
                             && $past(y0) == 16'd3);
    end
`endif

endmodule

// the program store: the word on its output is the stored word at the last address read
module prog_mem_v1_props (
    input wire        clk,
    input wire        we,
    input wire [5:0]  addr,
    input wire [31:0] rdata
);
    reg f_init = 1'b1;
    reg lw = 1'b1;
    reg [5:0] la;
    always @(posedge clk) begin
        f_init <= 1'b0; lw <= we; la <= addr;
`ifndef NOINV
        if (!f_init && !lw) inv_q_is_mem: assert (rdata == prog_mem.mem[la]);
`endif
    end
endmodule

bind prog_mem  prog_mem_v1_props pprops (.*);
bind engine    engine_v1_props #(.SER(SER), .TXDEPTH(TXDEPTH)) eprops (.*);

// the top: one engine, every input free
module engine_top #(parameter SER = 0, parameter TXDEPTH = 4) (
    input wire        clk,
    input wire        rst_n,
    input wire [15:0] cfg_clkdiv,
    input wire [7:0]  cfg_start, cfg_wrap_bottom, cfg_wrap_top,
    input wire [4:0]  cfg_out_base, cfg_out_count, cfg_set_base,
    input wire [2:0]  cfg_set_count,
    input wire [4:0]  cfg_side_base,
    input wire [1:0]  cfg_side_count,
    input wire        cfg_side_dir, cfg_listen,
    input wire        por_n,
    input wire [4:0]  cfg_in_base, cfg_jmp_pin,
    input wire        cfg_out_right, cfg_in_right,
    input wire [7:0]  cfg_fault_addr,
    input wire [12:0] cfg_sercfg,
    input wire [15:0] cfg_serdiv,
    input wire [31:0] cfg_crcpoly, cfg_crcinit,
    input wire        imem_we,
    input wire [5:0]  imem_addr,
    input wire [31:0] imem_wdata,
    input wire        host_push,
    input wire [15:0] host_push_data,
    input wire        host_pop,
    input wire [31:0] pins_in,
    input wire [4:0]  cfg_rx_pin,
    input wire        cfg_rx_raw, cfg_rx_both,
    input wire [15:0] cfg_rxgap,
    input wire        rx_fall, rx_rise, mode_wr,
    input wire [1:0]  mode_val,
    input wire        rx_arm, host_bpop,
    input wire [7:0]  flags_in,
    input wire [2:0]  err_clr, err_set
);
    wire [15:0] host_pop_data, host_bpop_data, rxstat, x, y, osr, isr, sw;
    wire [10:0] tx_level, rb_level, rx_words;
    wire [2:0]  rx_level, err;
    wire        tx_accept, ser_busy, ser_under, buf_ready, rx_held, rx_ready, sw_run;
    wire [31:0] out_val, out_dir, crc;
    wire [1:0]  mode;
    wire [7:0]  flag_set, flag_clr, delay;
    wire [5:0]  pc;
    wire [4:0]  osr_count, isr_count;
    engine #(.SER(SER), .TXDEPTH(TXDEPTH), .CRC(1)) dut (.*);
endmodule
