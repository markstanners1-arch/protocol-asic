// Co-simulation bench: runs a batch of tests from cosim_in.hex through engine.v and writes
// the engine's full state after every clock to cosim_out.txt. model/cosim.py writes the input,
// runs the Python model on the same tests and compares the two, line by line.
//
// Two engines are driven with the same stimulus: dut0 with the serialiser and the TXD-word TX FIFO (engine 0 of the
// chip: 1024 words on the Tiny Tapeout chip, 64 on the FPGA builds), dut1 without (engines 1 to 3); each test's `kind`
// word says which one's state is written out.
//
// cosim_in.hex (32-bit hex words):
//   ntests
//   per test: ncycles, 64 program words (32-bit, v1.0), 26 config words (word 10 unused), then per cycle: pins, push,
//   pop, pins_fall, req, fl
//   (push = bit 16 valid, bits 15:0 data; pop = bit 0; pins_fall = the pins at the falling edge before this clock;
//   req = [0] keyed mode write, [1] receive, [4] full duplex, [5] capture (the mode written), [2] arm, [3] host read
//   of a received word; fl = [7:0] the cluster's flags this clock, [10:8] a host write of 1s to ERR, [13:11] ERR bits
//   the cluster sets)
// cosim_out.txt: per test "T <n>", then per cycle one line of state (see the $fwrite below).

`timescale 1ns/1ps
`default_nettype none

