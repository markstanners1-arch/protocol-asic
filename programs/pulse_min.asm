; The shortest pulse on a line (v1.0 instruction set, 26 Nov 2026): a baud-rate finder for traffic it did not start.
; Times every low pulse and every high pulse on in_base + 0 and keeps the shortest in x. When the line stays high for
; longer than the timeout (y, loaded before each high pulse) the burst is over: the shortest pulse is pushed and the
; engine starts again on the next falling edge. The host takes the shortest of several bursts as one bit time.
; A pulse longer than the timeout is not measured, and the stopwatch saturates at 65535 ticks, so a long pulse can
; never be the shortest. Low pulses are measured whole whatever their length.
; Config: in_base = the receive pin, fault_addr = fault (the label), clkdiv 0 for the best resolution.
.wrap_target
idle:
    set    x, 65535                 ; the shortest so far: none yet
    wait   1, rel 0                 ; the line idle (high)
    wait   0, rel 0                 ; the first falling edge
    time   start
low:
    wait   1, rel 0                 ; the low pulse ends
    time   capture y
    time   start
    jmp    x<y, high                ; x shorter: keep it
    mov    x, y
high:
    set    y, 60000                 ; the high pulse may last this many ticks before the burst counts as over
    wait   0, rel 0, timeout        ; the high pulse ends, or the burst is over
    time   capture y
    time   start
    jmp    x<y, low
    mov    x, y
    jmp    low
fault:                              ; the line stayed high: push the shortest pulse of the burst
    mov    isr, x
    push   block
.wrap
