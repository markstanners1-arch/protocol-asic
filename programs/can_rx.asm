; CAN 2.0A node, receive engine (v1.0 instruction set, 11 Nov 2026). With programs/can_tx.asm on engine 0 it makes a
; classic CAN node: standard 11-bit identifiers, data frames of 0-8 bytes, 500 or 125 kbit/s.
; This engine keeps the bit timing for the node: it waits for the bus to go idle, hard-syncs on the start of frame,
; samples every bit, drops the stuff bits, finds the end of the data from the DLC, checks the CRC with the CRC unit and
; drives the ACK slot after a good frame from another node. can_tx follows its sample points through the flags.
; One bit = 80 ticks: clkdiv 0 for 500 kbit/s, clkdiv 3 for 125 kbit/s at 40 MHz.
; Flags, shared with can_tx: 0 bus idle (set here), 1 transmitting (set by can_tx), 2 sample point (set here at every
; bit), 3 the next bit is a stuff bit (set or cleared here at every sample), 4 CRC sequence done: the delimiter is next
; (set here), 5 header done (used only here).
; Config: in_base = jmp_pin = RXD, set_base = TXD (set_count 1; the ACK drives TXD's direction, open drain), in_right = 0
; (MSB first), fault_addr = late, CRC unit crcpoly 0x4CD1 (0x4599 reflected), crcinit 0.
; Words to the host for every frame on the bus (this node's own frames too):
;   word 0   [5] the start of frame (0), [4:0] ID10-ID6
;   word 1   ID5-ID0, RTR, IDE, r0, DLC3-DLC0, then the first three data or CRC bits
;   then     the remaining data and CRC bits, 16 a word, MSB first; the last word holds 12 bits (an even number of
;            bytes) or 4 bits (odd), in its low bits
;   status   the CRC register after the CRC, shifted left, with the CRC delimiter in bit 0: 1 for a good frame
; Bit timing, in ticks from the sample s of one bit: the next sample is at s + 80 (a timeout), unless a recessive-to-
; dominant edge comes first while this node is not transmitting: then the sample is 60 ticks (75 %) after the edge is
; seen (resynchronisation with no width limit; the input path delays the edge and the sample alike). Rising edges, and
; every edge while transmitting, leave the timing alone. The start of frame is the exception: can_tx drives the next
; bit 20 ticks after its sample, so for the start of frame to last 80 ticks on TXD its sample must come 51 ticks after
; the edge is seen less the loop delay (TXD to the bus to RXD, and the synchroniser) in ticks: 6 at 500 kbit/s and 2
; at 125 kbit/s with 2-clock transceivers. The host patches that delay (sof_d) for the rate, as it would set a CAN
; controller's bit timing. A frame from another node is then sampled at 67.5 % until its first falling edge.
; Every path from one sample to the next is counted to the tick: the y value given before each window absorbs the
; different path lengths. 63 words.
idle:
    set    x, 419                  ; 10.5 bits of recessive, 2 ticks a pass
idle1:
    jmp    !pin, idle              ; dominant: count again
    jmp    x--, idle1
    flag   set 0                   ; bus idle: can_tx may start a frame
    wait   0, rel 0                ; start of frame: hard sync                                   te
    flag   clear 0
    time   crc reset
    in     null, 10                ; word 0 starts with ten 0s
    set    x, 21                   ; the start of frame, 18 header bits and 3 more: 22 bits
    mov    osr, null               ; the start of frame begins a run of equal bits
sof_d:
    jmp    pre             [45]    ; the sample point (the host sets this delay: 51 less the loop delay in ticks)
late:                              ; fault_addr: no edge in the window: the bit repeats the last
    out    null, 4         [1]     ; the run grows (osr_count + 4: empty at the fifth equal bit)
coast:
    jmp    y--, coast              ; to the sample point: y ticks (0 from a timeout)
pre:
    jmp    flag 3, stuff           ; a stuff bit                                                 s - 2
    push   iffull noblock          ; a word completed by the last bit
samp:
    in     pins, 1                 ; the bit (the CRC unit takes it)                             s
post:
    flag   set 2                   ; sample point (can_tx checks the bus now)                    s + 1
    jmp    !osre, nos              ; fewer than five equal bits
    flag   set 3                   ; five: the next bit is a stuff bit
    jmp    ns
nos:
    flag   clear 3         [1]
ns:
    jmp    x--, normal             ; more bits in this field                                     s + 5
    jmp    flag 4, tail            ; the end of a field: the CRC delimiter
    jmp    flag 5, crcend          ; the end of the CRC
hdr:                               ; the header and 3 bits: DLC x 8 is in isr [6:3]              s + 8
    mov    x, isr
    push   noblock                 ; word 1
    set    y, 0x78
    and    x, y                    ; DLC x 8
    set    y, 65
    jmp    x<y, hdr2               ; DLC 0-8
    set    x, 75                   ; DLC 9-15 mean 8 bytes: 64 + 15 - 3 - 1
    jmp    hdr3
hdr2:
    add    x, 11           [1]     ; data and CRC bits after these 3, less 1
hdr3:
    flag   set 5                   ;                                                             s + 16
    set    y, 54
    jmp    wpin                    ; window from s + 20
crcend:                            ; the last CRC bit                                            s + 8
    flag   set 4                   ; can_tx: the delimiter is next (after a stuff bit if flag 3)
    flag   clear 5
    push   noblock                 ; the last data and CRC bits
    in     crc, 15                 ; the CRC register: 0 for a good frame (15 bits: no push until the delimiter)
    set    x, 0                    ; the next bit that is not a stuff bit ends the "field": the delimiter
    set    y, 58
    jmp    wpin                    ; window from s + 16
stuff:
    add    x, 1                    ; a stuff bit: not counted (ns takes the 1 off again)         s - 1
    jmp    post                    ; not shifted in, not in the CRC                              s
normal:
    set    y, 66                   ;                                                             s + 6
wpin:
    jmp    pin, wfall              ; the bus is recessive: wait for it to fall
wrise:
    wait   1, rel 0, timeout       ; dominant: wait for the rising edge or the sample point      s + 8
    mov    osr, null               ; an edge: a new run
    jmp    coast                   ; no resync on rising edges
wfall:
    wait   0, rel 0, timeout       ; recessive: the falling edge or the sample point
    mov    osr, null               ; an edge: a new run
    jmp    flag 1, coast           ; transmitting: our own edges do not move the timing
resync_d:
    jmp    pre             [54]    ; resync: the sample 60 ticks after the edge was seen
tail:                              ; the CRC delimiter was sampled                               s + 7
    flag   clear 4
    flag   clear 3
    mov    x, isr                  ; CRC << 1 | delimiter
    push   noblock                 ; the status word
    set    y, 1
    jmp    x!=y, idle              ; a bad CRC or a dominant delimiter: no ACK
    jmp    flag 1, idle    [6]     ; our own frame: can_tx looks for the ACK
    set    pindirs, 1      [79]    ; ACK slot: dominant for one bit                              s + 20
    set    pindirs, 0              ; and back to idle (the program wraps to word 0)
