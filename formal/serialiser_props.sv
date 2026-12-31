// Properties for src/serialiser.v, attached with bind (the source is not edited).
//
// The checker keeps its own counters beside the serialiser's: the word count asked for at the last MOV ser (g_n), the
// words pulled from the FIFO since then (g_pops), the last word pulled (g_w), and three stopwatches on the output:
// clocks the line has sat at its present level, clocks in the present half-bit, clocks in the end marker.
// S below is SERDIV (a half-bit is S + 1 clocks).
//
//   SE1  Manchester has a transition in every bit cell. While data or CRC bits go out in Manchester mode:
//        a  the line toggles in the middle of every cell (when the half-bit flip-flop goes 0 -> 1);
//        b  the line never sits at one level for more than 2 (S + 1) clocks;
//        c  every run of one level lasts exactly S + 1 or 2 (S + 1) clocks.
//   SE2  a frame starts only when complete: the first word is pulled (and the pin taken) only when the FIFO holds at
//        least the word count asked for, or is full, and its head word is ready. Nothing drives the pin before that.
//   SE3  underrun is flagged: when the serialiser stops by itself, `under` is set exactly when fewer words went out
//        than were asked for; it is set only on a clock after the head word was not ready; it stays set until the
//        next MOV ser with a non-zero count, which clears it; it never pulls more words than asked for.
//   SE4  the bits are the words: in the data part, the bit on the line at bit position k is bit k of the word pulled
//        from the FIFO (bit 15 first, or bit 0 first with out_right).
//   SE5  a word is pulled only when the FIFO's head is ready, and never on the clock of a MOV ser.
//   SE6  timing: every half-bit lasts exactly S + 1 clocks (NRZ or Manchester); the end marker is the line high for
//        exactly 6 (S + 1) clocks.
// Assumed: the settings (SERCFG bits, SERDIV, out_right) do not change, and the CRC register holds still while its 32
// bits are being sent (true with SERCFG[6] = 1; with SERCFG[6] = 0 it needs the program not to run IN or TIME 5 then).
// The lines marked inv_ are the extra facts k-induction needs.

