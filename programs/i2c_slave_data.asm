; I2C slave, engine D: the bytes. Takes the address byte after each START, ACKs its own address, takes the bytes a
; master writes (to the host through the RX FIFO) and sends the bytes the host queued in the TX FIFO when the master
; reads. Engine W (programs/i2c_slave_watch.asm) watches the bus and raises flag 0 on a START and flag 1 on a STOP;
; D tests them in every loop that waits for SCL to fall (the only time a START or STOP can come) and clears them.
; Both lines open drain, as programs/i2c_master.asm: SDA through SET / OUT pin directions, SCL through the side-set's
; directions (side 1 holds SCL low). D holds SCL low (clock stretching) only while its RX FIFO is full when a byte
; is to be pushed, or its TX FIFO is empty when a byte is to be sent; the master must honour stretching.
; Host:
;   TX FIFO, first word after the engine starts: the 7-bit address (0x08-0x77).
;   TX FIFO, then: one byte per word (low 8 bits) for each byte a master reads, in order.
;   RX FIFO: 0xFF00 | address byte (bit 0 = R/W) when a START or repeated START addresses us;
;            0x00nn for each byte the master writes (ACKed);
;            0xFFFF for a STOP that ends a transaction to us (dropped if the RX FIFO is full: no clock to stretch).
;   The master's ACK of a read byte makes D take the next word from the TX FIFO; its NAK ends the read.
; Config: SCL = pin n, SDA = pin n + 1 (as the master). side_base = SCL, side_count = 1, side_dir = 1 (from the
;         directive); set_base = out_base = in_base = SDA, set_count = out_count = 1; jmp_pin = SCL;
;         out_right = in_right = 0 (MSB first). The waits on SCL use rel 31 (in_base - 1). clkdiv 0.
.side_set 1 opt pindirs
    pull   block                 ; the address from the host
    mov    y, osr
    add    y, y                  ; address << 1
    add    y, 0xFF00             ; y = 0xFF00 | address << 1: the word an address byte + W makes (see addr)
idle:
    wait   1, flag 0, clear      ; a START
addr:
    set    pindirs, 0    side 0  ; let go of SDA and SCL
    flag   clear 1               ; a STOP from before this START is old news
    mov    isr, ~null            ; 0xFFFF: after 8 bits isr = 0xFF00 | the address byte
    set    x, 8
a_poll:                          ; SCL high or falling: wait for it to be low, watching for START and STOP
    jmp    flag 0, addr, clear   ; repeated START
    jmp    flag 1, idle, clear   ; STOP
    jmp    pin, a_poll           ; SCL still high
    jmp    x--, a_bit            ; SCL low: another bit to take
    mov    x, isr                ; 8 bits in, SCL low: is it us?
    jmp    x==y, wr_ack          ; address + W
    add    x, -1
    jmp    x==y, rd_ack          ; address + R
    jmp    idle                  ; another device: stay off the bus until the next START
a_bit:
    wait   1, rel 31             ; SCL rises
    in     pins, 1               ; SDA
    jmp    a_poll
wr_ack:                          ; SCL low after the 8th bit of a byte for us
    set    pindirs, 1            ; ACK: SDA low
    push   block         side 1  ; the word to the host; SCL held low while the RX FIFO is full
    wait   1, rel 31     side 0  ; let SCL go; the ACK clock
    wait   0, rel 31             ; ... ends (no START or STOP can come while we hold SDA low)
w_next:
    set    pindirs, 0            ; let go of SDA
    set    x, 8
w_poll:
    jmp    flag 0, addr, clear
    jmp    flag 1, stop, clear
    jmp    pin, w_poll
    jmp    x--, w_bit
    jmp    wr_ack                ; a whole byte (isr = the byte)
w_bit:
    wait   1, rel 31
    in     pins, 1
    jmp    w_poll
stop:
    mov    isr, ~null
    push   noblock               ; 0xFFFF: STOP
    jmp    idle
rd_ack:
    set    pindirs, 1            ; ACK
    push   block         side 1  ; the address word (read) to the host
    wait   1, rel 31     side 0  ; the ACK clock
    wait   0, rel 31
r_byte:
    pull   block         side 1  ; the next byte from the host; SCL held low while the TX FIFO is empty
    mov    osr, ~osr             ; levels -> directions (a 1 lets SDA go, a 0 pulls it low)
    out    null, 8               ; the byte is the low 8 bits; MSB first
    set    x, 7
r_bit:
    out    pindirs, 1    [9]     ; the bit on SDA while SCL is low; 10 ticks (250 ns) of set-up
    wait   1, rel 31     side 0  ; let SCL go (if we held it); SCL high
r_poll:
    jmp    flag 0, addr, clear   ; a START while SDA is let go for a 1
    jmp    flag 1, stop, clear
    jmp    pin, r_poll
    jmp    x--, r_bit
    set    pindirs, 0            ; 8 bits sent: let go of SDA for the master's ACK
    wait   1, rel 31             ; the ACK clock
    in     pins, 1               ; isr = the master's ACK bit (isr is 0 after the push)
    mov    x, isr
    wait   0, rel 31
    jmp    !x, r_byte            ; ACK: another byte
    jmp    w_next                ; NAK: the read is over; follow the bus to its STOP or START
