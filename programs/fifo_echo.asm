; Test helper (v1.0 FIFO patch, pico/v1_features.py): every word that reaches the TX FIFO goes back out of the RX FIFO.
.wrap_target
    pull   block
    mov    isr, osr
    push   block
.wrap
