; Test helper (v1.0 ERR bit 0, pico/v1_features.py): pushes 10, 9, ... 0 without blocking, then parks. With nobody
; reading, the 4-word RX FIFO keeps 10, 9, 8, 7; the other seven pushes are dropped and set ERR [0].
    set    y, 10
loop:
    mov    isr, y
    push   noblock
    jmp    y--, loop
done:
    jmp    done
