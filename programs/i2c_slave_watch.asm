; I2C slave, engine W: the bus watcher. Raises flag 0 on every START (and repeated START) and flag 1 on every STOP,
; whatever the other engine (programs/i2c_slave_data.asm, engine D) is doing; D clears them when it acts on them.
; W never drives a pin. It follows SCL: after each SCL rise it takes SCL and SDA in one sample (MOV osr, pins) every
; 5 ticks until SCL falls. SDA changing in a sample where SCL is still high is a START (falling) or a STOP (rising).
; One sample holds both pins, so a master that moves SDA in the same clock as SCL falls (hold time 0) is seen as a
; data change, not a START or STOP.
; Config: in_base = SCL (rel 0), SDA = in_base + 1; jmp_pin = SDA; out_right = 1 (OUT takes bit 0 first: SCL, then
; SDA). clkdiv 0. Uses x only.
low:
    wait   1, rel 0              ; SCL high (also covers the synchroniser's 2 clocks of 0 after reset)
    jmp    pin, hi1              ; SDA high
hi0:                             ; SCL high, SDA low: a STOP is SDA rising now
    mov    osr, pins             ; bit 0 = SCL, bit 1 = SDA, in one sample
    out    x, 1                  ; x = SCL
    jmp    !x, low               ; SCL fell: an ordinary bit
    out    x, 1                  ; x = SDA
    jmp    !x, hi0               ; SDA still low
    flag   set 1                 ; SDA rose while SCL high: STOP (bus now idle: SCL high, SDA high)
hi1:                             ; SCL high, SDA high: a START is SDA falling now
    mov    osr, pins
    out    x, 1                  ; x = SCL
    jmp    !x, low
    out    x, 1                  ; x = SDA
    jmp    x--, hi1              ; SDA still high
    flag   set 0                 ; SDA fell while SCL high: START
    jmp    hi0
