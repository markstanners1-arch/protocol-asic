// Properties for src/glitch_filter.v, attached with bind (the source is not edited).
//
// In counter terms. Each input has a 4-bit counter `cnt`; a shared 15-bit prescaler `pre` gives a tick every 2^p
// clocks. The checker adds, per input, its own counter `len`: how many clocks in a row the input has sat at its
// present level (it stops at the top of its 20 bits; the largest figure compared with it is 2^19).
//
//   GF1  the output only ever changes to the level the input had on that clock.
//   GF2  no short pulse gets through: when the output changes, the input had held the new level for at least
//        n * 2^p + 1 clocks in a row.
//   GF3  a level held long enough always gets through: once the input has held a level for (n + 1) * 2^p clocks
//        in a row, the output is at that level.
//   GF4  out of reset every output is 0.
// GF2 and GF3 need the two settings held steady (the checker assumes p and n do not change after reset).
// The lines marked "invariant" are the extra facts k-induction needs: how `cnt`, the prescaler and `len` stay in step.

`default_nettype none

module gf_props #(parameter WIDTH = 1) (
    input wire             clk,
    input wire             rst_n,
    input wire [3:0]       p,
    input wire [3:0]       n,
    input wire [WIDTH-1:0] in,
    input wire [WIDTH-1:0] out,
    input wire [14:0]      pre,
    input wire [14:0]      mask,
    input wire [3:0]       cnt [0:WIDTH-1]
);
    reg f_init = 1'b1;
    reg f_live = 1'b0;                  // the last clock was not a reset clock
    always @(posedge clk) begin
        f_init <= 1'b0;
        f_live <= rst_n;
        if (f_init) assume (!rst_n);
        else begin assume (p == $past(p)); assume (n == $past(n)); end
    end

    wire [19:0] need = ({16'd0, n} << p) + 20'd1;           // n * 2^p + 1
    wire [19:0] full = ({16'd0, n} + 20'd1) << p;           // (n + 1) * 2^p
    wire [19:0] phase = {5'd0, pre & mask};                 // clocks since the last tick

    genvar i;
    generate for (i = 0; i < WIDTH; i = i + 1) begin : ch
        reg [19:0] len;
        reg        last;
        always @(posedge clk) begin
            if (!rst_n) begin len <= 20'd0; last <= 1'b0; end
            else begin
                last <= in[i];
                len  <= (in[i] == last && len != 20'd0) ? ((len == 20'hFFFFF) ? len : len + 20'd1) : 20'd1;
            end
        end
        wire [19:0] c = {16'd0, cnt[i]};
        always @(posedge clk) if (!f_init) begin
            if (!f_live) begin
                gf4_reset_low: assert (out[i] == 1'b0);
            end else begin
                if (out[i] != $past(out[i])) begin
                    gf1_follows_input: assert (out[i] == $past(in[i]));
                    gf2_no_short_pulse: assert (len >= need);
                end
                if (len >= full) gf3_long_level_passes: assert (out[i] == last);
`ifndef NOINV
                // invariants
                inv_len_counts: assert (len != 20'd0);
                inv_cnt_le_n: assert (cnt[i] <= n);
                if (cnt[i] != 4'd0) begin
                    inv_cnt_pending: assert (last != out[i]);
                    inv_len_lower: assert (len >= ((c - 20'd1) << p) + 20'd1 + phase);
                end
                if (last != out[i]) inv_len_upper: assert (len <= (c << p) + phase);
`endif
            end
`ifndef NOINV
            if (!f_live) inv_reset: assert (cnt[i] == 4'd0 && len == 20'd0 && pre == 15'd0);
`endif
        end
        // the proof is not empty: an output goes up and comes down again, with a real filter setting
        reg seen_up = 1'b0;
        always @(posedge clk) begin
            if (!rst_n) seen_up <= 1'b0; else if (out[i]) seen_up <= 1'b1;
            if (!f_init && i == WIDTH - 1) cov_up_down: cover (seen_up && !out[i] && n == 4'd2 && p == 4'd1 && rst_n);
        end
    end endgenerate
endmodule

bind glitch_filter gf_props #(.WIDTH(WIDTH)) props (.*);

// the top for the proof: the filter at the chip's width, every input free
module gf_top (
    input wire        clk,
    input wire        rst_n,
    input wire [3:0]  p,
    input wire [3:0]  n,
    input wire [12:0] in,
    output wire [12:0] out
);
    glitch_filter #(.WIDTH(13)) dut (.clk(clk), .rst_n(rst_n), .p(p), .n(n), .in(in), .out(out));
endmodule
