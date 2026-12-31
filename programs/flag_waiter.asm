; v1.0 group start (pico/v1_features.py): the stopwatch runs from the engine's first clock until flag 3 is seen, and
; the count is pushed. Engines started in one RUN write and released by one flag push equal counts.
    time   start
    wait   1, flag 3
    time   capture isr
    push   block
done:
    jmp    done
