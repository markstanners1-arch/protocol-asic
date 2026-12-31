; v1.0 flags with the host (pico/v1_features.py). The host sets flag 0; the engine clears it as it goes on, sets flag 1
; and waits until the host clears flag 1 (FLAG set-and-wait); then it pushes 1234, or ~1234 if flag 2 is set, and parks.
    wait   1, flag 0, clear      ; the host's go; this engine clears flag 0 in the step it completes
    flag   set 1, wait           ; "ready": flag 1 set, then stall until it reads clear
    set    x, 1000               ; SETX: a 16-bit number in one instruction
    add    x, 234                ; ADDX: x = 1234
    jmp    flag 2, two           ; flag 2 set: the other branch (flag 2 left set)
    mov    isr, x
    push   block                 ; 1234 (0x04D2)
    jmp    done
two:
    mov    isr, ~x
    push   block                 ; ~1234 (0xFB2D)
done:
    jmp    done
