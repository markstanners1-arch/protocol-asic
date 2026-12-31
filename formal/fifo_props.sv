// Properties for src/fifo_mem.v and the FIFOs in src/engine.v, attached with bind (the sources are not edited).
//
// The FIFOs (all inside the engine):
//   TX, 4 words of flip-flops (engines 1 up)                         host -> program
//   TX, 64 or 1024 words in the one-port memory behind a head register (engine 0)
//        transmit mode:  host -> program or serialiser
//        receive mode:   receiver -> host (the same buffer, the same pointers)
//        full duplex:    two rings in the one memory: FT transmit words, FR receive words, the received word passing
//                        through a one-word hold register on its way in
//   RX, 4 words of flip-flops (every engine)                         program -> host
//
// How the checker works, in counter terms. For each FIFO it keeps its own up/down counter `cnt` (up on a push, down on
// a pop, cleared when the FIFO is cleared). It also picks ONE pushed word at a time of the solver's choosing, notes its
// value `f_d` and how many words were in front of it (`ahead`), counts `ahead` down on each pop, and looks at what
// comes out when `ahead` reaches 0. Because the solver may pick any word in any run, proving it for the picked word
// proves it for every word.
//
//   FF1  level exact:   the FIFO's own count (and the level the host reads) equals pushes minus pops.
//   FF2  no overflow:   the count never passes the capacity; a host push is taken exactly when there is room
//                       (and never in receive mode); the receiver writes only when there is room.
//   FF3  no underflow:  a pop happens only when there is a word and the head is valid.
//   FF4  order kept:    the picked word comes out after exactly the words that were in front of it, unchanged.
//   FF5  one taker:     the program, the serialiser and the host never take the same head word on one clock.
//   FF6  refill:        memory FIFO: with a word waiting and the memory port free, the head is valid on the next clock.
//   MEM1 a read returns the word last written at that address; MEM2 the output holds when there is no read.
// The lines marked inv_ are the extra facts k-induction needs (where the pointers and the picked word sit).

`default_nettype none

// ------------------------------------------------------------------ the one-port memory
module fifo_mem_props #(parameter DEPTH = 64, parameter AW = 6) (
    input wire          clk,
    input wire          we,
    input wire          re,
    input wire [AW-1:0] addr,
    input wire [15:0]   wdata,
    input wire [15:0]   rdata
);
    wire [AW-1:0] fa;                   // any one address, the same all run (the solver picks it)
    reg           f_init = 1'b1;
    reg           valid = 1'b0;         // that address has been written
    reg  [15:0]   shadow;               // ... with this word
    always @(posedge clk) begin
        f_init <= 1'b0;
        if (!f_init) assume (fa == $past(fa));
        if (we && addr == fa) begin valid <= 1'b1; shadow <= wdata; end
        if (!f_init) begin
            if ($past(re && !we && addr == fa && valid)) mem1_read_last_written: assert (rdata == $past(shadow));
            if ($past(we || !re)) mem2_output_holds: assert (rdata == $past(rdata));
        end
`ifndef NOINV
        if (valid) inv_mem_shadow: assert (fifo_mem.mem[fa] == shadow);
`endif
        if (!f_init) cov_mem: cover ($past(re && !we && addr == fa && valid) && rdata == 16'hBEEF);
    end
endmodule

bind fifo_mem fifo_mem_props #(.DEPTH(DEPTH), .AW(AW)) mprops (.*);

module fifo_mem_top (
    input wire        clk,
    input wire        we_a, re_a, we_b, re_b,
    input wire [5:0]  addr_a,
    input wire [9:0]  addr_b,
    input wire [15:0] wdata_a, wdata_b,
    output wire [15:0] rdata_a, rdata_b
);
    fifo_mem #(.DEPTH(64))   m64 (.clk(clk), .we(we_a), .re(re_a), .addr(addr_a), .wdata(wdata_a), .rdata(rdata_a));
    fifo_mem #(.DEPTH(1024)) m1k (.clk(clk), .we(we_b), .re(re_b), .addr(addr_b), .wdata(wdata_b), .rdata(rdata_b));
endmodule

// ------------------------------------------------------------------ one FIFO seen from outside
module fifo_chan #(parameter COVFULL = 1) (
    input wire        clk,
    input wire        ok,               // a reset has happened: the checks are live
    input wire        clr,              // the FIFO is emptied on this clock
    input wire        push,
    input wire [15:0] din,
    input wire        pop,
    input wire [15:0] head,
    input wire        head_valid,
    input wire [10:0] level,            // what the design reports
    input wire [10:0] cap,
    output reg [10:0] cnt = 11'd0,
    output reg        trk = 1'b0,       // a word is being followed
    output reg [10:0] ahead,
    output reg [15:0] f_d
);
    wire pick;                          // free: follow the word pushed on this clock
    reg  deep;                          // the followed word had at least two words in front of it
    always @(posedge clk) begin
        if (clr) begin cnt <= 11'd0; trk <= 1'b0; end
        else begin
            cnt <= cnt + {10'd0, push} - {10'd0, pop};
            if (!trk && push && pick) begin
                trk <= 1'b1; f_d <= din; ahead <= cnt - {10'd0, pop}; deep <= (cnt - {10'd0, pop}) >= 11'd2;
            end else if (trk && pop) begin
                if (ahead == 11'd0) trk <= 1'b0; else ahead <= ahead - 11'd1;
            end
        end
        if (ok) begin
            ff1_level_exact: assert (level == cnt);
            ff2_no_overflow: assert (cnt <= cap && !(push && !clr && cnt == cap));
            if (pop) ff3_no_underflow: assert (cnt != 11'd0 && head_valid);
            if (trk && pop && ahead == 11'd0) ff4_order_kept: assert (head == f_d);
`ifndef NOINV
            if (trk) inv_ahead: assert (ahead < cnt);
