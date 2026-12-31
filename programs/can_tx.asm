; CAN 2.0A node, transmit engine (v1.0 instruction set, 11 Nov 2026). Runs on engine 0 (its deep TX buffer holds whole
; frames) with programs/can_rx.asm on another engine, which keeps the bit timing. This engine drives each bit 19 ticks
; after can_rx's sample point (flag 2), checks its own bit at the next sample point (arbitration), sends a stuff bit
; when flag 3 says so and stops at the CRC delimiter when flag 4 says so; it then looks for the ACK.
; Host, per frame: one word N, then N words holding the frame's bits from ID10 to the last CRC bit (33 + 8 x the bytes),
; inverted (1 = dominant), MSB first, the last word padded. The host computes the CRC. The whole frame must be in the
; TX FIFO before the bus goes idle; frames may be queued back to back.
; Reply per frame (RX FIFO): 1 acknowledged, 0 not acknowledged, 2 lost arbitration (its words are dropped; the host
; queues it again).
; Flags, shared with can_rx: 0 bus idle, 1 transmitting (set and cleared here), 2 sample point, 3 stuff bit next,
; 4 CRC done.
; Config: set_base = TXD (set_count 1), jmp_pin = RXD, out_right = 0 (MSB first). TXD is driven open drain:
; direction 1 = dominant (low), 0 = let go (the pull-up gives recessive).
; Timing in ticks from can_rx's sample s: flag 2 seen at s + 2, the next bit on TXD at s + 20 (s + 21 after a dominant
; bit: the dominant-path check is one tick longer; only rising edges move, and CAN never syncs on those). 41 words.
top:
    pull   block                   ; N
    mov    y, osr                  ; words still to pull
    out    null, 16                ; OSR empty: the first word is pulled after the start of frame
    wait   1, flag 0               ; bus idle
    flag   set 1                   ; transmitting
    flag   clear 2                 ; forget an old sample point
    set    x, 1                    ; the bit on the bus: dominant
    set    pindirs, 1              ; start of frame
bit:
    wait   1, flag 2, clear        ; can_rx samples the bit we are sending                       s + 2
    jmp    pin, fine               ; bus recessive: nothing to check
    jmp    !x, lost                ; bus dominant but we sent recessive: arbitration lost
fine:
    jmp    !osre, have             ;                                                             s + 4
    pull   block                   ; the next word of the frame
    jmp    y--, f_go       [9]     ; one word fewer to pull
have:
    nop                    [10]    ; the same 12 ticks as the pull path
f_go:
    jmp    flag 3, stuff           ;                                                             s + 16
    jmp    flag 4, endf
    out    x, 1                    ; the next bit, 1 = dominant
    jmp    !x, rec
dom:
    set    pindirs, 1              ; dominant: pull TXD low                                      s + 20
    jmp    bit
rec:
    set    pindirs, 0              ; recessive: let go                                           s + 20
    jmp    bit
stuff:
    jmp    !x, s_dom               ; the last bit was recessive: a dominant stuff bit
    set    x, 0
    jmp    rec
s_dom:
    set    x, 1
    jmp    dom
endf:
    set    pindirs, 0              ; the CRC delimiter, recessive, and the ACK slot
    wait   1, flag 2, clear        ; the delimiter's sample point                                s + 2
    set    x, 0            [76]
    jmp    pin, rep                ; ACK slot sample point, s + 80: still recessive, no ACK
    set    x, 1                    ; acknowledged
    jmp    rep
lost:
    set    x, 2
rep:
    flag   clear 1                 ; no longer transmitting
    mov    isr, x
    push   block                   ; the reply
drain:
    jmp    !y, top                 ; words of a lost frame still in the FIFO: drop them
    pull   block
    jmp    y--, drain
