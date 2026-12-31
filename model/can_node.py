"""A reference classic CAN 2.0A node, bit by bit, for the other end of the bus in model/test_can.py.

Written from the CAN 2.0A rules, independent of the engine programs: standard 11-bit identifiers, data frames of 0-8
bytes, bit stuffing (after five equal bits the complement is inserted, from the start of frame to the end of the CRC
sequence), CRC-15 (polynomial 0x4599, start value 0, MSB first), the ACK slot, arbitration (a transmitter that sends
recessive and reads dominant in the arbitration field stops and carries on as a receiver).

Bit timing: one bit is `bit_clocks` of this node's own clock, which may run fast or slow against the simulation clock
(`ppm`). Hard sync on the start-of-frame edge; resynchronisation on later recessive-to-dominant edges, by up to `sjw`
clocks (not on an edge this node caused by sending dominant). The bus is sampled once a bit, at `sp_clocks`.
Bus levels: 1 recessive, 0 dominant. The node's output is `drive`.

    node = CanNode(bit_clocks=80, sp_clocks=60)
    node.send(0x123, b"\\x01\\x02")       # queue a data frame
    each clock:  node.clock(bus_level_seen_by_node);  node.drive
    node.received (good frames: (id, data)), node.tx_log ("ack", "noack", "lost" per attempt), node.errors

Out of scope (not in this node): error frames and error counters, overload frames, remote and extended frames
(a received RTR or IDE bit set is recorded as an error), bus-off.
"""

CAN_POLY = 0x4599
SCALE = 1_000_000                   # phase units per clock of this node's own oscillator


def crc15(bits):
    """CRC-15 of a bit list, MSB first (start value 0, no final xor)."""
    crc = 0
    for b in bits:
        nxt = b ^ ((crc >> 14) & 1)
        crc = (crc << 1) & 0x7FFF
        if nxt:
            crc ^= CAN_POLY
    return crc


def rev15(v):
    return int(f"{v & 0x7FFF:015b}"[::-1], 2)


def frame_bits(ident, data, dlc=None):
    """The unstuffed bits of a data frame from the start of frame to the last CRC bit. dlc: the DLC field if not the
    byte count (9-15 mean 8 bytes)."""
    dlc = len(data) if dlc is None else dlc
    assert 0 <= ident < 2048 and len(data) == min(dlc, 8) and 0 <= dlc <= 15
    bits = [0]                                                     # start of frame
    bits += [(ident >> (10 - i)) & 1 for i in range(11)]           # identifier, MSB first
    bits += [0, 0, 0]                                              # RTR (data frame), IDE (standard), r0
    bits += [(dlc >> (3 - i)) & 1 for i in range(4)]               # DLC
    for byte in data:
        bits += [(byte >> (7 - i)) & 1 for i in range(8)]
    c = crc15(bits)
    bits += [(c >> (14 - i)) & 1 for i in range(15)]
    return bits


def stuff(bits):
    """Insert stuff bits: after five equal bits, the complement. Returns (stuffed bits, stuffed index of each input bit)."""
    out, where = [], []
    run_val, run_len = None, 0
    for b in bits:
        if run_len == 5:
            out.append(1 - run_val)
            run_val, run_len = 1 - run_val, 1
        where.append(len(out))
        out.append(b)
        if b == run_val:
            run_len += 1
        else:
            run_val, run_len = b, 1
    if run_len == 5:                                               # five equal bits at the end of the CRC: one more
        out.append(1 - run_val)
    return out, where