`endif
            cov_word_through: cover (trk && pop && ahead == 11'd0 && deep);
            if (COVFULL) cov_full: cover (cnt == cap);
        end
    end
endmodule

// ------------------------------------------------------------------ the engine's FIFOs
module engine_fifo_props #(
    parameter SER = 0, parameter TXDEPTH = 4, parameter TAW = 2, parameter FT = 2, parameter FR = 2, parameter FTW = 1
) (
    input wire           clk,
    input wire           rst_n,
    input wire           host_push,
    input wire [15:0]    host_push_data,
    input wire           host_pop,
    input wire [15:0]    host_pop_data,
    input wire [10:0]    tx_level,
    input wire [2:0]     rx_level,
    input wire           host_push_ok,
    input wire           host_pop_ok,
    input wire           tx_pop,
    input wire           tx_pop_eng,
    input wire           ser_pop,
    input wire           bpop_ok,
    input wire [15:0]    tx_head,
    input wire           tx_ready,
    input wire [10:0]    tx_cnt,
    input wire [TAW-1:0] tx_rd,
    input wire [TAW-1:0] tx_wr,
    input wire           rx_only,
    input wire           fdx,
    input wire           rcv_wr,
    input wire [15:0]    rcv_wdata,
    input wire           rcv_accept,
    input wire           rcv_clear,
    input wire           rb_pop,
    input wire [15:0]    rb_head,
    input wire           rb_ready,
    input wire [10:0]    rb_level,
    input wire           rx_held,
    input wire           rx_push_eng,
    input wire [15:0]    rx_push_data,
    input wire [2:0]     rx_cnt,
    input wire [1:0]     rx_rd,
    input wire [1:0]     rx_wr,
    input wire [15:0]    rxm [0:3],
    input wire           ser_busy,
    input wire           cap_wr,          // v1.0, capture (mode 3): a PUSH wrote the buffer this clock
    input wire           cap_drop,
    input wire [15:0]    isr,
    input wire [1:0]     mode,
    input wire           tx_accept,
    input wire           por_n,
    input wire           mode_wr
);
    localparam [10:0] FT_N = FT, FR_N = FR, TXD_N = TXDEPTH;

    reg f_init = 1'b1;
    reg f_ok = 1'b0;
    always @(posedge clk) begin
        f_init <= 1'b0;
        if (f_init) assume (!rst_n);
        if (!rst_n) f_ok <= 1'b1;
    end
    always @(*) por_is_reset: assume (por_n || !rst_n);     // the chip's reset holds every engine's reset (cluster.v)

    // ---- the TX FIFO (in receive mode: the receive buffer)
    wire        arm_only = rcv_clear && !rcv_accept;
    wire        tx_clr   = !rst_n || rcv_accept || (arm_only && rx_only);
    // in capture mode the program's PUSH writes the buffer too (the word is ISR)
    wire        tx_push  = host_push_ok || (!fdx && (rcv_wr || cap_wr));
    wire [15:0] tx_din   = host_push_ok ? host_push_data : cap_wr ? isr : rcv_wdata;
    wire [10:0] tx_cap   = fdx ? FT_N : TXD_N;
    wire [10:0] txc, txa;
    wire        txt;
    wire [15:0] txd;
    fifo_chan tx (.clk(clk), .ok(f_ok), .clr(tx_clr), .push(tx_push), .din(tx_din), .pop(tx_pop), .head(tx_head),
                  .head_valid(tx_ready), .level(tx_level), .cap(tx_cap), .cnt(txc), .trk(txt), .ahead(txa), .f_d(txd));

    // ---- the RX FIFO
    wire [10:0] rxc, rxa;
    wire        rxt;
    wire [15:0] rxd;
    fifo_chan rxq (.clk(clk), .ok(f_ok), .clr(!rst_n), .push(rx_push_eng), .din(rx_push_data), .pop(host_pop_ok),
                   .head(host_pop_data), .head_valid(rx_cnt != 3'd0), .level({8'd0, rx_level}), .cap(11'd4),
                   .cnt(rxc), .trk(rxt), .ahead(rxa), .f_d(rxd));

    always @(posedge clk) if (f_ok) begin
        // a stopped engine takes nothing (rst_n), and says so to the FIFO patch (tx_accept)
        ff2_push_iff_room: assert (host_push_ok == (host_push && rst_n && txc != tx_cap && !rx_only));
        ff2_accept_iff_room: assert (tx_accept == (rst_n && txc != tx_cap && !rx_only));
        // v1.0, capture: a captured word or a dropped one only in capture mode, never both, a write only with room
        cap0_only_in_capture: assert (!(cap_wr || cap_drop) || mode == 2'd3);
        cap0_write_or_drop: assert (!(cap_wr && cap_drop) && !(cap_wr && txc == tx_cap));
        ff3_pop_iff_word: assert (host_pop_ok == (host_pop && rxc != 11'd0));
        ff5_one_taker: assert (!(tx_pop_eng && ser_pop) && !(tx_pop_eng && bpop_ok) && !(ser_pop && bpop_ok));
`ifndef NOINV
        inv_rx_only_idle: assert (!(rx_only && ser_busy));
        inv_rx_cnt: assert (rx_cnt <= 3'd4 && (rx_wr - rx_rd) == rx_cnt[1:0]);
        if (rxt) inv_rx_word: assert (rxm[rx_rd + rxa[1:0]] == rxd);
`endif
    end

    generate if (TXDEPTH < 64) begin : ff
        // ---- flip-flop TX FIFO
        wire [TAW-1:0] ta = tx_rd + txa[TAW-1:0];
        always @(posedge clk) if (f_ok) begin
            ff6_ready_iff_word: assert (tx_ready == (tx_cnt != 11'd0));
`ifndef NOINV
            inv_tx_cnt: assert (tx_cnt <= TXD_N && (tx_wr - tx_rd) == tx_cnt[TAW-1:0]);
            if (txt) inv_tx_word: assert (tx_ff.txm[ta] == txd);
`endif
        end
    end else begin : mem
        // ---- memory TX FIFO behind a head register, and the full-duplex receive ring
        wire        hv   = tx_mem.tx_hv;
        wire        rdl  = tx_mem.rd_last;
        wire        rbhv = tx_mem.rb_hv;
        wire        rbdl = tx_mem.rbd_last;
        wire        hwv  = tx_mem.hw_v;
        wire [15:0] hwd  = tx_mem.hw_d;
        wire [10:0] rbcnt = tx_mem.rb_cnt;
        wire [TAW-1:0] rbrd = tx_mem.rb_rd;
        wire [TAW-1:0] rbwr = tx_mem.rb_wr;
        wire        hold_free = tx_mem.hold_free;
        wire        want_t = tx_mem.want_t;
        wire        port_busy = host_push_ok || hold_free || (!fdx && (rcv_wr || cap_wr));
        wire [10:0] unread   = tx_cnt - {10'd0, hv};
        wire [10:0] unread_r = rbcnt - {10'd0, rbhv};

        // the receive ring (full duplex): hold register, then the ring, then its head register
        wire        rb_clr  = !rst_n || rcv_accept || (arm_only && fdx);
        wire        rb_push = fdx && rcv_wr;
        wire [10:0] rbc, rba;
        wire        rbt;
        wire [15:0] rbd;
        fifo_chan #(.COVFULL(0)) rb (.clk(clk), .ok(f_ok), .clr(rb_clr), .push(rb_push), .din(rcv_wdata), .pop(rb_pop), .head(rb_head),
                      .head_valid(rb_ready), .level(rb_level + {10'd0, rx_held}), .cap(FR_N),
                      .cnt(rbc), .trk(rbt), .ahead(rba), .f_d(rbd));

        // where the picked words sit in the memory
        wire [10:0]    t_idx = txa - {10'd0, hv};                      // place among the unread transmit words
        wire [TAW-1:0] t_adr = fdx ? {{(TAW-FTW){1'b0}}, tx_rd[FTW-1:0] + t_idx[FTW-1:0]} : tx_rd + t_idx[TAW-1:0];
        wire [11:0]    r_sum = {1'b0, {(11-TAW){1'b0}}, rbrd} + {1'b0, rba} - {11'd0, rbhv};
        wire [11:0]    r_off = (r_sum >= {1'b0, FR_N}) ? r_sum - {1'b0, FR_N} : r_sum;
        wire [TAW-1:0] r_adr = FT_N[TAW-1:0] + r_off[TAW-1:0];
        wire [11:0]    r_dif = (rbwr >= rbrd) ? {{(12-TAW){1'b0}}, rbwr - rbrd}
                                              : {{(12-TAW){1'b0}}, rbwr} + {1'b0, FR_N} - {{(12-TAW){1'b0}}, rbrd};

        // MC1 (new for v1.0, on the whole engine): the direction (transmit, receive, full duplex, capture) holds
        // while a frame is going out: a keyed mode write made while the serialiser is busy is refused (RXSTAT's
        // refused bit set), the mode stays, and the buffer is not emptied under the frame.
        if (SER) begin : mc
            always @(posedge clk) if (f_ok && !f_init && $past(f_ok && rst_n) && rst_n) begin
                if ($past(ser_busy)) mc1_mode_holds_while_sending: assert (mode == $past(mode));
                if ($past(ser_busy && mode_wr)) mc1_refused_while_sending: assert (with_rx.r_refused && !$past(rcv_accept));
                cov_refused_while_sending: cover ($past(ser_busy && mode_wr));
                cov_captured: cover (cap_wr && txc == 11'd2);
            end
        end
        always @(posedge clk) if (f_ok) begin
            if (fdx && rcv_wr) ff2_ring_room: assert (rbc < FR_N && (!hwv || hold_free));
            if (!f_init && $past(f_ok && !tx_clr && tx_cnt != 11'd0 && !tx_ready && !port_busy))
                ff6_head_refills: assert (tx_ready);
            if (!f_init && $past(f_ok && !rb_clr && fdx && rbcnt != 11'd0 && !rb_ready && !port_busy && !want_t))
                ff6_ring_head_refills: assert (rb_ready);
`ifndef NOINV
            inv_m_cnt: assert (tx_cnt <= tx_cap && (!hv || tx_cnt != 11'd0) && (!rdl || hv));
            if (!fdx) inv_m_ptr: assert ((tx_wr - tx_rd) == unread[TAW-1:0]);
            else      inv_m_ptr_fdx: assert ({1'b0, tx_wr} < FT_N && {1'b0, tx_rd} < FT_N
                                             && (tx_wr[FTW-1:0] - tx_rd[FTW-1:0]) == unread[FTW-1:0]);
            if (txt) begin
                if (txa == 11'd0 && hv) inv_m_head: assert (tx_head == txd);
                else                    inv_m_word: assert (tx_mem.txmem.mem[t_adr] == txd);
            end
            inv_m_one_read: assert (!(rdl && rbdl));
            if (!fdx) inv_ring_idle: assert (rbcnt == 11'd0 && !rbhv && !hwv && !rbdl && rbrd == 0 && rbwr == 0);
            inv_ring_cnt: assert (rbcnt + {10'd0, hwv} <= FR_N && (!rbhv || rbcnt != 11'd0) && (!rbdl || rbhv));
            inv_ring_ptr: assert ({1'b0, rbrd} < FR_N && {1'b0, rbwr} < FR_N
                                  && (r_dif == {1'b0, unread_r} || (r_dif == 12'd0 && unread_r == FR_N)));
            if (rbt) begin
                if (hwv && rba == rbc - 11'd1) inv_ring_hold: assert (hwd == rbd);
                else if (rba == 11'd0 && rbhv) inv_ring_head: assert (rb_head == rbd);
                else                           inv_ring_word: assert (tx_mem.txmem.mem[r_adr] == rbd);
            end
`endif
        end
    end endgenerate
endmodule

bind engine engine_fifo_props #(.SER(SER), .TXDEPTH(TXDEPTH), .TAW(TAW), .FT(FT), .FR(FR), .FTW(FTW)) fprops (.*);

// the top for the proof: one engine, every input free (any program, any host activity, any settings)
module fifo_top #(parameter SER = 0, parameter TXDEPTH = 4) (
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
    engine #(.SER(SER), .TXDEPTH(TXDEPTH), .CRC(0)) dut (.*);
endmodule
