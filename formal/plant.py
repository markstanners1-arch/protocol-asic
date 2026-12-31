"""Planted bugs for the formal proofs: python plant.py <name> <work folder with a copy of src/> <block>.
Each is one text replacement in the COPY, never in src/. The text must match exactly once, so a bug cannot silently
fail to go in. run.sh calls this when BUG=<name> is set; bugs.txt names the check that must catch each one."""
import os, sys

BUGS = {
    # name: (file, old text, new text, what it is)
    'gf_wrong_channel': (
        'glitch_filter.v',
        'out[i] <= in[i];',
        'out[0] <= in[i];',
        "every input's count drives output 0 in place of its own output",
    ),
    'gf_no_restart': (
        'glitch_filter.v',
        "if (in[i] == out[i]) begin\n                    cnt[i] <= 4'd0;",
        "if (1'b0) begin\n                    cnt[i] <= 4'd0;",
        'the count is not cleared when a pulse goes away, so short pulses add up',
    ),
    'gf_slow_tick': (
        'glitch_filter.v',
        "(15'd1 << p) - 15'd1",
        "(15'd2 << p) - 15'd1",
        'the prescaler ticks half as often as the setting says',
    ),
    'gf_reset_high': (
        'glitch_filter.v',
        "out <= {WIDTH{1'b0}};",
        "out <= {WIDTH{1'b1}};",
        'the outputs come out of reset high',
    ),
    'fm_wrong_addr': (
        'fifo_mem.v',
        'if (we)      mem[addr] <= wdata;',
        "if (we)      mem[addr ^ 1'b1] <= wdata;",
        'a write lands on the neighbouring address',
    ),
    'fm_read_always': (
        'fifo_mem.v',
        'else if (re) q <= mem[addr];',
        'else         q <= mem[addr];',
        'the output follows the address without a read strobe',
    ),
    'ff_level': (
        'engine.v',
        "tx_cnt  <= tx_cnt + {10'd0, wt} - {10'd0, tx_pop};",
        "tx_cnt  <= tx_cnt + {10'd0, wt};",
        'the TX count is not taken down on a pop',
    ),
    'ff_fdx_full': (
        'engine.v',
        'wire   tx_full       = fdx ? (tx_cnt == FT_N) : (tx_cnt == TXD_N);',
        'wire   tx_full       = (tx_cnt == TXD_N);',
        "in full duplex the transmit ring uses the whole buffer's full mark",
    ),
    'ff_pull_empty': (
        'engine.v',
        'end else if (!tx_ready || ser_busy || rx_only) begin',
        'end else if (ser_busy || rx_only) begin',
        'PULL takes a word without checking the head is valid',
    ),
    'ff_no_hold': (
        'engine.v',
        'if (rd_last) hold <= mq;',
        "if (1'b0) hold <= mq;",
        'the head word is never copied from the memory output into its register',
    ),
    'ff_ring_addr': (
        'engine.v',
        'hold_free ? (FT_A + rb_wr) :',
        'hold_free ? rb_wr :',
        "full duplex: the received word is written into the transmit ring's part of the memory",
    ),
    'ff_rxq_addr': (
        'engine.v',
        'rxm[rx_wr] <= rx_push_data;',
        'rxm[rx_rd] <= rx_push_data;',
        'the RX FIFO writes at its read pointer',
    ),
    'ff_ff4_skip': (
        'engine.v',
        "if (tx_pop) tx_rd <= tx_rd + 1'b1;",
        "if (tx_pop) tx_rd <= tx_rd + 2'd2;",
        "the 4-word TX FIFO's read pointer steps by two",
    ),
    'ff_pull_busy': (
        'engine.v',
        'end else if (!tx_ready || ser_busy || rx_only) begin',
        'end else if (!tx_ready || rx_only) begin',
        'PULL is allowed while the serialiser is sending',
    ),
    'ff_refill_starved': (
        'engine.v',
        'wire        re_t = rst_n && (fdx ? (!busy_f && want_t) : (!we && want_t));',
        'wire        re_t = rst_n && (fdx ? (!busy_f && want_t && !want_r) : (!we && want_t));',
        "full duplex: the transmit head waits behind the receive ring's head",
    ),
    'hs_wrong_engine': (
        'host_spi.v',
        'eng     <= shin[13:11];',
        'eng     <= shin[12:10];',
        'the engine number is taken from the wrong three command bits',
    ),
    'hs_addr_step': (
        'host_spi.v',
        "(addr == TXFIFO || addr == RXFIFO || addr == PDATA) ? addr : addr + 6'd1;",
        "addr + 6'd1;",
        'the address steps on after a FIFO or PDATA word too',
    ),
    'hs_write_in_read': (
        'host_spi.v',
        'if (!is_read) begin',
        "if (1'b1) begin",
        'a read transfer also pulses the write strobe',
    ),
    'hs_early_pop': (
        'host_spi.v',
        "end else if (!in_cmd && bitn == 4'd15) begin",
        "end else if (!in_cmd && bitn == 4'd14) begin",
        'a word is taken as complete one bit early',
    ),
    'hs_miso_idle': (
        'host_spi.v',
        "in_cmd <= 1'b1; bitn <= 4'd0; shin <= 16'd0; shout <= 16'd0;",
        "in_cmd <= 1'b1; bitn <= 4'd0; shin <= 16'd0;",
        'the output shift register is not cleared when CS goes high',
    ),
    'hs_miso_on_rise': (
        'host_spi.v',
        'if (sck_fall) begin',
        'if (sck_rise) begin',
        'MISO moves on the rising SCK edge',
    ),
    'hs_load_late': (
        'host_spi.v',
        "if (rd) begin nextw <= rdata; have_next <= 1'b1; end",
        "if (rd) begin nextw <= {rdata[14:0], 1'b0}; have_next <= 1'b1; end",
        'the fetched word is loaded shifted by one bit',
    ),
    'pb_highest_wins': (
        'cluster.v',
        'for (m = NENG - 1; m >= 0; m = m - 1) begin          // highest first, so the lowest has the last word',
        'for (m = 0; m < NENG; m = m + 1) begin',
        'the pin mux walks the engines the other way, so the highest engine wins',
    ),
    'pb_irq_one_slot': (
        'cluster.v',
        'irq     = irq | slot_rx[m];',
        'irq     = slot_rx[m];',
        'IRQ looks at one slot only',
    ),
    'pb_empty_slot': (
        'cluster.v',
        "default: rdata = eng_ok ? slot_rdata[eng] : 16'd0;",
        'default: rdata = slot_rdata[eng[1:0]];',
        "an unpopulated slot reads back another slot's registers",
    ),
    'pb_decode_addr': (
        'cluster.v',
        "6'h22: r_wrap   <= wdata;",
        "6'h22, 6'h3A: r_wrap   <= wdata;",
        'a second address also writes the WRAP register',
    ),
    'pb_no_slot_sel': (
        'cluster.v',
        'wire wr_s = wr && sel;',
        'wire wr_s = wr;',
        'a write goes to every slot, whatever the engine number',
    ),
    'pb_prog_running': (
        'cluster.v',
        "wire       pd_wr = wr_s && addr == 6'h01 && !run && !clearing;",
        "wire       pd_wr = wr_s && addr == 6'h01 && !clearing;",
        'program words can be written while the engine runs',
    ),
    'se_no_mid_edge': (
        'serialiser.v',
        '(cfg_manch ? (half ? raw : ~raw) : raw)',
        '(cfg_manch ? (half ? raw : raw ^ sh[3]) : raw)',
        'the first half-bit is not always the inverse of the bit',
    ),
    'se_early_start': (
        'serialiser.v',
        "if (({5'd0, tx_cnt} >= words || tx_full) && tx_ready) begin",
        'if (tx_ready) begin',
        'the frame starts as soon as one word is in the FIFO',
    ),
    'se_no_under': (
        'serialiser.v',
        "else begin n_busy = 1'b0; n_under = 1'b1; end",
        "else begin n_busy = 1'b0; end",
        'an underrun stops the frame without setting the flag',
    ),
    'se_bit_order': (
        'serialiser.v',
        'wire        cur_bit  = cfg_out_right ? sh[0] : sh[15];',
        'wire        cur_bit  = cfg_out_right ? sh[0] : sh[14];',
        'MSB-first sends from bit 14',
    ),
    'se_pull_not_ready': (
        'serialiser.v',
        "if (tx_ready) do_load = 1'b1;",
        "if (1'b1) do_load = 1'b1;",
        'the next word is pulled whether or not the head is ready',
    ),
    'se_half_long': (
        'serialiser.v',
        "if (first) n_pre = cfg_pre ? 7'd64 : 7'd0;",
        "if (first) begin n_pre = cfg_pre ? 7'd64 : 7'd0; n_divc = cfg_serdiv + 16'd1; end",
        'the first half-bit of a frame is one clock long',
    ),
    'se_end_short': (
        'serialiser.v',
        "localparam [4:0] END_HALF_BITS = 5'd6;",
        "localparam [4:0] END_HALF_BITS = 5'd5;",
        'the end marker is 5 half-bits',
    ),
    'rx_write_full': (
        'receiver.v',
        "else begin wr = 1'b1; wdata = n_sh; if (n_words != WMAX) n_words = n_words + 11'd1; end",
        "begin wr = 1'b1; wdata = n_sh; if (n_words != WMAX) n_words = n_words + 11'd1; end",
        'a whole word is written even when the buffer is full',
    ),
    'rx_mode_busy': (
        'receiver.v',
        'assign accept = mode_wr && idle;',
        'assign accept = mode_wr;',
        'a mode change is taken while a frame is coming in or going out',
    ),
    'rx_clear_state': (
        'receiver.v',
        'armed <= do_arm; st <= IDLE;',
        'armed <= do_arm; st <= st;',
        'an arm clears the flags but leaves the state machine where it was',
    ),
    'rx_count': (
        'receiver.v',
        "wdata = w; if (n_words != WMAX) n_words = n_words + 11'd1; end",
        'wdata = w; end',
        'a partial last word is written but not counted',
    ),
    'rx_over_spurious': (
        'receiver.v',
        'n_over = over;',
        "n_over = over | (armed && bits == 4'd7);",
        'the overrun flag goes up half-way through a word, full or not',
    ),
    'lp_rx_polarity': (
        'receiver.v',
        'tb = s;',
        'tb = ~s;',
        'the receiver reads a rising mid-bit edge as 0',
    ),
    'lp_rx_shift': (
        'receiver.v',
        'n_sh = cfg_in_right ? {tb, n_sh[15:1]} : {n_sh[14:0], tb};',
        'n_sh = cfg_in_right ? {n_sh[14:0], tb} : {tb, n_sh[15:1]};',
        'the receiver shifts the other way for each bit order',
    ),
    'lp_rx_gap': (
        'receiver.v',
        'end else if (is_edge && n_gap >= cfg_rxgap) begin',
        'end else if (is_edge) begin',
        'the receiver takes every edge, the ones between bit cells too',
    ),
    'lp_no_sfd': (
        'serialiser.v',
        "wire       pre_bit = (pre == 7'd1) || !pre[0];",
        'wire       pre_bit = !pre[0];',
        'the hardware preamble ends 1 0 in place of 1 1 (no start-of-frame mark)',
    ),
    'lp_manch_inverted': (
        'serialiser.v',
        '(cfg_manch ? (half ? raw : ~raw) : raw)',
        '(cfg_manch ? (half ? ~raw : raw) : raw)',
        'Manchester sends the bit first and its inverse second',
    ),
    'r1_side_dir': (
        'engine.v',
        'if (sen && cfg_side_dir)\n',
        'if (sen)\n',
        'side-set writes directions even when side_dir is 0',
    ),
    'r1_set_count': (
        'engine.v',
        "pw_dir = 1'b1; pw_base = cfg_set_base; pw_count = {2'b0, cfg_set_count};",
        "pw_dir = 1'b1; pw_base = cfg_set_base; pw_count = 5'd5;",
        'SET pindirs writes 5 pins whatever set_count says',
    ),
    'r1c_no_release': (
        'engine.v',
        'oval <= 0; dir_q <= 0;',
        'oval <= 0;',
        'stopping the engine does not clear its pin directions',
    ),
    'r2_mask_wide': (
        'engine.v',
        "pw_m = rotl32((32'd1 << pw_count) - 32'd1, pw_base);",
        "pw_m = rotl32((32'd2 << pw_count) - 32'd1, pw_base);",
        "the pin writer's mask is one pin too wide",
    ),
    'r2_side_base': (
        'engine.v',
        'n_out_dir = wr_bits(n_out_dir, cfg_side_base,',
        "n_out_dir = wr_bits(n_out_dir, cfg_side_base + 5'd1,",
        'side-set directions land one pin above side_base',
    ),
    'r3_wrap8': (
        'engine.v',
        "((pc == cfg_wrap_top[5:0]) ? cfg_wrap_bottom[5:0] : pc + 6'd1)",
        "(({2'b0, pc} == cfg_wrap_top) ? cfg_wrap_bottom[5:0] : pc + 6'd1)",
        'wrap_top compared in 8 bits, not modulo 64 (a top of 64 or more never wraps)',
    ),
    'r3_fault': (
        'engine.v',
        "do_jump = 1'b1; jaddr = cfg_fault_addr;",
        "do_jump = 1'b1; jaddr = cfg_fault_addr + 8'd1;",
        'a timed-out WAIT lands one word after fault_addr',
    ),
    'r4_pdata_run': (
        'cluster.v',
        "wire       pd_wr = wr_s && addr == 6'h01 && !run && !clearing;",
        "wire       pd_wr = wr_s && addr == 6'h01 && !clearing;",
        "the program store's write strobe is not gated by RUN",
    ),
    'r4_half_run': (
        'cluster.v',
        "6'h01: if (!run && !clearing) begin",
        "6'h01: if (!clearing) begin",
        'a PDATA write while running still steps the half-word order and PADDR',
    ),
    'r5_no_count': (
        'engine.v',
        "if (a[14]) n_y = y - 16'd1;",
        "if (1'b0) n_y = y - 16'd1;",
        'the timeout never counts Y down',
    ),
    'r5_late': (
        'engine.v',
        "if (a[14] && y == 16'd0) begin",
        "if (a[14] && y == 16'hFFFF) begin",
        'the timeout fires one tick late (at Y = 0xFFFF, after Y = 0)',
    ),
    'r6_clear_wins': (
        'cluster.v',
        'flags <= (flags & ~fclr_all) | fset_all;',
        'flags <= (flags | fset_all) & ~fclr_all;',
        'a clear beats a set in the same clock',
    ),
    'r6_host_clr': (
        'cluster.v',
        "fclr_all = wr_flags ? wdata[15:8] : 8'd0;",
        "fclr_all = 8'd0;",
        "the host's FLAGS write cannot clear",
    ),
    'listen_ignored': (
        'engine.v',
        "assign out_dir = cfg_listen ? 32'd0 : dir_q;",
        'assign out_dir = dir_q;',
        'LISTEN does nothing',
    ),
    'stopped_flags': (
        'engine.v',
        "if (!rst_n) begin flag_set = 8'd0; flag_clr = 8'd0; e_set = 3'd0; end",
        '',
        "a stopped engine's decode reaches the flags again",
    ),
    'patch_into_stopped': (
        'engine.v',
        'assign tx_accept     = rst_n && !tx_full && !rx_only;',
        'assign tx_accept     = !tx_full && !rx_only;',
        "a stopped engine accepts the patch's word (and loses it)",
    ),
    'patch_wait_no_err': (
        'cluster.v',
        ' || pwait[g]',
        '',
        'a word waiting for a stopped engine sets no ERR bit',
    ),
    'err_lost_on_stop': (
        'engine.v',
        "if (!por_n) err <= 3'd0;",
        "if (!rst_n) err <= 3'd0;",
        'ERR cleared whenever the engine is stopped',
    ),
    'clear_writes_1': (
        'cluster.v',
        "wire [15:0] pwdata = clearing ? 16'd0 : wdata;",
        "wire [15:0] pwdata = clearing ? 16'd1 : wdata;",
        'the power-on clear writes 1, not 0',
    ),
    'paddr_in_clear': (
        'cluster.v',
        "if (clearing) r_paddr <= r_paddr + 6'd1;",
        "if (clearing && !(wr_s && addr == 6'h00)) r_paddr <= r_paddr + 6'd1;",
        'a host PADDR write is taken while the clear runs (the clear loses its place)',
    ),
    'pdata_in_clear': (
        'cluster.v',
        "6'h01: if (!run && !clearing) begin",
        "6'h01: if (!run) begin",
        'a PDATA high half is taken while the clear runs (the clear writes it into the store)',
    ),
    'clear_skips': (
        'cluster.v',
        "else if (clearing) clr_cnt <= clr_cnt + 7'd1;",
        "else if (clearing) clr_cnt <= clr_cnt + 7'd2;",
        'the power-on clear skips every other word',
    ),
    'run_in_clear': (
        'cluster.v',
        'if (wr_run && !clearing) run <= wdata[g];',
        'if (wr_run) run <= wdata[g];',
        'RUN taken while the power-on clear runs',
    ),
    'hs_pdata_step': (
        'host_spi.v',
        '(addr == TXFIFO || addr == RXFIFO || addr == PDATA) ? addr',
        '(addr == TXFIFO || addr == RXFIFO) ? addr',
        'the address steps on after a PDATA word (a program burst would walk off PDATA)',
    ),
    'pb_read_wrong': (
        'cluster.v',
        "6'h22: rd = r_wrap;",
        "6'h22: rd = {8'd0, r_fault};",
        'a read of WRAP returns FAULT',
    ),
    'pb_run_alias': (
        'cluster.v',
        "6'h20: if (!clearing) run <= wdata[0];",
        "6'h20, 6'h28: if (!clearing) run <= wdata[0];",
        'a write to the read-only STATUS address starts or stops the engine',
    ),
    'pb_irqen_alias': (
        'cluster.v',
        "wire        wr_irqen = wr && addr == 6'h3E;",
        "wire        wr_irqen = wr && addr[5:1] == 5'h1F;",
        'a group RUN write also lands in IRQEN',
    ),
    'pb_irq_no_flags': (
        'cluster.v',
        'irq = |(flags & irqen[7:0]);',
        "irq = 1'b0;",
        'an enabled flag does not raise IRQ',
    ),
    'pb_pop_status': (
        'cluster.v',
        "wire h_pop   = pop && sel && addr == 6'h27;",
        "wire h_pop   = pop && sel && (addr == 6'h27 || addr == 6'h28);",
        'a read of STATUS pops the RX FIFO (a read with an undocumented side effect)',
    ),
    'ch_filter_alias': (
        'chip.v',
        "if (h_wr && clu_ok_r && h_addr == 6'h29) r_filter <= h_wdata[7:0];",
        "if (h_wr && clu_ok_r && h_addr[4:0] == 5'h09) r_filter <= h_wdata[7:0];",
        'a write to register 0x09 also sets the input filter',
    ),
    'ch_sig_on_pop': (
        'chip.v',
        "if (h_wr && clu_ok_r && h_addr == 6'h3C) r_sig    <= h_wdata;",
        "if ((h_wr || h_pop) && clu_ok_r && h_addr == 6'h3C) r_sig    <= h_wdata;",
        'a read of SIG rewrites it',
    ),
    'ch_sig_alias': (
        'chip.v',
        "if (h_wr && clu_ok_r && h_addr == 6'h3C) r_sig    <= h_wdata;",
        "if (h_wr && clu_ok_r && h_addr[4:0] == 5'h1C) r_sig    <= h_wdata;",
        'a write to register 0x1C also sets SIG',
    ),
    'ch_any_cluster': (
        'chip.v',
        'always @(posedge clk) sel_r <= rst_n & (h_clu == c);',
        'always @(posedge clk) sel_r <= rst_n;',
        'a command for a cluster that does not exist is taken by cluster 0',
    ),
    'ch_id_wrong': (
        'chip.v',
        "6'h2A:   h_rdata = {8'd0, 4'd3, NENG4};",
        "6'h2A:   h_rdata = {8'd0, 4'd2, NENG4};",
        'the ID register gives the old spec version',
    ),
    'mc_mode_busy': (
        'receiver.v',
        'assign idle   = !ser_busy && !(st == HUNT || st == DATA);',
        'assign idle   = !(st == HUNT || st == DATA);',
        'a keyed mode change is taken while the serialiser is sending a frame',
    ),
    'rx_cap_ready': (
        'receiver.v',
        "if (cap_fill) n_ready = 1'b1;",
        "n_ready = 1'b1;",
        'capture: ready goes up on the first captured word, not the one that fills the buffer',
    ),
    'rx_cap_count': (
        'receiver.v',
        "word\n            if (n_words != WMAX) n_words = n_words + 11'd1;",
        'word',
        'capture: captured words are not counted',
    ),
    'rx_cap_listens': (
        'receiver.v',
        "if (mode == 2'd1 || mode == 2'd2) begin",
        "if (mode != 2'd0) begin",
        'the receiver still listens to its pin in capture mode',
    ),
    'i_mux_highest': (
        'cluster.v',
        'for (m = NENG - 1; m >= 0; m = m - 1) begin',
        'for (m = 0; m < NENG; m = m + 1) begin',
        'the pin bank: the highest engine driving a pin wins, not the lowest',
    ),
    'i_run_neighbour': (
        'cluster.v',
        'if (wr_run && !clearing) run <= wdata[g];',
        'if (wr_run && !clearing) run <= wdata[g ^ 1];',
        "a group RUN write lands on the neighbouring engine's bit",
    ),
    'i_clkdiv_all': (
        'cluster.v',
        'wire wr_s = wr && sel;',
        "wire wr_s = wr && (sel || addr == 6'h21);",
        'a CLKDIV write to any engine lands in every engine',
    ),
    'i_flag_wrong': (
        'engine.v',
        "3'd2: wv = flags_in[a[2:0]];",
        "3'd2: wv = flags_in[a[2:0] ^ 3'd1];",
        'WAIT flag n looks at the neighbouring flag',
    ),
    'i_pop_any': (
        'cluster.v',
        "wire h_pop   = pop && sel && addr == 6'h27;",
        "wire h_pop   = pop && addr == 6'h27;",
        "a host read of any engine's RXFIFO pops every engine's",
    ),
    'i_jmp_pin': (
        'engine.v',
        "4'd6:  take = sync2[cfg_jmp_pin];",
        "4'd6:  take = sync2[cfg_jmp_pin + 5'd1];",
        'jmp pin looks at the pin above jmp_pin',
    ),
    'i_err_cross': (
        'cluster.v',
        ".err_clr((wr_s && addr == 6'h0A) ? wdata[2:0] : 3'd0)",
        ".err_clr((wr && addr == 6'h0A) ? wdata[2:0] : 3'd0)",
        "an ERR write to any engine clears every engine's ERR",
    ),
    'i_push_any': (
        'cluster.v',
        "wire h_push  = wr_s && addr == 6'h26;",
        "wire h_push  = wr && addr == 6'h26;",
        "a host write to any engine's TXFIFO lands in every engine's",
    ),
    'i_sync_low': (
        'engine.v',
        'sync2 <= sync1; sync1 <= pins_in;',
        "sync2 <= sync1; sync1 <= pins_in | {31'd0, flags_in[7]};",
        "flag 7 leaks into pin 0 of every engine's synchroniser",
    ),
}


def main():
    name, work, block = sys.argv[1], sys.argv[2], sys.argv[3]
    if name not in BUGS:
        sys.exit("unknown bug %r; known: %s" % (name, " ".join(sorted(BUGS))))
    f, old, new, _ = BUGS[name]
    p = work + "/src/" + f
    s = open(p, newline="").read().replace("\r\n", "\n")
    if s.count(old) != 1:
        sys.exit("bug %s: the text to replace occurs %d times in %s (must be exactly 1)" % (name, s.count(old), f))
    open(p, "w", newline="\n").write(s.replace(old, new))
    p = work + "/" + block + ".sby"
    s = open(p, newline="").read().replace("\r\n", "\n")
    if os.environ.get("NOINV"):
        s = s.replace("read_slang ", "read_slang -D NOINV ")
    if os.environ.get("KEEP"):
        s = s.replace("smtbmc ", "smtbmc --keep-going ")
    open(p, "w", newline="\n").write(s)

if __name__ == "__main__":
    main()
