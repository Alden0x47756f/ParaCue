from __future__ import annotations
from fractions import Fraction

US = 1_000_000


def pts_us(pts, time_base):
    return round(pts * Fraction(time_base) * US)


class Sampler:
    """Fixed source-time grid. Never manufacture a duplicate frame for a missed tick."""

    def __init__(self, hz, start_us=0):
        self.interval = Fraction(0) if hz == "native" else Fraction(US, 1) / Fraction(str(hz))
        self.origin = start_us
        self.index = 0
        self.last = -1

    def due(self, time_us):
        if time_us < self.origin or time_us <= self.last:
            return False
        # Timestamp quantization on millisecond time bases should not halve the rate.
        if self.interval:
            ticks = (time_us - self.origin + min(1000, self.interval / 10)) // self.interval
            if ticks < self.index:
                return False
            self.index = ticks + 1
        self.last = time_us
        return True


class AudioClock:
    def __init__(self, rate=16000):
        self.rate = rate
        self.zero = None
        self.samples = 0

    def add(self, t_us, n):
        if self.zero is None:
            self.zero = t_us
        expected = self.zero + round(self.samples * US / self.rate)
        gap = t_us - expected
        if abs(gap) > 20000:
            self.zero, self.samples, expected = t_us, 0, t_us
        else:
            gap = 0
        self.samples += n
        return expected, gap
