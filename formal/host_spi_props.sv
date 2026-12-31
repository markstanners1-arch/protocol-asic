// Properties for src/host_spi.v, attached with bind (the source is not edited).
//
// The checker keeps its own plain copy of what the host has clocked in: a 16-bit shift register for the command word,
// a second one for the data word in progress, two bit counters, and the address it expects the port to be at (the
// command's register number, stepped on after each word, except the three ports, which stay: the two FIFO addresses 0x26 and
// 0x27 and PDATA 0x01 (a program is loaded as one burst).
// Edges are taken where the port takes them: after its two-flip-flop synchronisers (cs_active, sck_rise, sck_fall).
//
//   HS1  a write strobe goes to the register the command named: when `wr` pulses, the engine, cluster and register
//        numbers are the command's (the register stepped on once per earlier word), the transaction is a write, and
//        `wdata` is exactly the 16 bits just clocked in.
//   HS2  strobes are exact: `wr` pulses for one clock after the 16th bit of each data word of a write and at no other
//        time; `pop` likewise for a read; `rd` pulses one clock after a read command and one clock after each `pop`.
//        So nothing is written, fetched or popped before a whole command has arrived, or in the wrong kind of transfer.
//   HS3  a read strobe and a pop name the register the command named (stepped on the same way).
//   HS4  MISO rests at 0 whenever CS (after the synchroniser) was high on the clock before. (The chip's MISO pin is an
//        ordinary push-pull output, not a tri-state: it is never left floating and is not shared with another device.)
//   HS5  MISO only ever changes on the clock after a falling SCK edge (or when CS goes high).
//   HS6  read data (bounded, task `rdata`): with SCK no faster than MINH clocks per half period, each bit the host
//        samples on a rising edge of a read is the matching bit of the word that was on `rdata` at the `rd` strobe.
// The lines marked inv_ are the extra facts k-induction needs (the port's counters agree with the checker's).

