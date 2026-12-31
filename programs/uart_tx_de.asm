; UART transmit, 8N1, LSB first, with a driver-enable pin for an RS-485 transceiver (24 Nov 2026).
; One bit = 8 engine ticks, the same clkdiv as uart_tx and uart_rx:  baud = f_clk / (8 * (clkdiv + 1))
; DE (the pin above TX) goes high one bit time before the first start bit, stays high through every byte the host has
; queued, and goes low when the last stop bit has ended and the TX FIFO is empty; the pair is then free for the reply.
; Bytes queued while a frame is going out follow with no gap (one stop bit between them).
; Config: out_base = set_base = side_base = TX pin, out_count = 1, set_count = 2, out_right = 1.
;         Side bit 0 = TX, side bit 1 = DE.
.side_set 2 opt
    set    pindirs, 3   side 1          ; drive TX (idle high) and DE (low: the transceiver's driver off)
.wrap_target
    pull   block        side 1          ; wait for a byte; TX high, DE low
    nop                 side 3 [7]      ; DE high, TX still high: the driver is on a bit time before the start bit
send:
    set    x, 7         side 2 [7]      ; start bit: TX low for 8 ticks; 8 data bits to go
bitloop:
    out    pins, 1                      ; next data bit                (1 tick)
    jmp    x--, bitloop        [6]      ; loop                         (7 ticks) -> 8 per bit
    jmp    tx, more     side 3 [5]      ; stop bit, DE still high; another byte waiting?   (6 ticks)
    nop                        [1]      ; no: the stop bit runs its full 8 ticks driven
.wrap                                   ; then back to the wait, which drops DE
more:
    pull   block        side 3          ; yes: take it                 (tick 7 of the stop bit)
    jmp    send                         ; and straight on              (tick 8)
