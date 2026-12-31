// Properties for src/receiver.v on its own, attached with bind (the source is not edited). These are the receiver's
// housekeeping rules, proved for any input at all; that it returns what the serialiser sends is the separate bounded
// proof in loop_props.sv.
//
// The checker keeps its own word counter (up on each write, cleared with the receiver, stopping at WMAX).
//
//   RX1  a word is written only in receive or full-duplex mode, armed, with room in the buffer, and not after the
//        frame has ended.
//   RX2  the overrun flag goes up only on a clock where the buffer was full.
//   RX3  the direction changes only when idle: `mode` changes only on a keyed write made while idle, and then to the
//        value written; a write made while busy is refused and changes nothing; an accepted one clears the receiver.
//   RX4  the word count is exact: `words` equals the writes since the last clear (it stops at WMAX).
//   RX5  `ready` is up exactly while the receiver sits in its DONE state, and stays up until an arm or a mode change.
//   RX6  an arm or a mode change clears the count, the flags and the state; an arm leaves the receiver armed.
// v1.0 (capture, mode 3: the engine's PUSH fills the buffer and the receiver keeps the count and flags). Changed for
// it: RX1 and RX2 name modes 1 and 2 (the receiver no longer listens in mode 3); RX4 counts captured words too; RX5
// holds outside capture. New:
//   RX7  capture: the receiver's own state machine stays idle and writes nothing; `ready` rises only on the PUSH
//        that fills the buffer, the overrun flag only on a dropped PUSH.
// Assumed of the engine (and proved there: fifo_props.sv, cap0_only_in_capture): cap_wr, cap_fill and cap_drop come
// only in capture mode, cap_fill only with cap_wr, and never a write and a drop on one clock.

`default_nettype none

module receiver_props #(parameter [10:0] WMAX = 11'd127) (
    input wire        clk,
    input wire        rst_n,
    input wire        mode_wr,
    input wire [1:0]  mode_val,
    input wire        arm,
    input wire        buf_full,
    input wire [1:0]  mode,
    input wire        refused,
    input wire        wr,
    input wire        clear,
    input wire        ready,
    input wire        over,
    input wire        locked,
    input wire [3:0]  left,
    input wire [10:0] words,
    input wire        idle,
    input wire        armed,
    input wire [1:0]  st,
    input wire        cfg_raw,
    input wire        cap_wr,
    input wire        cap_fill,
    input wire        cap_drop
);
    reg f_init = 1'b1;
    reg f_ok = 1'b0;
    reg p_live = 1'b0;
    reg [10:0] g_words;
    always @(posedge clk) begin
        f_init <= 1'b0;
        if (f_init) assume (!rst_n);
        if (!rst_n) f_ok <= 1'b1;
        p_live <= rst_n && f_ok;
        if (!rst_n || clear) g_words <= 11'd0;
        else if ((wr || cap_wr) && g_words != WMAX) g_words <= g_words + 11'd1;
    end
    always @(*) begin
        cap_only_in_capture: assume (!(cap_wr || cap_fill || cap_drop) || mode == 2'd3);
        cap_fill_is_a_write: assume (!cap_fill || cap_wr);
        cap_write_or_drop:   assume (!(cap_wr && cap_drop));
    end

    always @(posedge clk) if (f_ok) begin
        if (wr) rx1_write_only_with_room: assert ((mode == 2'd1 || mode == 2'd2) && armed && !buf_full && !ready);
        rx4_word_count: assert (words == g_words);
        if (mode != 2'd3) rx5_ready_is_done: assert (ready == (st == 2'd3));
        if (mode == 2'd3) rx7_capture_idle: assert (st == 2'd0 && !wr);
        if (p_live) begin
            if (over && !$past(over)) rx2_over_cause: assert ($past(buf_full && armed && (mode == 2'd1 || mode == 2'd2)) || $past(cap_drop));
            if (mode == 2'd3 && ready && !$past(ready)) rx7_capture_ready: assert ($past(cap_fill));
            if (mode == 2'd3 && over && !$past(over)) rx7_capture_over: assert ($past(cap_drop));
            if (mode != $past(mode)) rx3_mode_only_when_idle: assert ($past(mode_wr && idle) && mode == $past(mode_val));
            if ($past(mode_wr && !idle)) rx3_refused: assert (refused && mode == $past(mode));
            if ($past(mode_wr && idle)) rx3_accepted: assert (mode == $past(mode_val) && !refused && !armed);
            if ($past(ready && !clear)) rx5_ready_holds: assert (ready);
            if ($past(clear)) rx6_clear: assert (words == 11'd0 && !ready && !over && left == 4'd0 && st == 2'd0);
            if ($past(!mode_wr && arm && mode != 2'd0)) rx6_arm: assert (armed);
        end
        cov_two_words: cover (wr && words == 11'd1 && cfg_raw);
        cov_locked: cover (locked && !cfg_raw);
        cov_capture_full: cover (mode == 2'd3 && ready && words == 11'd3);
        cov_frame_end: cover (ready && words == 11'd1 && left == 4'd5);
    end
endmodule

bind receiver receiver_props #(.WMAX(WMAX)) props (.*);

// the top for the proof: every input free; the word count's limit as on the 1024-word chip
module receiver_top (
    input wire        clk,
    input wire        rst_n,
    input wire        cfg_raw, cfg_both, cfg_in_right,
    input wire [15:0] cfg_rxgap,
    input wire        rise_in, fall_in, mode_wr,
    input wire [1:0]  mode_val,
    input wire        arm, start_req, ser_busy, buf_full,
    input wire        cap_wr, cap_fill, cap_drop
);
    wire [1:0]  mode;
    wire        refused, wr, clear, ready, over, locked, idle, accept;
    wire [15:0] wdata;
    wire [3:0]  left;
    wire [10:0] words;
    receiver #(.WMAX(11'd2047)) dut (.*);
endmodule
