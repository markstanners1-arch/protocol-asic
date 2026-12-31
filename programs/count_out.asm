; Test pattern (v1.0 capture, pico/v1_features.py): x counts up on the out pins (out_count of them from out_base), one
; step every 8 ticks.
    mov    osr, ~null            ; all ones
    out    pindirs, 6            ; drive six pins from out_base
.wrap_target
    mov    pins, x       [6]
    add    x, 1
.wrap