class CanNode:
    def __init__(self, bit_clocks=80, sp_clocks=60, sjw=8, ppm=0, ack=True, name="ref"):
        self.bit = bit_clocks * SCALE
        self.sp = sp_clocks * SCALE
        self.sjw = sjw * SCALE
        self.step = SCALE + ppm                     # this node's oscillator against the simulation clock
        self.ack_enabled = ack
        self.name = name
        self.drive = 1
        self.prev = 1
        self.state = "integrate"                    # integrate, idle, frame, inter
        self.quiet = 0                              # clocks of recessive while integrating
        self.phase = 0
        self.queue = []                             # frames waiting: (id, data, dlc or None)
        self.received = []                          # good frames received from others: (id, bytes)
        self.seen = []                              # every complete frame on the bus, own included: (id, bytes, crc_ok)
        self.tx_log = []                            # per transmission attempt: ("ack" | "noack" | "lost" | error, id)
        self.errors = []
        self.corrupt_crc = False                    # send the next frame with its CRC's last bit inverted
        self.clocks = 0
        self.sof_clock = None                       # simulation clock of the last start of frame this node saw
        self.tx_bits_started = 0                    # bits this node has started driving (for the test's timing checks)
        self._tx_off()

    # ---- the host side ----
    def send(self, ident, data=b"", dlc=None):
        self.queue.append((ident, bytes(data), dlc))

    # ---- transmitter ----
    def _tx_off(self):
        self.transmitting = False
        self.txbits = []
        self.tx_i = 0
        self.n_stuffed = 0
        self.arb_end = 0
        self.tx_acked = False

    def _tx_start(self):
        ident, data, dlc = self.queue[0]
        bits = frame_bits(ident, data, dlc)
        if self.corrupt_crc:
            bits[-1] ^= 1
            self.corrupt_crc = False
        stuffed, where = stuff(bits)
        self.n_stuffed = len(stuffed)
        self.arb_end = where[12] + 1                # the stuffed bits up to and including RTR are arbitration
        self.txbits = stuffed + [1, 1, 1] + [1] * 7     # CRC delimiter, ACK slot (recessive), ACK delimiter, EOF
        self.tx_i = 0
        self.transmitting = True
        self.tx_acked = False

    # ---- receiver ----
    def _rx_start(self):
        self.rbits = []
        self.run_val, self.run_len = None, 0
        self.total = None
        self.region = "stuffed"                     # stuffed, crcstuff, delim, ack, ackdel, eof, done
        self.eof_n = 0
        self.ack_pending = False
        self.acking = False
        self.crc_ok = False

    def _abort(self, why):
        self.errors.append((why, self.clocks))
        if self.transmitting:
            self.tx_log.append((why, self.queue[0][0]))
            self.queue.pop(0)
        self._tx_off()
        self.drive = 1
        self.state, self.quiet = "integrate", 0

    def _sample(self, bit):
        if self.state == "inter":
            if bit == 0:                            # dominant in intermission bits 1-2: an overload condition
                self.errors.append(("overload", self.clocks))
            return
        if self.state != "frame":
            return
        if self.transmitting:
            sent = self.txbits[self.tx_i]
            if self.tx_i < self.n_stuffed:
                if sent == 1 and bit == 0:
                    if self.tx_i < self.arb_end:     # lost arbitration: a receiver from here on
                        self.tx_log.append(("lost", self.queue[0][0]))
                        self._tx_off()
                        self.drive = 1
                    else:
                        return self._abort("bit error")
                elif sent == 0 and bit == 1:
                    return self._abort("bit error")
            elif self.tx_i == self.n_stuffed + 1:   # the ACK slot
                self.tx_acked = bit == 0
        self._rx_bit(bit)

    def _rx_bit(self, bit):
        r = self.region
        if r == "stuffed":
            if self.run_len == 5:                   # a stuff bit
                if bit == self.run_val:
                    return self._abort("stuff error")
                self.run_val, self.run_len = bit, 1
                return
            if bit == self.run_val:
                self.run_len += 1
            else:
                self.run_val, self.run_len = bit, 1
            self.rbits.append(bit)
            n = len(self.rbits)
            if n == 19:
                if self.rbits[12] or self.rbits[13]:
                    return self._abort("remote or extended frame (not handled)")
                dlc = int("".join(map(str, self.rbits[15:19])), 2)
                self.total = 19 + 8 * min(dlc, 8) + 15
            if self.total is not None and n == self.total:
                self.crc_ok = crc15(self.rbits) == 0
                self.region = "crcstuff" if self.run_len == 5 else "delim"
        elif r == "crcstuff":
            if bit == self.run_val:
                return self._abort("stuff error")
            self.region = "delim"
        elif r == "delim":
            if bit != 1:
                return self._abort("form error (CRC delimiter)")
            self.ack_pending = self.crc_ok and self.ack_enabled and not self.transmitting
            self.region = "ack"
        elif r == "ack":
            self.region = "ackdel"
        elif r == "ackdel":
            if bit != 1:
                return self._abort("form error (ACK delimiter)")
            self.region = "eof"
        elif r == "eof":
            if bit != 1:
                return self._abort("form error (EOF)")
            self.eof_n += 1
            if self.eof_n == 7:
                self._frame_done()

    def _frame_done(self):
        b = self.rbits
        ident = int("".join(map(str, b[1:12])), 2)
        dlc = int("".join(map(str, b[15:19])), 2)
        data = bytes(int("".join(map(str, b[19 + 8 * k:27 + 8 * k])), 2) for k in range(min(dlc, 8)))
        self.seen.append((ident, data, self.crc_ok))
        if self.transmitting:
            self.tx_log.append(("ack" if self.tx_acked else "noack", self.queue[0][0]))
            self.queue.pop(0)                       # no retransmission after a missing ACK (error frames are out of scope)
            self._tx_off()
        elif self.crc_ok:
            self.received.append((ident, data))
        self.region = "done"
        self.state, self.inter_n = "inter_wait", 0  # intermission from the next bit

    def _bit_start(self):
        """A new bit begins on this node's timing."""
        if self.state == "inter_wait":
            self.state, self.inter_n = "inter", 0
        elif self.state == "inter":
            self.inter_n += 1
            if self.inter_n == 3:                   # intermission over: bus idle
                self.state = "idle"
                return
        if self.state != "frame" and self.state != "inter":
            return
        if self.transmitting:
            self.tx_i += 1
            self.drive = self.txbits[self.tx_i] if self.tx_i < len(self.txbits) else 1
            self.tx_bits_started += 1
        elif self.state == "frame":
            if self.region == "ack" and self.ack_pending:
                self.drive, self.acking = 0, True
            elif self.acking:
                self.drive, self.acking = 1, False

    def _hard_sync(self):
        self.state = "frame"
        self.phase = 0
        self.sof_clock = self.clocks
        self._rx_start()

    def clock(self, bus):
        """One simulation clock with the bus level this node sees (after its transceiver's delay)."""
        self.clocks += 1
        falling = self.prev == 1 and bus == 0
        self.prev = bus
        if self.state == "integrate":               # 11 recessive bits before taking part
            self.quiet = self.quiet + self.step if bus else 0
            if self.quiet >= 11 * self.bit:
                self.state = "idle"
            return
        sof_ok = self.state == "idle" or (self.state == "inter" and self.inter_n == 2)
        if falling and sof_ok:                      # start of frame by another node: hard sync
            joining = self.state == "inter" and bool(self.queue)
            self._hard_sync()
            if joining:                             # a frame waiting and SOF in intermission bit 3: send from the ID on
                self._tx_start()
            # (the start of frame bit itself is on the bus already)
        elif self.state == "idle" and self.queue:   # bus idle and a frame to send: start of frame now
            self._hard_sync()
            self._tx_start()
            self.drive = 0
            self.tx_bits_started += 1
        elif falling and self.state == "frame":     # resynchronisation
            own = self.transmitting and self.drive == 0
            if not own:
                if self.phase <= self.sp:           # late edge: lengthen this bit
                    self.phase -= min(self.phase, self.sjw)
                else:                               # early edge: the next bit starts now (or sjw sooner)
                    if self.bit - self.phase <= self.sjw:
                        self.phase = self.bit
                    else:
                        self.phase += self.sjw
        if self.state == "idle":
            return
        before = self.phase
        self.phase += self.step
        if before < self.sp <= self.phase:
            self._sample(bus)
        if self.phase >= self.bit:
            self.phase -= self.bit
            self._bit_start()