`default_nettype none

module host_spi_props #(parameter MINH = 0) (   // MINH > 0: assume SCK holds each level for at least MINH clocks
    input wire        clk,
    input wire        rst_n,
    input wire        cs_n,
    input wire        sck,
    input wire        mosi,
    input wire        miso,
    input wire        wr,
    input wire        rd,
    input wire        pop,
    input wire [5:0]  clu,
    input wire [2:0]  eng,
    input wire [5:0]  addr,
    input wire [15:0] wdata,
    input wire [15:0] rdata,
    input wire        cs_active,
    input wire        sck_rise,
    input wire        sck_fall,
    input wire        mosi_bit,
    input wire        in_cmd,
    input wire [3:0]  bitn,
    input wire [15:0] shin,
    input wire        is_read,
    input wire [15:0] shout,
    input wire        rd_next
);
    reg f_init = 1'b1;
    reg f_ok = 1'b0;
    always @(posedge clk) begin
        f_init <= 1'b0;
        if (f_init) assume (!rst_n);
        if (!rst_n) f_ok <= 1'b1;
    end

    // ---- the checker's own copy of the transfer
    reg        g_done;                  // the command word is complete
    reg [4:0]  g_nbit;                  // command bits so far
    reg [15:0] g_cmd;
    reg [3:0]  g_wbit;                  // bits so far in the data word in progress
    reg [15:0] g_word;
    reg [5:0]  g_addr;
    reg        g_ce, g_we, g_pe;        // last clock: command completed / data word completed / pop was high
    reg [7:0]  g_words;                 // data words completed (for the cover points)
    wire [5:0] g_next = (g_addr == 6'h26 || g_addr == 6'h27 || g_addr == 6'h01) ? g_addr : g_addr + 6'd1;   // PDATA stays
    always @(posedge clk) begin
        g_ce <= 1'b0; g_we <= 1'b0;
        g_pe <= pop && cs_active && rst_n;
        if (!rst_n || !cs_active) begin
            g_done <= 1'b0; g_nbit <= 5'd0; g_cmd <= 16'd0; g_wbit <= 4'd0; g_word <= 16'd0; g_words <= 8'd0;
        end else begin
            if (sck_rise) begin
                if (!g_done) begin
                    g_cmd <= {g_cmd[14:0], mosi_bit}; g_nbit <= g_nbit + 5'd1;
                    if (g_nbit == 5'd15) begin
                        g_done <= 1'b1; g_ce <= 1'b1; g_addr <= {g_cmd[4:0], mosi_bit}; g_wbit <= 4'd0; g_word <= 16'd0;
                    end
                end else begin
                    g_word <= {g_word[14:0], mosi_bit}; g_wbit <= g_wbit + 4'd1;
                    if (g_wbit == 4'd15) begin g_we <= 1'b1; if (g_words != 8'hFF) g_words <= g_words + 8'd1; end
                end
            end
            if (g_we) g_addr <= g_next;
        end
    end

    wire [15:0] m_cmd  = (16'd1 << g_nbit[3:0]) - 16'd1;        // the bits clocked in so far
    wire [15:0] m_word = (16'd1 << g_wbit) - 16'd1;

    always @(posedge clk) if (f_ok) begin
        if (wr) hs1_write_goes_where_addressed:
            assert (g_done && !g_cmd[15] && eng == g_cmd[14:12] && clu == g_cmd[11:6] && addr == g_addr && wdata == g_word);
        hs2_wr_exact:  assert (wr  == (g_we && !g_cmd[15]));
        hs2_pop_exact: assert (pop == (g_we &&  g_cmd[15]));
        hs2_rd_exact:  assert (rd  == ((g_ce && g_cmd[15]) || g_pe));
        if (rd || pop) hs3_read_goes_where_addressed:
            assert (g_cmd[15] && eng == g_cmd[14:12] && clu == g_cmd[11:6] && addr == g_addr);
        if (!f_init && !$past(cs_active)) hs4_miso_rests_low: assert (miso == 1'b0);
        if (!f_init && $past(rst_n) && miso != $past(miso)) hs5_miso_moves_after_fall: assert ($past(sck_fall) || !$past(cs_active));
`ifndef NOINV
        inv_phase: assert (in_cmd == !g_done && (!g_we || g_done) && (!g_ce || g_done) && rd_next == pop);
        if (!g_done) inv_cmd_bits: assert (g_nbit <= 5'd15 && bitn == g_nbit[3:0] && ((shin ^ g_cmd) & m_cmd) == 16'd0);
        else begin
            inv_word_bits: assert (bitn == g_wbit && ((shin ^ g_word) & m_word) == 16'd0);
            inv_fields: assert (is_read == g_cmd[15] && eng == g_cmd[14:12] && clu == g_cmd[11:6] && addr == g_addr);
        end
        if (g_we) inv_word_edge: assert (g_wbit == 4'd0);
`endif
        cov_two_writes: cover (wr && g_words == 8'd2 && addr == 6'h22 && wdata == 16'hA5C3);
        cov_read_pop:   cover (pop && eng == 3'd5 && addr == 6'h27);
    end

    // ---- HS6, bounded: the bits on MISO are the word fetched at the rd strobe
    generate if (MINH > 0) begin : rdata_chk
        reg [3:0]  run = 4'd1;          // clocks SCK has sat at its present level
        reg        sck_q;
        reg [15:0] g_cur;               // the word on rdata at the last rd strobe
        reg        g_two;
        always @(posedge clk) begin
            sck_q <= sck;
            if (!f_init) begin
                if (sck != sck_q) assume (run >= MINH);
                run <= (sck != sck_q) ? 4'd1 : ((run == 4'd15) ? run : run + 4'd1);
            end
            if (rd) g_cur <= rdata;
            if (f_ok && cs_active && sck_rise && g_done && g_cmd[15])
                hs6_read_bits: assert (miso == g_cur[4'd15 - g_wbit]);
            if (f_ok) cov_read_second_word: cover (cs_active && sck_rise && g_done && g_cmd[15] && g_words == 8'd1 && g_wbit == 4'd3);
        end
    end endgenerate
endmodule

bind host_spi host_spi_props #(.MINH(`HS_MINH)) props (.*);

// the top for the proof: every pin and the register bus's read data free
module host_spi_top (
    input wire        clk,
    input wire        rst_n,
    input wire        cs_n,
    input wire        sck,
    input wire        mosi,
    input wire [15:0] rdata
);
    wire        miso, wr, rd, pop;
    wire [5:0]  clu, addr;
    wire [2:0]  eng;
    wire [15:0] wdata;
    host_spi dut (.*);
endmodule
