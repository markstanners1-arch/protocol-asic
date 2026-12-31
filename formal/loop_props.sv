// What the serialiser sends, the receiver returns (bounded). The two real modules, src/serialiser.v and
// src/receiver.v, wired output to input, with a script around them. No source is edited.
//
// The script: clock 0 reset; clock 1 a keyed mode write (receive or full duplex, the solver's choice); clock 2 arm;
// clock 3 MOV ser with a count of N words. The serialiser is set for Manchester with the hardware preamble (seven 0x55
// and the SFD) and no CRC; a half-bit is S + 1 clocks. The receiver's RXGAP is 3 (S + 1) half-clocks (3/4 of a bit,
// the documented setting). The N words in the transmit FIFO are free: the solver may pick any values, so the proof
// covers every possible word, not a sample.
//
// Also left to the solver, fixed for the run:
//   order   bit order (MSB first or LSB first, the same at both ends)
//   endm    end marker after the frame, or not
//   both    the receiver samples on both clock edges, or on the rising edge only
//   idle    the level on the wire before and after the frame (the first edge of a frame can be either way)
//   late    where the sender's edges fall inside our clock period: before our falling-edge sample (the two chips on
//           one clock, as on the bench), or after it (the falling-edge sample then sees each edge one clock late)
//
//   LP1  every word the receiver writes is the next word that was sent, in order, and it never writes more than N.
//   LP2  by clock K the receiver has written all N words, raised `ready`, counts N words, 0 bits left over, no
//        overrun. K is the frame's length plus the receiver's end-of-frame wait plus a few clocks of pipeline.
// Bounded: the check runs K + 1 clocks from reset; it is not an induction proof.

`default_nettype none

module loop_top #(parameter N = 1, parameter S = 0) (
    input wire        clk,
    input wire [15:0] w0, w1,           // the words to send (w1 used when N = 2)
    input wire        order, endm, both, idle_lv, late, fdx
);
    localparam [15:0] SD = S;
    localparam [15:0] GAP = 3 * (S + 1);
    localparam integer K = 5 + (64 + 16 * N) * 2 * (S + 1) + 2 * (S + 1) + 8 + (S + 1) * 6;

    reg [11:0] step = 12'd0;
    always @(posedge clk) begin
        if (step != 12'hFFF) step <= step + 12'd1;
        if (step != 12'd0)
            assume ({w0, w1, order, endm, both, idle_lv, late, fdx} == $past({w0, w1, order, endm, both, idle_lv, late, fdx}));
    end
    wire rst_n   = (step != 12'd0);
    wire mode_wr = (step == 12'd1);
    wire arm     = (step == 12'd2);
    wire start   = (step == 12'd3);

    // ---- the transmit FIFO: N words, the head always ready while any are left
    reg [1:0]  idx;
    wire       tx_pop;
    wire [15:0] tx_head = (idx == 2'd0) ? w0 : w1;
    wire [10:0] tx_cnt  = N - idx;
    always @(posedge clk) begin
        if (!rst_n) idx <= 2'd0;
        else if (tx_pop) idx <= idx + 2'd1;
    end

    wire busy, under, own, line, crc_clr, crc_step, crc_bit;
    serialiser ser (
        .clk(clk), .rst_n(rst_n),
        .cfg_en(1'b1), .cfg_manch(1'b1), .cfg_endm(endm), .cfg_crcap(1'b0), .cfg_crccpl(1'b0), .cfg_skip(3'd0),
        .cfg_pre(1'b1), .cfg_serdiv(SD), .cfg_out_right(order),
        .start(start), .start_count(N),
        .tx_cnt(tx_cnt), .tx_full(1'b0), .tx_ready(idx != N), .tx_head(tx_head), .tx_pop(tx_pop),
        .crc(32'd0), .crc_clr(crc_clr), .crc_step(crc_step), .crc_bit(crc_bit),
        .busy(busy), .under(under), .own(own), .line(line));

    // ---- the wire, and where its edges fall in the receiver's clock period
    wire wire_lv = own ? line : idle_lv;
    reg  wire_q;
    always @(posedge clk) wire_q <= rst_n ? wire_lv : idle_lv;
    wire rise_in = wire_lv;
    wire fall_in = late ? wire_q : wire_lv;

    wire [1:0]  mode;
    wire        refused, wr, clear, ready, over, locked, idle, accept;
    wire [15:0] wdata;
    wire [3:0]  left;
    wire [10:0] words;
    receiver #(.WMAX(11'd2047)) rcv (
        .clk(clk), .rst_n(rst_n),
        .cfg_raw(1'b0), .cfg_both(both), .cfg_in_right(order), .cfg_rxgap(GAP),
        .rise_in(rise_in), .fall_in(fall_in),
        .mode_wr(mode_wr), .mode_val(fdx ? 2'd2 : 2'd1), .arm(arm), .start_req(1'b0), .ser_busy(1'b0), .buf_full(1'b0),
        .cap_wr(1'b0), .cap_fill(1'b0), .cap_drop(1'b0),          // capture mode's inputs, off here
        .mode(mode), .refused(refused), .wr(wr), .wdata(wdata), .clear(clear), .ready(ready), .over(over),
        .locked(locked), .left(left), .words(words), .idle(idle), .accept(accept));

    // ---- what came back
    reg [1:0] got;
    always @(posedge clk) begin
        if (!rst_n) got <= 2'd0;
        else if (wr && got != 2'd3) got <= got + 2'd1;
        if (rst_n) begin
            if (wr) lp1_word_is_what_was_sent: assert (got < N && wdata == ((got == 2'd0) ? w0 : w1));
            if (step == K) lp2_frame_arrives: assert (ready && got == N && words == N && left == 4'd0 && !over && !under && !busy);
        end
    end
endmodule
