; v1.0 capture mode on engine 0 (pico/v1_features.py): one sample of 16 pins from in_base every 2 ticks into engine 0's
; buffer (capture mode: PUSH writes the buffer, 1024 words on the Tiny Tapeout chip, 64 on the FPGA builds). The host
; starts the engine, puts the buffer in capture mode, then sets flag 4 to begin.
    wait   1, flag 4
.wrap_target
    in     pins, 16
    push   block                 ; stalls when the buffer is full
.wrap
