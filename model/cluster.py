"""The engines of one cluster together: the 8 shared flags, the FIFO patch and the IRQ mask (v1.0, docs/isa.md).

    clu = Cluster([eng0, eng1, ...])
    clu.txsrc[2] = 1                 # engine 2's TX FIFO is fed from engine 1's RX FIFO
    clu.clock([dict(pins_in=..), dict(..), ...], flag_set=0, flag_clr=0)    # one system clock for every engine
    clu.flags, clu.irq

Every rule is decided from the state at the start of the clock, as the engines' own are:
- flags: new = (old & ~clears) | sets; a set beats a clear; the change is seen from the next clock.
- patch: if the source's RX FIFO holds a word and the destination would accept a host push, the word moves. Engines
  are served in number order, so when two destinations name one source the lower-numbered one takes it (first come,
  first served). A patched engine's host TX writes are dropped (ERR bit 1); a source's host RX reads take nothing
  (ERR bit 2) and its RX FIFO does not raise IRQ. A stopped destination takes nothing: the word waits in the source
  and the destination's ERR bit 1 is set (formal finding 3, 16 Nov 2026).
"""


class Cluster:
    def __init__(self, engines):
        self.eng = list(engines)
        self.flags = 0
        self.irqen = 0xFF00                  # [7:0] flags, [15:8] engines' RX FIFOs (reset: today's behaviour)
        self.txsrc = [None] * len(self.eng)  # per engine: the source engine of its TX FIFO, or None (the host)

    def sources(self):
        return {s for s in self.txsrc if s is not None}

    def clock(self, kws=None, flag_set=0, flag_clr=0):
        kws = [dict(k) for k in (kws or [{} for _ in self.eng])]
        flags0 = self.flags
        err = [0] * len(self.eng)
        taken = set()
        for d, e in enumerate(self.eng):                 # the patch movers, in engine order
            s = self.txsrc[d]
            if s is None:
                continue
            if kws[d].get("push") is not None or e._push is not None:   # the host's write is dropped
                kws[d]["push"], e._push = None, None
                err[d] |= 2
            src = self.eng[s]
            if s not in taken and src.rxf and e.would_accept():
                kws[d]["push"] = src.rxf[0]
                taken.add(s)
            if src.rxf and getattr(e, "stopped", False):  # a stopped engine takes nothing: the word waits, ERR bit 1
                err[d] |= 2
        for s in self.sources():
            if kws[s].get("pop") or self.eng[s]._pop:    # the host's read of a source takes nothing
                kws[s]["pop"], self.eng[s]._pop = False, False
                err[s] |= 4
            if s in taken:
                kws[s]["pop"] = True
        sets, clrs = flag_set, flag_clr
        for i, e in enumerate(self.eng):
            e.clock(flags=flags0, err_set=err[i] | kws[i].pop("err_set", 0), **kws[i])
            sets |= e.flag_set
            clrs |= e.flag_clr
        self.flags = ((flags0 & ~clrs) | sets) & 0xFF

    @property
    def irq(self):
        if self.flags & self.irqen & 0xFF:
            return True
        src = self.sources()
        return any((e.rxf or e.rx_ready) and (self.irqen >> (8 + i)) & 1 and i not in src for i, e in enumerate(self.eng))