`default_nettype none

module serialiser_props (
    input wire        clk,
    input wire        rst_n,
    input wire        cfg_en,
    input wire        cfg_manch,
    input wire        cfg_endm,
    input wire        cfg_crcap,
    input wire        cfg_crccpl,
    input wire [2:0]  cfg_skip,
    input wire        cfg_pre,
    input wire [15:0] cfg_serdiv,
    input wire        cfg_out_right,
    input wire        start,
    input wire [15:0] start_count,
    input wire [10:0] tx_cnt,
    input wire        tx_full,
    input wire        tx_ready,
    input wire [15:0] tx_head,
    input wire        tx_pop,
    input wire [31:0] crc,
    input wire        busy,
    input wire        under,
    input wire        own,
    input wire        line,
    input wire [1:0]  phase,
    input wire [15:0] words,
    input wire [15:0] sh,
    input wire [15:0] divc,
    input wire [4:0]  bitn,
    input wire        half,
    input wire [6:0]  pre,
    input wire        raw
);
    localparam [1:0] FILL = 2'd0, DATA = 2'd1, CRC = 2'd2, END = 2'd3;

    reg f_init = 1'b1;
    reg f_ok = 1'b0;
    always @(posedge clk) begin
        f_init <= 1'b0;
        if (f_init) assume (!rst_n);
        if (!rst_n) f_ok <= 1'b1;
        if (!f_init) begin
            assume ({cfg_en, cfg_manch, cfg_endm, cfg_crcap, cfg_crccpl, cfg_skip, cfg_pre, cfg_serdiv, cfg_out_right}
                    == $past({cfg_en, cfg_manch, cfg_endm, cfg_crcap, cfg_crccpl, cfg_skip, cfg_pre, cfg_serdiv, cfg_out_right}));
            if ($past(busy && phase == CRC)) assume (crc == $past(crc));
        end
    end

    wire go     = cfg_en && start && start_count != 16'd0;     // MOV ser with a count
    wire active = busy && (phase == DATA || phase == CRC);      // data or CRC bits on the line
    wire in_end = busy && phase == END;
    wire [17:0] hb  = {2'd0, cfg_serdiv} + 18'd1;              // S + 1
    wire [17:0] hb2 = {hb[16:0], 1'b0};                        // 2 (S + 1)
    wire [20:0] hb6 = {3'd0, hb2} + {2'd0, hb2, 1'b0};         // 6 (S + 1)

    // ---- the checker's own counters
    reg [15:0] g_n, g_pops, g_w;
    reg        p_active, p_end, p_line, p_half, p_start, p_live;
    reg [17:0] g_run, g_h;              // up to the last clock: clocks at this level, clocks in this half-bit
    reg [20:0] g_e;                     // ... clocks in the end marker
    wire [17:0] cur_run = (active && p_active && line == p_line) ? g_run + 18'd1 : 18'd1;
    wire [17:0] cur_h   = (active && p_active && half == p_half) ? g_h + 18'd1 : 18'd1;
    wire [20:0] cur_e   = (in_end && p_end) ? g_e + 21'd1 : 21'd1;
    always @(posedge clk) begin
        if (!rst_n) begin g_n <= 16'd0; g_pops <= 16'd0; end
        else if (go) begin g_n <= start_count; g_pops <= 16'd0; end
        else if (tx_pop) begin g_pops <= g_pops + 16'd1; g_w <= tx_head; end
        p_active <= active && rst_n; p_end <= in_end && rst_n; p_line <= line; p_half <= half;
        p_start <= cfg_en && start; p_live <= rst_n && f_ok;
        g_run <= cur_run; g_h <= cur_h; g_e <= cur_e;
    end

    wire [3:0] bitk = cfg_out_right ? bitn[3:0] : 4'd15 - bitn[3:0];

    always @(posedge clk) if (f_ok) begin
        // SE5, SE2
        if (tx_pop) se5_pull_only_when_ready: assert (tx_ready && busy && cfg_en && !start);
        if (tx_pop && g_pops == 16'd0) se2_frame_starts_complete: assert ({5'd0, tx_cnt} >= g_n || tx_full);
        if (own) se2_no_line_before_first_word: assert (g_pops != 16'd0);
        // SE3
        se3_never_too_many: assert (g_pops <= g_n);
        if (p_live) begin
            if ($past(busy) && !busy && !p_start) se3_under_iff_short: assert (under == (g_pops < g_n));
            if (under && !$past(under)) se3_under_cause: assert ($past(busy && !tx_ready));
            if ($past(under) && !$past(go)) se3_under_sticky: assert (under);
            if ($past(go)) se3_start_clears: assert (busy && !under);
            if ($past(cfg_en && start && start_count == 16'd0)) se3_count_0_stops: assert (!busy);
        end
        // SE4
        if (busy && phase == DATA && pre == 7'd0) se4_bit_is_word: assert (raw == g_w[bitk]);
        // SE1
        if (cfg_manch && active) begin
            se1b_run_max: assert (cur_run <= hb2);
            if (p_active && !p_half && half) se1a_mid_cell_toggle: assert (line != p_line);
            if (p_active && line != p_line) se1c_run_length: assert (g_run == hb || g_run == hb2);
        end
        if (cfg_manch && p_live && p_active && !active && !p_start) se1c_last_run_length: assert (g_run == hb || g_run == hb2);
        // SE6
        if (p_live && p_active && !p_start && (!active || half != p_half)) se6_half_bit_length: assert (g_h == hb);
        if (own && phase == END) se6_end_marker_high: assert (line);
        if (p_live && p_end && !in_end && !p_start) se6_end_marker_length: assert (g_e == hb6);
`ifndef NOINV
        inv_count: assert (words + g_pops == g_n);
        if (busy) inv_busy: assert (g_n != 16'd0 && !under && ((phase == FILL) == (g_pops == 16'd0)));
        if (busy && (phase == CRC || phase == END)) inv_tail: assert (words == 16'd0);
        if (busy && phase != FILL) inv_div: assert (divc <= cfg_serdiv);
        if (busy && phase == DATA) inv_sh: assert (bitn <= 5'd15 && pre <= 7'd64 && (pre == 7'd0 || bitn == 5'd0)
                                                   && sh == (cfg_out_right ? g_w >> bitn[3:0] : g_w << bitn[3:0]));
        if (active) begin
            inv_half: assert (cur_h == {2'd0, cfg_serdiv - divc} + 18'd1);
            if (cfg_manch) inv_run: assert (half ? cur_run == cur_h : (cur_run == cur_h || cur_run == cur_h + hb));
        end
        if (in_end) inv_end: assert (bitn <= 5'd5 && cur_e == {16'd0, bitn} * {3'd0, hb} + {5'd0, cfg_serdiv - divc} + 21'd1);
`endif
        cov_frame: cover (p_live && $past(busy) && !busy && !under && g_n == 16'd2 && cfg_manch && cfg_crcap && cfg_endm
                          && cfg_serdiv == 16'd0 && !cfg_pre);
        cov_under: cover (under && g_pops == 16'd1 && g_n == 16'd3);
    end
endmodule

bind serialiser serialiser_props props (.*);

// the top for the proof: every input free (any settings, any FIFO behaviour, a MOV ser at any moment)
module serialiser_top (
    input wire        clk,
    input wire        rst_n,
    input wire        cfg_en, cfg_manch, cfg_endm, cfg_crcap, cfg_crccpl,
    input wire [2:0]  cfg_skip,
    input wire        cfg_pre,
    input wire [15:0] cfg_serdiv,
    input wire        cfg_out_right,
    input wire        start,
    input wire [15:0] start_count,
    input wire [10:0] tx_cnt,
    input wire        tx_full, tx_ready,
    input wire [15:0] tx_head,
    input wire [31:0] crc
);
    wire tx_pop, crc_clr, crc_step, crc_bit, busy, under, own, line;
    serialiser dut (.*);
endmodule