module tb_cosim;
    parameter CRC = 1;                  // 0: both engines built without the CRC unit (model/cosim.py, CRC=0)
    parameter TXD = 1024;               // engine 0's buffer: 1024 or 64 words (model/cosim.py, TXDEPTH0)
    reg clk = 0;
    reg rst_n = 0;

    reg [15:0] cfg_clkdiv;
    reg [7:0]  cfg_start, cfg_wrap_bottom, cfg_wrap_top, cfg_fault_addr;
    reg [4:0]  cfg_out_base, cfg_out_count, cfg_set_base;
    reg [2:0]  cfg_set_count;
    reg [4:0]  cfg_side_base;
    reg [1:0]  cfg_side_count;
    reg        cfg_side_dir, cfg_listen;
    reg [4:0]  cfg_in_base, cfg_jmp_pin;
    reg        cfg_out_right, cfg_in_right;
    reg [12:0] cfg_sercfg;
    reg [15:0] cfg_serdiv;
    reg [31:0] cfg_crcpoly, cfg_crcinit;
    reg [4:0]  cfg_rx_pin;
    reg        cfg_rx_raw, cfg_rx_both;
    reg [15:0] cfg_rxgap;
    reg        rx_fall = 0, rx_rise = 0, mode_wr = 0, rx_arm = 0, host_bpop = 0;
    reg [1:0]  mode_val = 0;
    reg [31:0] pins_fall = 0;
    reg        kind;
    reg        imem_we = 0;
    reg [5:0]  imem_addr = 0;
    reg [31:0] imem_wdata = 0;
    reg [7:0]  flags_in = 0;
    reg [2:0]  err_clr = 0, err_set = 0;
    reg        host_push = 0, host_pop = 0;
    reg [15:0] host_push_data = 0;
    reg [31:0] pins_in = 0;

    wire [15:0] host_pop_data [0:1];
    wire [10:0] tx_level [0:1];
    wire [2:0]  rx_level [0:1];
    wire [31:0] out_val [0:1], out_dir [0:1], crc [0:1];
    wire [5:0]  pc [0:1];
    wire [4:0]  osr_count [0:1], isr_count [0:1];
    wire [7:0]  delay [0:1], flag_set [0:1], flag_clr [0:1];
    wire [2:0]  err [0:1];
    wire        tx_accept [0:1];
    wire [15:0] x [0:1], y [0:1], osr [0:1], isr [0:1], sw [0:1];
    wire        sw_run [0:1], ser_busy [0:1], ser_under [0:1];
    wire [15:0] host_bpop_data [0:1], rxstat [0:1];
    wire        buf_ready [0:1], rx_ready [0:1], rx_held [0:1];
    wire [1:0]  mode_o [0:1];
    wire [10:0] rb_level [0:1], rx_words [0:1];

    genvar g;
    generate for (g = 0; g < 2; g = g + 1) begin : duts
        engine #(.SER(g == 0 ? 1 : 0), .TXDEPTH(g == 0 ? TXD : 4), .CRC(CRC)) dut (
            .clk(clk), .rst_n(rst_n), .por_n(rst_n), .cfg_listen(cfg_listen),
            .cfg_clkdiv(cfg_clkdiv), .cfg_start(cfg_start), .cfg_wrap_bottom(cfg_wrap_bottom), .cfg_wrap_top(cfg_wrap_top),
            .cfg_out_base(cfg_out_base), .cfg_out_count(cfg_out_count), .cfg_set_base(cfg_set_base), .cfg_set_count(cfg_set_count),
            .cfg_side_base(cfg_side_base), .cfg_side_count(cfg_side_count), .cfg_side_dir(cfg_side_dir),
            .cfg_in_base(cfg_in_base), .cfg_jmp_pin(cfg_jmp_pin), .cfg_out_right(cfg_out_right), .cfg_in_right(cfg_in_right),
            .cfg_fault_addr(cfg_fault_addr),
            .cfg_sercfg(cfg_sercfg), .cfg_serdiv(cfg_serdiv), .cfg_crcpoly(cfg_crcpoly), .cfg_crcinit(cfg_crcinit),
            .imem_we(imem_we), .imem_addr(imem_addr), .imem_wdata(imem_wdata),
            .host_push(host_push), .host_push_data(host_push_data), .host_pop(host_pop), .host_pop_data(host_pop_data[g]),
            .tx_level(tx_level[g]), .rx_level(rx_level[g]), .tx_accept(tx_accept[g]),
            .flags_in(flags_in), .flag_set(flag_set[g]), .flag_clr(flag_clr[g]), .err(err[g]), .err_clr(err_clr), .err_set(err_set),
            .pins_in(pins_in), .out_val(out_val[g]), .out_dir(out_dir[g]),
            .ser_busy(ser_busy[g]), .ser_under(ser_under[g]), .crc(crc[g]),
            .cfg_rx_pin(cfg_rx_pin), .cfg_rx_raw(cfg_rx_raw), .cfg_rx_both(cfg_rx_both), .cfg_rxgap(cfg_rxgap),
            .rx_fall(rx_fall), .rx_rise(rx_rise), .mode_wr(mode_wr), .mode_val(mode_val), .rx_arm(rx_arm), .host_bpop(host_bpop),
            .host_bpop_data(host_bpop_data[g]), .buf_ready(buf_ready[g]), .mode(mode_o[g]), .rb_level(rb_level[g]),
            .rx_held(rx_held[g]), .rx_ready(rx_ready[g]), .rx_words(rx_words[g]),
            .rxstat(rxstat[g]),
            .pc(pc[g]), .x(x[g]), .y(y[g]), .osr(osr[g]), .osr_count(osr_count[g]), .isr(isr[g]), .isr_count(isr_count[g]),
            .delay(delay[g]), .sw(sw[g]), .sw_run(sw_run[g]));
    end endgenerate

    always #5 clk = ~clk;

    reg [31:0] mem [0:8388607];                   // room for 1000 tests x 1600 clocks, or fewer longer ones
    integer p, f, t, ntests, ncycles, i, c;
    reg [15:0] popped, bpopped;
    reg        popped_ok, bpopped_ok;
    reg [7:0]  fs, fc;

    initial begin
        $readmemh("cosim_in.hex", mem);
        f = $fopen("cosim_out.txt", "w");
        p = 0;
        ntests = mem[p]; p = p + 1;
        for (t = 0; t < ntests; t = t + 1) begin
            ncycles = mem[p]; p = p + 1;
            // hold reset, load the program
            @(negedge clk); rst_n = 0; host_push = 0; host_pop = 0; pins_in = 0; pins_fall = 0; rx_fall = 0;
            mode_wr = 0; mode_val = 0; rx_arm = 0; host_bpop = 0;
            flags_in = 0; err_clr = 0; err_set = 0;
            for (i = 0; i < 64; i = i + 1) begin
                imem_we = 1; imem_addr = i; imem_wdata = mem[p + i];
                @(negedge clk);
            end
            imem_we = 0; p = p + 64;
            cfg_clkdiv = mem[p+0]; cfg_start = mem[p+1]; cfg_wrap_bottom = mem[p+2]; cfg_wrap_top = mem[p+3];
            cfg_out_base = mem[p+4]; cfg_out_count = mem[p+5]; cfg_set_base = mem[p+6]; cfg_set_count = mem[p+7];
            cfg_side_base = mem[p+8]; cfg_side_count = mem[p+9]; cfg_listen = mem[p+10]; cfg_side_dir = mem[p+11];
            cfg_in_base = mem[p+12]; cfg_jmp_pin = mem[p+13]; cfg_out_right = mem[p+14]; cfg_in_right = mem[p+15];
            cfg_fault_addr = mem[p+16];
            kind = mem[p+17]; cfg_sercfg = mem[p+18]; cfg_serdiv = mem[p+19]; cfg_crcpoly = mem[p+20]; cfg_crcinit = mem[p+21];
            cfg_rx_pin = mem[p+22]; cfg_rx_raw = mem[p+23]; cfg_rx_both = mem[p+24]; cfg_rxgap = mem[p+25];
            p = p + 26;
            @(negedge clk); @(negedge clk);       // reset sees the config
            rst_n = 1;
            $fwrite(f, "T %0d\n", t);
            for (c = 0; c < ncycles; c = c + 1) begin
                pins_in = mem[p];
                host_push = mem[p+1][16]; host_push_data = mem[p+1][15:0];
                host_pop = mem[p+2][0];
                pins_fall = mem[p+3]; rx_fall = pins_fall[cfg_rx_pin];
                rx_rise = pins_in[cfg_rx_pin];
                mode_wr = mem[p+4][0]; mode_val = mem[p+4][5] ? 2'd3 : mem[p+4][4] ? 2'd2 : {1'b0, mem[p+4][1]};
                rx_arm = mem[p+4][2]; host_bpop = mem[p+4][3];
                flags_in = mem[p+5][7:0]; err_clr = mem[p+5][10:8]; err_set = mem[p+5][13:11];
                p = p + 6;
                #1;
                popped_ok = host_pop && (rx_level[kind] != 0);
                fs = flag_set[kind]; fc = flag_clr[kind];       // this clock's flag requests (before the edge)
                popped = host_pop_data[kind];
                bpopped_ok = host_bpop && (mode_o[kind] != 2'd0) && buf_ready[kind];
                bpopped = host_bpop_data[kind];
                @(negedge clk);
                // pc x y osr osr_count isr isr_count delay sw sw_run pins_out out_dir tx rx popped busy under crc
                $fwrite(f, "%0d %h %h %h %0d %h %0d %0d %h %0d %h %h %0d %0d %s %0d %0d %h %h %s %0d %0d %0d %h %h %0d %0d\n",
                        pc[kind], x[kind], y[kind], osr[kind], osr_count[kind], isr[kind], isr_count[kind], delay[kind],
                        sw[kind], sw_run[kind], out_val[kind], out_dir[kind],
                        tx_level[kind], rx_level[kind], popped_ok ? $sformatf("%h", popped) : "-",
                        ser_busy[kind], ser_under[kind], crc[kind], rxstat[kind],
                        bpopped_ok ? $sformatf("%h", bpopped) : "-", rb_level[kind], rx_held[kind], rx_words[kind],
                        fs, fc, err[kind], tx_accept[kind]);
            end
        end
        $fclose(f);
        $finish;
    end
endmodule
